"""显式启动的 M05 真模型联调。使用临时 PostgreSQL、合成招聘信息与手册。"""

import json
import os
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.agent import routing
from app.agent.checkpoint import setup_checkpoints
from app.core.config import settings

pytestmark = pytest.mark.skipif(os.getenv("LIVE_AGENT") != "1", reason="显式开启真实 Dify 和百炼")
SAMPLES = Path(__file__).resolve().parents[3] / "docs/examples"
API = "/api/v1"


def read(response):
    assert response.status_code == 200, response.status_code
    result = {}
    for frame in response.text.strip().split("\n\n"):
        if frame.startswith("event: "):
            event, data = frame.splitlines()
            payload = json.loads(data[6:])
            assert event != "event: error", payload.get("code")
            result[event[7:]] = payload
    assert list(result)[-2:] == ["final", "done"]
    assert "<think>" not in response.text
    return result


async def test_real_recruitment_and_exam(client, other_client, db, monkeypatch, tmp_path):
    assert settings.knowledge_mode == settings.embedding_mode == "live"
    assert (
        settings.dify_api_key
        and settings.knowledge_api_key
        and settings.embedding_api_key
        and settings.llm_api_key
        and (not settings.rerank_enabled or settings.rerank_api_key)
    )
    monkeypatch.setattr(settings, "dify_mode", "live")
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    print(
        "agent live",
        settings.llm_model,
        settings.embedding_model,
        "rerank",
        settings.rerank_enabled,
        flush=True,
    )
    thread = None

    async def get(path):
        res = await client.get(API + path)
        assert res.status_code == 200, res.status_code
        return res.json()

    async def ask(message, kind=None):
        nonlocal thread
        t = monotonic()
        response = await client.post(
            API + "/agent/chat", json={"conversation_id": thread, "message": message}
        )
        events = read(response)
        cid = events["meta"]["thread_id"]
        assert cid and (not thread or cid == thread)
        thread = cid
        final = events["final"]
        assert not final["saved"] and not final["artifacts"]
        if not kind:
            return events
        card = events["interrupt"]["payload"]["card"]
        assert card["type"] == kind and "_private" not in card
        assert final["requires_confirmation"]
        assert (await get(f"/conversations/{thread}/pending-confirmation"))["card"] == card
        print(
            "prepared",
            kind,
            "missing",
            card["missing_fields"],
            round(monotonic() - t, 2),
            "s",
            flush=True,
        )
        return card

    async def submit(card, file=None, **changes):
        t = monotonic()
        value = {**card["values"], **changes, "digest": card["digest"]}
        if file:
            response = await client.post(
                API + "/agent/resume",
                data={"thread_id": thread, "value": json.dumps(value)},
                files={"file": (file.name, file.read_bytes(), "text/plain")},
            )
        else:
            response = await client.post(
                API + "/agent/resume", json={"thread_id": thread, "value": value}
            )
        final = read(response)["final"]
        assert final["saved"] and not final["requires_confirmation"]
        assert not (await get(f"/conversations/{thread}/pending-confirmation"))["card"]
        saved = {a["kind"]: a["id"] for a in final["artifacts"]}
        print("saved", list(saved), round(monotonic() - t, 2), "s", flush=True)
        return saved

    c = await ask(
        "招聘数据分析师，上海，要求3年工作经验，本科，熟悉 SQL 和 Python，负责经营分析。请生成 JD 和评分标准。",
        "jd",
    )
    assert c["missing_fields"] == ["salary"]
    path = f"/conversations/{thread}/pending-confirmation"
    assert (await other_client.get(API + path)).status_code == 404
    bad = {"thread_id": thread, "value": {"digest": c["digest"]}}
    assert (await client.post(API + "/agent/resume", json=bad)).status_code == 422
    assert (await get("/job-descriptions"))["total"] == 0
    assert (
        await client.patch(
            API + path, json={"digest": c["digest"], "values": {"salary": "20K-30K"}}
        )
    ).status_code == 200
    c = (await get(path))["card"]
    assert not c["missing_fields"]
    ids = await submit(c)
    assert (await client.post(API + "/agent/resume", json=bad)).status_code == 409
    job = "/job-descriptions/" + ids["jd"]
    assert (await get(job))["salary"] == "20K-30K"
    criteria = await get(job + "/scoring-criteria")
    assert criteria["id"] == ids["scoring_criteria"] and criteria["job_description_id"] == ids["jd"]
    print("criteria", criteria["stats"], flush=True)

    c = await ask("把刚才那个岗位的薪资改成30-40K", "edit_jd")
    assert (await submit(c, target_id=ids["jd"]))["jd"] == ids["jd"]
    revised = await get(job)
    assert "30" in revised["salary"] and "40" in revised["salary"]
    assert "30" in revised["content"] and "40" in revised["content"]
    c = await ask("修改刚才的评分标准，保持原有分值，强调 SQL 数据质量核对经验", "edit_criteria")
    latest = await submit(
        c,
        target_id=ids["scoring_criteria"],
        instruction="保持原有维度和总分100分，强调 SQL 数据质量核对经验",
    )
    assert latest["scoring_criteria"] != ids["scoring_criteria"]
    assert (await get(job + "/scoring-criteria"))["version"] == 2

    c = await ask("请帮我筛选刚才这个岗位的简历", "resume")
    resume = (await submit(c, file=SAMPLES / "screening/resume.txt", job_description_id=ids["jd"]))[
        "resume_evaluation"
    ]
    evaluation = await get("/resume-evaluations/" + resume)
    assert evaluation["mode"] == "live" and evaluation["status"] == "pending"
    assert evaluation["criteria_id"] == latest["scoring_criteria"]
    print(
        "synthetic evaluation",
        evaluation["total_score"],
        "metrics",
        len(evaluation["metrics"]),
        flush=True,
    )
    c = await ask("根据刚才的候选人生成面试方案", "interview")
    plan = (await submit(c, resume_evaluation_id=resume))["interview_plan"]
    detail = await get("/interview-plans/" + plan)
    assert detail["resume_evaluation_id"] == resume and detail["question_count"] >= 15
    assert (await get("/resume-evaluations/" + resume))["status"] == "interview"
    print("plan questions", detail["question_count"], flush=True)

    kb = (
        await client.post(
            API + "/knowledge-bases",
            headers={"Idempotency-Key": str(uuid4())},
            json={"name": "合成培训手册", "is_public": False},
        )
    ).json()["id"]
    sample = SAMPLES / "knowledge/员工手册.md"
    doc = (
        await client.post(
            API + "/documents/upload",
            data={"knowledge_base_id": kb},
            files={"file": (sample.name, sample.read_bytes(), "text/markdown")},
        )
    ).json()["id"]
    answer = await ask("根据员工手册，试用期转正申请需要提前多久提交，最终由谁审批？")
    assert answer["sources"]["count"] and "部门负责人" in answer["final"]["response"]
    print(
        "knowledge citations",
        answer["sources"]["count"],
        answer["sources"]["rerank_status"],
        flush=True,
    )
    c = await ask("请出一套培训试卷，单选、多选、判断、简答各1题，共4题，总分100分。", "exam")
    assert any(
        o["value"] == plan for f in c["fields"] if f["name"] == "plan_id" for o in f["options"]
    )
    paper = (
        await submit(
            c,
            title="合成入职培训",
            subject="培训",
            document_ids=[doc],
            plan_id=plan,
            extra="题目依据员工手册出题，面试方案只用于参考考察方式。",
        )
    )["exam"]
    paper_path = "/exam-management/papers/" + paper
    paper_data = await get(paper_path)
    assert paper_data["question_count"] == 4 and paper_data["total_score"] == 100
    assert "合成入职培训" in (await ask("列出我的试卷"))["final"]["response"]
    c = await ask("删除刚才的试卷", "delete")
    assert (await get(paper_path))["id"] == paper
    assert (await submit(c, target_id=paper))["deleted"] == paper
    assert (await client.get(API + paper_path)).status_code == 404
    history = await get(f"/conversations/{thread}/messages?size=100")
    assert history["total"] == len(history["items"])
    assert sum(len(m["context"].get("artifacts", [])) for m in history["items"]) == 8
    print("history", history["total"], "messages, saved artifacts 8", flush=True)
    assert (await client.delete(API + "/conversations/" + thread)).status_code == 204
    assert (await get(path))["card"] is None
    assert not await db.scalar(
        text("select count(*) from agent_state.checkpoints where thread_id=:t"), {"t": thread}
    )
    assert (await get(job))["id"] == ids["jd"]
    assert (await client.delete(API + "/knowledge-bases/" + kb)).status_code == 204
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


async def test_real_general(client):
    message = "请概括团队沟通的三个要点"
    assert await routing._model_route(message, [], None) == "chat"
    reply = read(await client.post(API + "/agent/chat", json={"message": message}))["final"]
    assert not reply["artifacts"] and not reply["saved"] and reply["response"].strip()
    print(
        "real constrained model route chat, streamed characters", len(reply["response"]), flush=True
    )


async def test_real_draft_reconnect(client, db, monkeypatch):
    """新的数据库连接重复初始化后，补充薪资仍属于原始卡，不自动执行。"""
    assert settings.dify_api_key
    monkeypatch.setattr(settings, "dify_mode", "live")
    first = read(
        await client.post(
            API + "/agent/chat",
            json={
                "message": "招聘数据分析师，工作地点上海，工作经验3年，学历本科。请生成 JD 和评分标准。"
            },
        )
    )
    thread = first["meta"]["thread_id"]
    card = first["interrupt"]["payload"]["card"]
    assert card["missing_fields"] == ["salary"]
    reply = read(
        await client.post(
            API + "/agent/chat", json={"conversation_id": thread, "message": "薪资为20K-30K"}
        )
    )
    assert reply["final"]["requires_confirmation"] and not reply["final"]["saved"]
    await db.bind.dispose()
    await setup_checkpoints(db.bind)
    restored = (await client.get(API + f"/conversations/{thread}/pending-confirmation")).json()
    assert restored["card"]["digest"] == card["digest"]
    assert restored["values"] == {**card["values"], "salary": "20K-30K"}
    assert not restored["missing_fields"]
    assert (await client.get(API + "/job-descriptions")).json()["total"] == 0
    print("reconnected: same card, salary filled, jobs 0", flush=True)
