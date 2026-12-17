"""M12 跨模块实测。仅 LIVE_STATS=1 且显式指定本文件才会使用百炼和 Dify。"""

import csv
import io
import os
from hashlib import sha256
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

import httpx
import pytest
from live_exam import P, R, events
from live_knowledge_qa import BASES, CHATS, MISSING, QUESTION, ask, create
from sqlalchemy import func, select, text

from app.core.config import settings
from app.main import app
from app.models.knowledge import DocumentChunk

pytestmark = pytest.mark.skipif(os.getenv("LIVE_STATS") != "1", reason="需要真实模型")
STATS = "/api/v1/stats"
SAMPLE = Path(__file__).resolve().parents[3] / "docs/examples/knowledge/员工手册.md"


async def knowledge(client, db, kb):
    uploaded = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": kb},
        files={"file": (SAMPLE.name, SAMPLE.read_bytes(), "text/markdown")},
    )
    assert uploaded.status_code == 202
    doc = uploaded.json()["id"]
    assert (
        await db.scalar(
            select(func.count(DocumentChunk.embedding)).where(
                DocumentChunk.document_id == UUID(doc)
            )
        )
        == 3
    )
    await db.rollback()  # 不在外部生成期间占用测试连接
    chat = await create(client, CHATS, source="knowledge")
    hit = await ask(client, chat, kb, QUESTION)
    assert hit["rerank_status"] == "applied" and hit["rerank_model"] == settings.rerank_model
    assert hit["used_kb"] and hit["count"] == 1
    assert hit["sources"][0]["document_id"] == doc and hit["sources"][0]["chunk_index"] == 1
    assert "部门负责人" in hit["response"] and "[1]" in hit["response"]
    assert "七" in hit["response"] or "7" in hit["response"]
    miss = await ask(client, chat, kb, MISSING)
    assert not miss["used_kb"] and not miss["sources"]
    assert miss["response"].startswith("未使用知识库") and "[1]" not in miss["response"]
    return doc, chat


async def exam(client, other_client, doc):
    config = {
        "document_ids": [doc],
        "question_types": ["single_choice"],
        "question_count": 2,
        "total_score": 100,
        "extra": "请仅根据手册出两道单选题，分别考查转正审批和设备借用，每题50分。",
    }
    frames = events(await client.post(P + "/generate", json=config))
    stats = frames[-2][1]["stats"]
    assert (
        stats["parsed_count"] == 2 and not stats["failed_blocks"] and not stats["material_missing"]
    )
    assert all(
        q["question_type"] == "single_choice" and q["score"] == 50 for q in stats["questions"]
    )
    saved = await client.post(
        P,
        headers={"Idempotency-Key": str(uuid4())},
        json={
            "title": "M12 合成制度测验",
            "subject": "员工培训",
            "config": config,
            "questions": stats["questions"],
        },
    )
    assert saved.status_code == 201
    paper = saved.json()
    share = "/api/v1/share/exams/" + paper["share_token"]
    results = []
    # 通过匿名公开入口提交。用正确选项和另一有效选项构造两组确定性评分。
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as guest:
        public = (await guest.get(share)).json()
        assert all("correct_answer" not in q for q in public["questions"])
        for name, expected in (("合成甲", 100), ("合成乙", 0)):
            answers = []
            for q in paper["questions"]:
                key = q["correct_answer"]
                choice = key if expected else ("B" if key == "A" else "A")
                answers.append({"question_id": q["id"], "answer": choice})
            submitted = await guest.post(
                share + "/submit",
                json={"student_name": name, "department": "合成培训组", "answers": answers},
            )
            assert submitted.status_code == 200 and submitted.json()["score"] == expected
            result = submitted.json()["result_id"]
            assert (await client.get(f"{R}/{result}")).json()["score"] == expected
            assert (await other_client.get(f"{R}/{result}")).status_code == 404
            results.append(result)
    print("Dify type=5 single-choice=2, local grading=100/100,0/100", flush=True)
    return paper["id"], results


async def verify(client, db, expected_ids):
    owner = UUID((await client.get("/api/v1/auth/me")).json()["id"])
    # 直接按测试账户查持久化数据，分子取实际引用列表和成绩，不复用看板的统计函数。
    sql = text("""
        SELECT
          (SELECT count(*) FROM conversations WHERE owner_id = :owner),
          (SELECT count(*) FROM documents WHERE owner_id = :owner),
          (SELECT count(*) FROM documents WHERE owner_id = :owner AND processing_status = 'completed'),
          (SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id
             WHERE c.owner_id = :owner AND m.role = 'assistant' AND m.context->>'status' = 'complete'),
          (SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id
             WHERE c.owner_id = :owner AND m.role = 'assistant' AND jsonb_array_length(m.context->'sources') > 0),
          (SELECT count(*) FROM exam_results WHERE author_id = :owner),
          (SELECT count(*) FROM exam_results WHERE author_id = :owner AND score >= full_score * 0.6)
    """)
    counts = (await db.execute(sql, {"owner": owner})).one()
    assert tuple(counts) == ((1, 1, 1, 2, 1, 2, 1) if expected_ids else (0,) * 7)
    chats, docs, completed, answers, cited, results, passed = counts
    report = (await client.get(STATS + "/dashboard")).json()
    assert not report["unavailable"] and report["scope"] == "personal"
    metric = report["metrics"]["conversations"]
    assert metric["current"] == metric["total"] == chats
    export = await client.get(STATS + "/export")
    assert export.status_code == 200
    rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert next(r[2:5] for r in rows if r[:2] == ["指标", metric["label"]]) == [
        str(chats),
        "0",
        str(chats),
    ]
    ratios = {r["key"]: r for r in report["ratios"]}
    pairs = {
        "documents": (completed, docs),
        "answers": (cited, answers),
        "results": (passed, results),
    }
    for key, (n, d) in pairs.items():
        ratio = ratios[key]
        pct = n * 100 / d if d else None
        assert (ratio["numerator"], ratio["denominator"], ratio["percent"]) == (n, d, pct)
        values = next(r[2:5] for r in rows if r[:2] == ["业务比率", ratio["label"]])
        assert values[:2] == [str(n), str(d)]
        assert (float(values[2]) if d else None) == pct
        if not d:
            assert values[2] == "—"

    ids = []
    for page in (1, 2):
        recent = (
            await client.get(STATS + "/recent-activities", params={"page": page, "size": 3})
        ).json()
        assert not recent["unavailable"] and recent["total"] == len(expected_ids)
        ids.extend(i["id"] for i in recent["items"])
    assert ids == expected_ids
    notices = (await client.get(STATS + "/notifications")).json()
    assert notices == {"total": 0, "items": [], "unavailable": []}
    print(
        "SQL=dashboard=CSV", pairs, "chats", chats, "activities", len(ids), "notices 0", flush=True
    )


async def test_live_stats(client, other_client, db, tmp_path, monkeypatch):
    assert settings.knowledge_mode == settings.embedding_mode == "live" and settings.rerank_enabled
    assert bool(settings.dify_api_key) and bool(
        settings.knowledge_api_key and settings.embedding_api_key and settings.rerank_api_key
    )
    monkeypatch.setattr(settings, "dify_mode", "live")
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    started = monotonic()
    print(
        "M12-cross-v1",
        sha256(SAMPLE.read_bytes()).hexdigest(),
        settings.knowledge_model,
        settings.embedding_model,
        settings.rerank_model,
        flush=True,
    )
    kb = await create(client, BASES, name="M12 合成知识库")
    doc, chat = await knowledge(client, db, kb)
    assert (await other_client.get(f"{CHATS}/{chat}/messages")).status_code == 404
    paper, results = await exam(client, other_client, doc)
    await verify(
        client,
        db,
        [
            f"result:{results[1]}",
            f"result:{results[0]}",
            f"exam:{paper}",
            f"conversation:{chat}",
            f"document:{doc}",
        ],
    )
    await verify(other_client, db, [])
    for result in results:
        assert (await client.delete(f"{R}/{result}")).status_code == 200
    assert (await client.delete(f"{P}/{paper}")).status_code == 200
    assert (await client.delete(f"{CHATS}/{chat}")).status_code == 204
    assert (await client.delete(f"{BASES}/{kb}")).status_code == 204
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
    await verify(client, db, [])
    print("isolation + cleanup verified", round(monotonic() - started, 2), "s", flush=True)
