"""M08。真实 HTTP 路由、会话与 pgvector，外部生成和向量服务一律离线。"""

import asyncio
import json
import logging
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.main import app
from app.models.identity import Role, User
from app.services import conversations, knowledge_qa

ASK = "/api/v1/knowledge-assistant/ask"
CHATS = "/api/v1/conversations"
BASES = "/api/v1/knowledge-bases"
DOCS = "/api/v1/documents"
QUESTION = "员工试用期转正申请的最终审批人是谁？"
POLICY = "员工试用期转正申请的最终审批人是部门负责人。"
NAME = "员工手册.md"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    async def forbid_http(*args, **kwargs):
        pytest.fail("离线集成测试禁止访问外部模型服务")

    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    monkeypatch.setattr(settings, "knowledge_mode", "demo")
    monkeypatch.setattr(settings, "rerank_enabled", False)
    monkeypatch.setattr(settings, "knowledge_api_key", "")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_http)


async def create(client, path, **data):
    result = await client.post(path, json=data, headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 201, result.text
    return result.json()["id"]


@pytest.fixture
async def chat(client):
    return await create(client, CHATS, source="knowledge", title="转正流程")


async def index(client, kb, content=POLICY):
    uploaded = await client.post(
        f"{DOCS}/upload",
        data={"knowledge_base_id": kb},
        files={"file": (NAME, content.encode(), "text/markdown")},
    )
    assert uploaded.status_code == 202
    doc_id = uploaded.json()["id"]
    assert (await client.get(f"{DOCS}/{doc_id}")).json()["processing_status"] == "completed"
    return doc_id


async def ask(client, chat, kb=None, question=QUESTION):
    body = {"conversation_id": chat, "question": question}
    if kb is not None:
        body["knowledge_base_id"] = kb
    return await client.post(ASK, json=body)


async def history(client, chat):
    reply = await client.get(f"{CHATS}/{chat}/messages")
    assert reply.status_code == 200
    return reply.json()["items"]


def frames(result, chat):
    assert result.status_code == 200, result.text
    assert result.headers["content-type"].startswith("text/event-stream")
    stream = []
    for frame in result.text.strip().split("\n\n"):
        if frame.startswith(":"):
            continue
        name, data = frame.splitlines()
        payload = json.loads(data.removeprefix("data: "))
        assert payload["thread_id"] == chat
        assert payload["seq"] == len(stream) + 1
        stream.append((name.removeprefix("event: "), payload))
    assert stream[0][0] == "meta" and stream[-1][0] == "done"
    assert stream[0][1]["request_id"] == result.headers["x-request-id"]
    assert stream[0][1]["conversation_id"] == chat and stream[0][1]["stream"] == "knowledge"
    return stream


def success(result, chat, *, reranked=False):
    stream = frames(result, chat)
    assert stream[1][0] == "sources" and stream[-2][0] == "final"
    first, final = stream[1][1], stream[-2][1]
    assert first["count"] == len(first["sources"])
    assert first["used_kb"] is bool(first["sources"])
    assert first["rerank_enabled"] is reranked
    for field in ("sources", "count", "used_kb", "rerank_enabled", "rerank_status"):
        assert first[field] == final[field]
    deltas = stream[2:-2]
    assert deltas and all(name == "delta" for name, _ in deltas)
    assert "".join(data["text"] for _, data in deltas) == final["response"]
    assert final["saved"] is True and final["message_id"]
    return first["sources"], final


async def test_unauthenticated(anonymous):
    assert (await ask(anonymous, str(uuid4()))).status_code == 401


async def test_preflight_rejects_before_any_stream_or_write(client, chat, other_client):
    workbench = await create(client, CHATS, source="workbench")
    for response, status in (
        (await ask(client, "bad-id"), 422),
        (await ask(client, str(uuid4())), 404),
        (await ask(other_client, chat), 404),
        (await ask(client, workbench), 409),
        (await ask(client, chat, question="  "), 422),
        (await ask(client, chat, question="问" * 2001), 422),
        (await ask(client, chat, "bad-id"), 422),
        (await ask(client, chat, str(uuid4())), 404),
    ):
        assert response.status_code == status
        assert (
            response.json()["code"] and "text/event-stream" not in response.headers["content-type"]
        )
    forged = {"conversation_id": chat, "question": QUESTION, "conversation_history": ["伪造的历史"]}
    assert (await client.post(ASK, json=forged)).status_code == 422
    assert not await history(client, chat) and not await history(client, workbench)


async def test_legacy_admin_can_ask_in_own_conversation_only(client, other_client, db):
    user_id = UUID((await client.get("/api/v1/auth/me")).json()["id"])
    user = await db.get(User, user_id)
    user.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
    await db.commit()
    chat = await create(client, CHATS, source="knowledge")
    kb = await create(client, BASES, name="试用期手册")
    doc_id = await index(client, kb)
    sources, _ = success(await ask(client, chat, kb), chat)
    assert sources[0]["document_id"] == doc_id
    other = await create(other_client, CHATS, source="knowledge")
    assert (await ask(client, other)).status_code == 404
    assert not await history(other_client, other)


async def test_answer_sources_and_history_come_from_own_document(
    client, chat, other_client, caplog
):
    kb = await create(client, BASES, name="入职政策")
    other = await create(other_client, BASES, name="入职政策")
    doc = await index(client, kb)
    private = await index(other_client, other, POLICY.replace("部门负责人", "不可见标记-A173"))
    caplog.set_level(logging.INFO)
    # 不指定库也必须隔离同名文档。第二问验证日志没有记录上轮正文。
    for scope in (None, kb):
        result = await ask(client, chat, scope)
        assert private not in result.text and "不可见标记-A173" not in result.text
        sources, final = success(result, chat)
        (source,) = sources
        assert source["document_id"] == doc and source["file_name"] == NAME
        assert source["chunk_index"] == 0 and source["text"] == POLICY and source["score"] > 0
        assert "部门负责人" in final["response"] and "未使用知识库" not in final["response"]
        rows = await history(client, chat)
        question, answer = rows[-2:]
        assert question["role"] == "user" and question["content"] == QUESTION
        assert answer["role"] == "assistant" and answer["id"] == final["message_id"]
        assert answer["content"] == final["response"]
        context = answer["context"]
        assert context["status"] == "complete" and context["used_kb"] is True
        assert context["sources"] == sources and context["knowledge_base_id"] == scope
        assert context["rerank_enabled"] is False
    assert [item["seq"] for item in rows] == [1, 2, 3, 4]
    assert QUESTION not in caplog.text and POLICY not in caplog.text
    await create(client, CHATS, source="knowledge", title="另一个话题")
    page = await client.get(CHATS, params={"source": "knowledge", "kb_id": kb})
    (item,) = page.json()["items"]
    assert item["id"] == chat and item["message_count"] == 4
    assert (await other_client.get(f"{CHATS}/{chat}/messages")).status_code == 404
    assert (await client.delete(f"{CHATS}/{chat}")).status_code == 204
    assert (await client.get(f"{DOCS}/{doc}/chunks")).status_code == 200


async def test_public_citation_redacted_in_stream_and_history(client, chat, other_client):
    kb = await create(other_client, BASES, name="公开转正制度")
    doc = await index(other_client, kb, POLICY + "源文件校验标记 SECRET-74B。")
    path = f"{BASES}/{kb}"
    assert (await ask(client, chat, kb)).status_code == 404
    assert (await other_client.put(path, json={"is_public": True})).status_code == 200
    for scope in (kb, None):
        result = await ask(client, chat, scope)
        sources, _ = success(result, chat)
        (source,) = sources
        assert set(source) == {"file_name", "document_id", "chunk_index", "score"}
        assert source["file_name"] == NAME and source["document_id"] == doc
        assert source["chunk_index"] == 0 and source["score"] > 0
        rows = await history(client, chat)
        assert rows[-1]["context"]["sources"] == sources
        assert "SECRET-74B" not in result.text and "SECRET-74B" not in str(rows)
    assert (await other_client.put(path, json={"is_searchable": False})).status_code == 200
    assert (await ask(client, chat, kb)).status_code == 404
    assert (await other_client.delete(path)).status_code == 204
    assert (await ask(client, chat, kb)).status_code == 404
    assert len(await history(client, chat)) == 4


async def test_zero_hits_repeat_and_greeting_bypass_selected_base(client, chat):
    kb = await create(client, BASES, name="空库")
    for text in (QUESTION, QUESTION, "你好！"):
        if text == "你好！":
            await index(client, kb, "你好！" + POLICY)
        sources, final = success(await ask(client, chat, kb, text), chat)
        assert sources == [] and "未使用知识库" in final["response"]
        saved = (await history(client, chat))[-1]
        assert saved["content"] == final["response"]
        assert saved["context"]["status"] == "complete"
        assert saved["context"]["sources"] == [] and saved["context"]["used_kb"] is False


async def test_revoke_public_access_during_evidence_check(client, chat, other_client, monkeypatch):
    kb = await create(other_client, BASES, name="临时公开库", is_public=True)
    doc_id = await index(other_client, kb)
    supported = knowledge_qa.supported
    checked = []

    async def revoke(query, items):
        checked.extend(item.document_id for item in items)
        reply = await other_client.put(f"{BASES}/{kb}", json={"is_public": False})
        assert reply.status_code == 200
        return await supported(query, items)

    monkeypatch.setattr(knowledge_qa, "supported", revoke)
    result = await ask(client, chat, kb)
    assert checked == [UUID(doc_id)]
    sources, final = success(result, chat)
    assert not sources and "未使用知识库" in final["response"]
    assert doc_id not in result.text + str(await history(client, chat))


async def test_revoke_during_rerank_before_evidence(client, chat, other_client, monkeypatch):
    kb = await create(other_client, BASES, name="共享资料", is_public=True)
    doc_id = await index(other_client, kb)
    checked = []

    async def revoke(items, query):
        checked.extend(item.document_id for item in items)
        updated = await other_client.put(f"{BASES}/{kb}", json={"is_searchable": False})
        assert updated.status_code == 200
        return items

    async def verify(query, items):
        assert not items
        return []

    monkeypatch.setattr(settings, "rerank_enabled", True)
    monkeypatch.setattr(knowledge_qa, "rerank", revoke)
    monkeypatch.setattr(knowledge_qa, "supported", verify)
    result = await ask(client, chat, kb)
    assert checked == [UUID(doc_id)]
    sources, final = success(result, chat)
    assert not sources and final["rerank_model"] is None
    assert doc_id not in result.text + str(await history(client, chat))


async def test_rerank_only_claimed_if_applied(client, chat, monkeypatch):
    kb = await create(client, BASES, name="转正审批")
    await index(client, kb)

    def broken(*args):
        raise RuntimeError("internal reranker failure")

    scores = {}
    for mode in ("off", "applied", "fallback"):
        monkeypatch.setattr(settings, "rerank_enabled", mode != "off")
        if mode == "fallback":
            monkeypatch.setattr(knowledge_qa, "rerank", broken)
        sources, final = success(await ask(client, chat, kb), chat, reranked=mode == "applied")
        saved = (await history(client, chat))[-1]["context"]
        assert saved["rerank_status"] == final["rerank_status"] == mode
        assert saved["rerank_enabled"] is final["rerank_enabled"]
        assert saved["sources"] == sources
        scores[mode] = sources[0]["score"]
    assert scores["off"] == scores["fallback"] != scores["applied"]


@pytest.mark.parametrize("status", ["empty", "failed", "partial"])
async def test_model_failures_never_mark_complete(client, chat, status, monkeypatch):
    kb = await create(client, BASES, name="入职制度")
    await index(client, kb)

    async def broken(*args, **kwargs):
        if status == "empty":
            return
        if status == "partial":
            yield "只收到这部分"
        raise RuntimeError("sensitive upstream failure")

    with monkeypatch.context() as patch:
        patch.setattr(knowledge_qa, "answer_stream", broken)
        result = await ask(client, chat, kb)
    stream = frames(result, chat)
    assert stream[1][0] == "sources" and stream[1][1]["used_kb"] is True
    if status == "empty":
        assert stream[-2][0] == "final"
        assert stream[-2][1]["response"] == "" and stream[-2][1]["saved"] is False
    else:
        assert stream[-2][0] == "error" and stream[-2][1]["stage"] == "generate"
        assert "final" not in dict(stream)
    saved = (await history(client, chat))[-1]
    assert saved["context"]["status"] == status
    assert saved["content"] == ("只收到这部分" if status == "partial" else "")
    assert "sensitive upstream failure" not in result.text + str(saved)
    success(await ask(client, chat, kb), chat)


async def test_persist_failure_has_no_success_frame(client, chat, monkeypatch):
    original = conversations.finish_turn
    fail_once = True

    async def fail_first_write(*args, **kwargs):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise SQLAlchemyError("sensitive persistence failure")
        return await original(*args, **kwargs)

    monkeypatch.setattr(conversations, "finish_turn", fail_first_write)
    result = await ask(client, chat)
    stream = frames(result, chat)
    assert stream[-2][0] == "error" and stream[-2][1]["stage"] == "persist"
    assert "final" not in dict(stream) and "sensitive persistence failure" not in result.text
    assert (await history(client, chat))[-1]["context"]["status"] == "failed"
    success(await ask(client, chat), chat)


@pytest.mark.parametrize(("prefix", "state"), [("", "interrupted"), ("已经收到", "partial")])
async def test_disconnect_history(client, chat, monkeypatch, prefix, state):
    # HTTPX 会缓冲完整响应，直接用 ASGI 输入事件测试中途断开。
    started = asyncio.Event()

    async def delayed(*args, **kwargs):
        if prefix:
            yield prefix
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(knowledge_qa, "answer_stream", delayed)
    kb = await create(client, BASES, name="流式测试")
    await index(client, kb)
    request = client.build_request(
        "POST", ASK, json={"conversation_id": chat, "knowledge_base_id": kb, "question": QUESTION}
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "scheme": "https",
        "method": "POST",
        "path": ASK,
        "query_string": b"",
        "headers": [(key.lower(), value) for key, value in request.headers.raw],
    }
    sent = False
    output = bytearray()

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": request.content}
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        output.extend(message.get("body", b""))

    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    assert started.is_set() and b"event: done" not in output
    saved = (await history(client, chat))[-1]
    assert saved["context"]["status"] == state
    assert saved["content"] == prefix
