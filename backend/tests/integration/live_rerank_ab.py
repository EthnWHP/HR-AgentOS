"""显式运行的百炼配对实验。只用合成资料、临时数据库和实际 API 用量。"""

import json
import os
from pathlib import Path
from time import perf_counter

import anyio
import httpx
import pytest
from live_knowledge_qa import BASES, CHATS, ask, create

from app.adapters import knowledge_chat
from app.core.config import settings
from app.services import knowledge_qa as qa

pytestmark = pytest.mark.skipif(os.getenv("LIVE_KNOWLEDGE") != "1", reason="真实模型按量计费")

# 每篇一块，使用固定编号作为人工标注，刻意加入审批人、对象、日期很相似的相邻制度。
DOCS = [
    "试用期转正。员工须在期满前七个工作日提交转正申请，直属主管提供建议，部门负责人最终审批。",
    "试用期延期。延长试用期的申请须提前五个工作日提出，最终审批人为人力资源总监。",
    "办公设备借用。临时借投影仪由行政服务台受理，至少提前一个工作日预约。",
    "办公设备采购。购置投影仪由采购部受理，至少提前十个工作日提交采购申请。",
    "出差报销。境内差旅费用报销需在返程后十五个自然日内提交，经财务经理复核。",
    "出差报销。跨境差旅涉及外币票据的，回国后三十个自然日内提交，附换汇凭证。",
    "员工门禁卡遗失。丢失卡片应立即向安保中心挂失，凭工号办理补卡。",
    "访客门禁卡遗失。来访者找不到通行证时由接待人向前台登记，离场前办结。",
    "年休假结转。未休完的当年年假可延用至下一年三月三十一日。",
    "加班调休结转。未休完的调休余额须在下一年一月三十一日前使用。",
    "租房补贴。外地新入职员工申请租金补助时须提交租赁合同和缴租流水。",
    "交通补贴。员工晚间加班打车可凭行程单和发票报销，补贴按月支付。",
]
CASES = [
    ("试用期转正最终由谁审批？", [1]),
    ("投影仪只借用、不采购，要提前几天预约？", [3]),
    ("出差回来报销有外币的票据还需要附上什么？", [6]),
    ("公司自己的员工把门禁卡弄丢了，联系前台还是安保中心？", [7]),
    ("去年的年假没用完，最迟什么时候要休掉？", [9]),
    ("接待的客人把进门用的卡弄丢了，谁负责登记？", [8]),
    ("新入职的外地同事想领租房补助，要交什么证明？", [11]),
    ("国内出差返程后多久之内可以提交费用报销？", [5]),
    ("调休和年假分别能结转到次年的几月几号？", [9, 10]),
    ("每月能领多少潜水装备津贴？", []),
]


async def test_compare(client, monkeypatch, tmp_path):
    assert settings.knowledge_mode == settings.embedding_mode == "live"
    assert (settings.knowledge_model, settings.embedding_model) == (
        "qwen4-max",
        "qwen3.7-text-embedding",
    )
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    kb = await create(client, BASES, name="合成制度对照")
    ids = {}
    for i, doc in enumerate(DOCS, 1):
        res = await client.post(
            "/api/v1/documents/upload",
            data={"knowledge_base_id": kb},
            files={"file": (f"{i}.md", doc.encode(), "text/markdown")},
        )
        assert res.status_code == 202
        doc_id = res.json()["id"]
        assert (await client.get(f"/api/v1/documents/{doc_id}")).json()["chunk_count"] == 1
        ids[doc_id] = i

    # 旁路观测真实请求，不替换模型输出或排序。只在实验中要求流末尾返回 usage。
    options = knowledge_chat.request_options

    def metered(*args, **kwargs):
        opts = options(*args, **kwargs)
        if kwargs["stream"]:
            opts["json"]["stream_options"] = {"include_usage": True}
        return opts

    monkeypatch.setattr(knowledge_chat, "request_options", metered)
    send = httpx.AsyncClient.send

    async def observe(self, request, **kwargs):
        if request.url.host != "dashscope.aliyuncs.com":
            return await send(self, request, **kwargs)
        model = json.loads(request.content)["model"]
        t = perf_counter()
        r = await send(self, request, **kwargs)
        if kwargs.get("stream"):
            lines = r.aiter_lines

            async def usage_lines():
                async for line in lines():
                    if line.startswith("data:") and line[5:].strip().startswith("{"):
                        info = json.loads(line[5:]).get("usage")
                        if info:
                            usages.append((model, info))
                    yield line

            r.aiter_lines = usage_lines
        else:
            usages.append((model, r.json()["usage"]))
            if model == settings.rerank_model:
                row["rerank_ms"] = round(1000 * (perf_counter() - t))
        return r

    monkeypatch.setattr(httpx.AsyncClient, "send", observe)
    retrieve, supported = qa.retrieve, qa.supported

    async def capture(*args):
        items = await retrieve(*args)
        row["before"] = [ids[str(c.document_id)] for c in items]
        return items

    async def ranked(query, items):
        row["ranked"] = [ids[str(c.document_id)] for c in items]
        return await supported(query, items)

    monkeypatch.setattr(qa, "retrieve", capture)
    monkeypatch.setattr(qa, "supported", ranked)
    output = Path(os.environ.get("RERANK_REPORT", tmp_path / "results.jsonl"))
    async with await anyio.open_file(output, "x") as f:
        for i, (question, gold) in enumerate(CASES, 1):
            for enabled in [False, True] if i % 2 else [True, False]:
                monkeypatch.setattr(settings, "rerank_enabled", enabled)
                chat = await create(client, CHATS, source="knowledge")
                usages = []
                row = {"case": i, "on": enabled, "gold": gold, "rerank_ms": 0}
                t = perf_counter()
                result = await ask(client, chat, kb, question)
                row["ms"] = round((perf_counter() - t) * 1000)
                row["sources"] = [ids[x["document_id"]] for x in result["sources"]]
                row["answer"] = result["response"]
                assert result["rerank_model"] == (settings.rerank_model if enabled else None)
                assert result["rerank_status"] == ("applied" if enabled else "off")
                assert len(usages) == 4 + int(enabled), usages
                for model, usage in usages:
                    if model == settings.knowledge_model:
                        for key, field in [
                            ("input", "prompt_tokens"),
                            ("output", "completion_tokens"),
                        ]:
                            row[key] = row.get(key, 0) + usage[field]
                        row["cached"] = row.get("cached", 0) + usage.get(
                            "prompt_tokens_details", {}
                        ).get("cached_tokens", 0)
                    else:
                        row["rerank" if model == settings.rerank_model else "embedding"] = usage[
                            "total_tokens"
                        ]
                # 北京地域标准价，微元。不扣缓存优惠、免费额度或套餐。
                row["micro_yuan"] = (
                    10 * row["input"]
                    + 30 * row["output"]
                    + 0.5 * (row["embedding"] + row.get("rerank", 0))
                )
                print(
                    "case", i, enabled, row["ms"], row["rerank_ms"], row["micro_yuan"], flush=True
                )
                await f.write(json.dumps(row, ensure_ascii=False) + "\n")
                await f.flush()
