"""M08 合成制度真实验收。需显式指定此文件和 LIVE_KNOWLEDGE=1，临时数据库用后释放。"""

import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models.conversation import Conversation, Message
from app.models.knowledge import Document, DocumentChunk
from app.services import knowledge_qa

pytestmark = pytest.mark.skipif(os.getenv("LIVE_KNOWLEDGE") != "1", reason="需要显式开启真实验收")
BASES = "/api/v1/knowledge-bases"
CHATS = "/api/v1/conversations"
ASK = "/api/v1/knowledge-assistant/ask"
QUESTION = "试用期转正申请需要提前多久提交，最终由谁审批？"
MISSING = "公司给每位员工每月发放多少元潜水装备津贴？"


async def create(client, path, **fields):
    res = await client.post(path, json=fields, headers={"Idempotency-Key": str(uuid4())})
    assert res.status_code == 201
    return res.json()["id"]


async def ask(client, chat, kb, question):
    response = await client.post(
        ASK, json={"conversation_id": chat, "knowledge_base_id": kb, "question": question}
    )
    assert response.status_code == 200
    stream = []
    for frame in response.text.strip().split("\n\n"):
        if frame.startswith(":"):
            continue
        event, data = frame.splitlines()
        item = json.loads(data.removeprefix("data: "))
        assert item["seq"] == len(stream) + 1
        assert event != "event: error", item["code"]
        stream.append((event.removeprefix("event: "), item))
    assert [k for k, _ in stream[:2]] == ["meta", "sources"]
    assert [k for k, _ in stream[-2:]] == ["final", "done"]
    final = stream[-2][1]
    assert final["saved"] and final["response"] == "".join(
        d["text"] for k, d in stream if k == "delta"
    )
    assert final["sources"] == stream[1][1]["sources"]
    page = (await client.get(f"{CHATS}/{chat}/messages")).json()
    saved = page["items"][-1]
    assert saved["content"] == final["response"] and saved["id"] == final["message_id"]
    assert saved["context"]["sources"] == final["sources"]
    assert saved["context"]["rerank_enabled"] == final["rerank_enabled"]
    # 未应用重排时，历史序列化会省略空值。
    assert saved["context"].get("rerank_model") == final["rerank_model"]
    assert saved["context"]["status"] == "complete"
    print(
        "deltas",
        len(stream) - 4,
        "sources",
        final["count"],
        "rerank",
        final["rerank_status"],
        "history",
        page["total"],
        "answer",
        final["response"][:180],
    )
    return final


async def test_live_knowledge_qa(client, other_client, db, tmp_path, monkeypatch):
    assert settings.knowledge_mode == settings.embedding_mode == "live"
    assert settings.knowledge_api_key and settings.embedding_api_key and settings.rerank_api_key
    print("models", settings.knowledge_model, settings.embedding_model)
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "rerank_enabled", False)
    sample = Path(__file__).resolve().parents[3] / "docs/examples/knowledge/员工手册.md"
    kb = await create(client, BASES, name="员工制度")
    uploaded = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": kb},
        files={"file": (sample.name, sample.read_bytes(), "text/markdown")},
    )
    assert uploaded.status_code == 202
    doc = uploaded.json()["id"]
    chunks = select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == UUID(doc))
    assert await db.scalar(chunks) == 3
    a = await create(client, CHATS, source="knowledge")
    b = await create(other_client, CHATS, source="knowledge")
    # 观测真实改写结果，不替换返回值。
    resolve = knowledge_qa.resolve
    queries = []

    async def record(*args, **kwargs):
        plan = await resolve(*args, **kwargs)
        queries.append(plan.text)
        return plan

    monkeypatch.setattr(knowledge_qa, "resolve", record)
    first = await ask(client, a, kb, QUESTION)
    assert first["used_kb"] and not first["rerank_enabled"] and first["count"] == 1
    source = first["sources"][0]
    assert (
        source["document_id"] == doc
        and source["chunk_index"] == 1
        and "七个工作日" in source["text"]
    )
    assert "部门负责人" in first["response"] and "[1]" in first["response"]
    assert "七" in first["response"] or "7" in first["response"]
    second = await ask(client, a, kb, "那需要附上哪些材料？")
    print("rewritten follow-up", queries[-1][:100])
    assert "转正" in queries[-1] and "总结" in second["response"] and "清单" in second["response"]
    assert second["sources"][0]["document_id"] == doc
    combined = await ask(client, a, kb, "转正申请和临时借用投影仪分别要提前几个工作日办理？")
    assert {hit["chunk_index"] for hit in combined["sources"]} == {1, 2}
    assert "[1]" in combined["response"] and "[2]" in combined["response"]
    print("source order (one-based)", [hit["chunk_index"] + 1 for hit in combined["sources"]])
    for _ in range(2):
        result = await ask(client, a, kb, MISSING)
        assert not result["sources"] and not result["used_kb"]
        assert result["response"].startswith("未使用知识库") and "[1]" not in result["response"]
    greeting = await ask(client, a, kb, "你好！")
    assert greeting["count"] == 0 and greeting["response"].startswith("未使用知识库")
    payload = {"conversation_id": b, "knowledge_base_id": kb, "question": QUESTION}
    assert (await other_client.post(ASK, json=payload)).status_code == 404
    assert (await other_client.get(f"{CHATS}/{a}/messages")).status_code == 404
    assert (await client.put(f"{BASES}/{kb}", json={"is_public": True})).status_code == 200
    monkeypatch.setattr(settings, "rerank_enabled", True)
    shared = await ask(other_client, b, None, QUESTION)
    assert shared["used_kb"] and shared["rerank_enabled"] and shared["rerank_status"] == "applied"
    assert shared["rerank_model"] == settings.rerank_model
    assert "部门负责人" in shared["response"] and shared["sources"][0]["document_id"] == doc
    assert all(
        set(hit) == {"document_id", "file_name", "chunk_index", "score"}
        for hit in shared["sources"]
    )
    assert source["text"] not in shared["response"]
    for account in (client, other_client):
        assert (await account.get(CHATS, params={"kb_id": kb, "source": "knowledge"})).json()[
            "total"
        ] == 1
    assert (await client.put(f"{BASES}/{kb}", json={"is_searchable": False})).status_code == 200
    assert (await other_client.post(ASK, json=payload)).status_code == 404
    # 同一 pytest 会话可包含 Agent 等用例，只统计这一轮创建的两个会话与文档。
    ids = [UUID(a), UUID(b)]
    messages = select(func.count(Message.id)).where(Message.conversation_id.in_(ids))
    conversations = select(func.count(Conversation.id)).where(Conversation.id.in_(ids))
    documents = select(func.count(Document.id)).where(Document.knowledge_base_id == UUID(kb))
    assert await db.scalar(messages) == 14
    assert (await client.delete(f"{CHATS}/{a}")).status_code == 204
    assert (await other_client.delete(f"{CHATS}/{b}")).status_code == 204
    assert (await client.get(f"/api/v1/documents/{doc}/chunks")).json()["total"] == 3
    assert (await client.delete(f"{BASES}/{kb}")).status_code == 204
    for count in (conversations, messages, documents, chunks):
        assert await db.scalar(count) == 0
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
    print("14 messages verified. remaining conversations/messages/docs/chunks/files=0/0/0/0/0")
