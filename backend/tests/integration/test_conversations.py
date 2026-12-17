"""M08 会话归属与消息持久化。直接驱动回合服务，不调用外部模型。"""

import asyncio
from uuid import UUID, uuid4

import pytest
from conftest import sign_up
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.errors import AppError
from app.models.conversation import Message
from app.models.identity import Role, User
from app.services.conversations import begin_turn, finish_turn, recover_interrupted

BASE = "/api/v1/conversations"


async def read(client, path=BASE, **params):
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def owner(client):
    return UUID((await read(client, "/api/v1/auth/me"))["id"])


async def create(client, source="knowledge", title=None, key=None):
    response = await client.post(
        BASE,
        headers={"Idempotency-Key": str(key or uuid4())},
        json={"source": source, **({"title": title} if title else {})},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def context(kb_id=None, status="complete", sources=None):
    return {
        "knowledge_base_id": str(kb_id) if kb_id else None,
        "status": status,
        "sources": sources or [],
        "used_kb": bool(sources),
        "rerank_enabled": False,
    }


async def test_logged_in_legacy_admin_can_only_read_own_conversations(anonymous, other_client, db):
    assert (await anonymous.get(BASE)).status_code == 401
    await sign_up(anonymous)
    conversation = await create(anonymous)
    foreign = await create(other_client)
    user = await db.get(User, await owner(anonymous))
    user.roles = [await db.scalar(select(Role).filter_by(name="admin"))]
    await db.commit()
    assert [item["id"] for item in (await read(anonymous))["items"]] == [str(conversation)]
    assert (await read(anonymous, f"{BASE}/{conversation}/messages"))["items"] == []
    assert (await anonymous.get(f"{BASE}/{foreign}/messages")).status_code == 404
    assert (await anonymous.delete(f"{BASE}/{foreign}")).status_code == 404


async def test_creation_idempotency_and_source_filter(client, other_client, db):
    key = uuid4()
    headers = {"Idempotency-Key": str(key)}
    data = {"source": "knowledge", "title": "转正审批"}
    for invalid in ({}, {"source": "unknown"}, {**data, "owner_id": str(uuid4())}):
        assert (await client.post(BASE, headers=headers, json=invalid)).status_code == 422
    assert (await client.post(BASE, json=data)).status_code == 422
    cid = await create(client, title=data["title"], key=key)
    replay = await client.post(BASE, headers=headers, json=data)
    assert replay.status_code == 200 and replay.json()["id"] == str(cid)
    assert await create(other_client, title=data["title"], key=key) != cid
    work = await create(client, source="workbench", title=data["title"])
    assert (await read(client, size=1, page=2))["total"] == 2
    assert (await read(client, source="knowledge"))["items"][0]["id"] == str(cid)
    assert (await read(client, source="workbench"))["items"][0]["id"] == str(work)
    for params in ({"page": 0}, {"size": 101}, {"source": "all"}, {"kb_id": "bad"}):
        assert (await client.get(BASE, params=params)).status_code == 422
    assert (await client.get(f"{BASE}/invalid/messages")).status_code == 422
    with pytest.raises(AppError) as exc:
        await begin_turn(db, await owner(client), work, None, "非知识会话")
    assert exc.value.status == 409


async def test_owner_only_and_single_write_for_terminal_message(client, other_client, db):
    cid = await create(client)
    uid, stranger = await owner(client), await owner(other_client)
    path = f"{BASE}/{cid}"
    message_id, history = await begin_turn(db, uid, cid, None, "我的私有问题")
    assert history == []
    assert (await read(other_client))["total"] == 0
    for response in (
        await other_client.get(path),
        await other_client.get(path + "/messages"),
        await other_client.delete(path),
    ):
        assert response.status_code == 404 and "我的私有问题" not in response.text
    with pytest.raises(AppError) as exc:
        await begin_turn(db, stranger, cid, None, "试图跨用户追加")
    assert exc.value.status == 404
    await db.rollback()
    with pytest.raises(AppError):
        await finish_turn(db.bind, stranger, message_id, "越权写入", context())
    assert (await read(client, path))["message_count"] == 2
    pending = (await read(client, path + "/messages"))["items"]
    assert [item["role"] for item in pending] == ["user", "assistant"]
    assert pending[1]["context"]["status"] == "processing"
    await finish_turn(db.bind, uid, message_id, "原始结果", context())
    with pytest.raises(AppError):
        await finish_turn(db.bind, uid, message_id, "迟到结果", context())
    pair = (await read(client, path + "/messages"))["items"]
    assert [item["content"] for item in pair] == ["我的私有问题", "原始结果"]
    assert pair[1]["id"] == str(message_id)


async def test_history_order_pagination_and_kb_filter(client, db):
    uid, cid = await owner(client), await create(client)
    kb, other_kb = uuid4(), uuid4()
    other = await create(client)
    for index, (target, scope) in enumerate(((other, other_kb), (cid, kb), (cid, kb), (cid, None))):
        mid, history = await begin_turn(db, uid, target, scope, f"问{index}")
        if index == 2:
            assert history == [
                {"role": "user", "content": "问1"},
                {"role": "assistant", "content": "答1"},
            ]
        else:
            assert history == []
        await finish_turn(db.bind, uid, mid, f"答{index}", context(scope))

    for scope, target in ((kb, cid), (other_kb, other)):
        result = await read(client, source="knowledge", kb_id=str(scope))
        assert result["total"] == 1 and result["items"][0]["id"] == str(target)
    assert (await read(client, kb_id=str(uuid4())))["total"] == 0
    path = f"{BASE}/{cid}"
    assert (await read(client, path))["message_count"] == 6
    latest = await read(client, path + "/messages", page=1, size=3)
    earlier = await read(client, path + "/messages", page=2, size=3)
    assert latest["total"] == earlier["total"] == 6
    assert [m["seq"] for m in latest["items"]] == [4, 5, 6]
    assert [m["seq"] for m in earlier["items"]] == [1, 2, 3]
    assert earlier["items"][1]["context"]["knowledge_base_id"] == str(kb)
    new = await read(client, path + "/messages", after_seq=4)
    assert [m["content"] for m in new["items"]] == ["问3", "答3"]
    assert (await read(client, path + "/messages", after_seq=6))["items"] == []


async def test_all_bases_turn_is_found_in_each_matched_base_without_exposing_internal_ids(
    client, db
):
    uid, cid = await owner(client), await create(client)
    source_bases = [str(uuid4()), str(uuid4())]
    hits = [
        {"file_name": f"制度{i}.md", "document_id": str(uuid4()), "chunk_index": i, "score": 0.9}
        for i in range(2)
    ]
    mid, _ = await begin_turn(db, uid, cid, None, "全库提问")
    meta = {**context(sources=hits), "source_kb_ids": source_bases}
    await finish_turn(db.bind, uid, mid, "检索到两份资料", meta)
    for kb_id in source_bases:
        result = await read(client, source="knowledge", kb_id=kb_id)
        assert result["total"] == 1 and result["items"][0]["id"] == str(cid)
    items = (await read(client, f"{BASE}/{cid}/messages"))["items"]
    assert items[-1]["context"]["sources"] == hits
    assert "source_kb_ids" not in items[-1]["context"]


async def test_failures_and_public_sources_are_not_reused_as_model_context(client, db):
    uid, cid, kb = await owner(client), await create(client), uuid4()
    for status, content in (
        ("partial", "半句"),
        ("empty", ""),
        ("failed", ""),
        ("interrupted", ""),
    ):
        mid, history = await begin_turn(db, uid, cid, kb, "不完整回合")
        assert history == []
        await finish_turn(db.bind, uid, mid, content, context(kb, status))
    public = {
        "file_name": "公开库.md",
        "document_id": str(uuid4()),
        "chunk_index": 0,
        "score": 0.75,
    }
    mid, history = await begin_turn(db, uid, cid, kb, "从其他账号的公开库提问")
    assert history == []
    await finish_turn(db.bind, uid, mid, "曾公开的结论", context(kb, sources=[public]))
    messages = (await read(client, f"{BASE}/{cid}/messages"))["items"]
    assert [m["context"]["status"] for m in messages if m["role"] == "assistant"] == [
        "partial",
        "empty",
        "failed",
        "interrupted",
        "complete",
    ]
    assert messages[1]["content"] == "半句" and messages[-1]["context"]["sources"] == [public]
    mid, history = await begin_turn(db, uid, cid, kb, "另一问")
    assert all("曾公开的结论" not in m["content"] for m in history)
    await finish_turn(db.bind, uid, mid, "结束", context(kb))


async def test_model_context_limits_do_not_truncate_persisted_messages(client, db):
    uid, cid = await owner(client), await create(client)
    for i in range(10):
        mid, history = await begin_turn(db, uid, cid, None, f"问题{i} " + "甲" * 1000)
        await finish_turn(db.bind, uid, mid, f"回答{i} " + "乙" * 1000, context())
    assert history and len(history) <= 15
    assert max(len(m["content"]) for m in history) <= 900
    assert sum(len(m["content"]) for m in history) <= 6000
    rows = (await read(client, f"{BASE}/{cid}/messages"))["items"]
    assert len(rows) == 20 and all(len(m["content"]) > 1000 for m in rows)


@pytest.mark.parametrize("change", ["disable", "delete"])
async def test_rewriter_does_not_use_stale_sources(client, db, tmp_path, monkeypatch, change):
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    uid, cid = await owner(client), await create(client)
    kb = (
        await client.post(
            "/api/v1/knowledge-bases",
            json={"name": "制度"},
            headers={"Idempotency-Key": str(uuid4())},
        )
    ).json()["id"]
    upload = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": kb},
        files={"file": ("规定.md", "提前五天".encode(), "text/markdown")},
    )
    assert upload.status_code == 202
    doc_id = upload.json()["id"]
    citation = {
        "file_name": "规定.md",
        "document_id": doc_id,
        "chunk_index": 0,
        "text": "提前五天",
        "score": 0.87,
    }
    mid, _ = await begin_turn(db, uid, cid, None, "应提前多久？")
    await finish_turn(
        db.bind,
        uid,
        mid,
        "提前五天。",
        {
            **context(sources=[citation]),
            "count": 1,
            "rerank_enabled": True,
            "rerank_status": "applied",
        },
    )
    mid, history = await begin_turn(db, uid, cid, None, "再次查询")
    assert history[-1] == {"role": "assistant", "content": "提前五天。"}
    await finish_turn(db.bind, uid, mid, "", context(status="empty"))
    if change == "disable":
        assert (
            await client.put(f"/api/v1/knowledge-bases/{kb}", json={"is_searchable": False})
        ).status_code == 200
    else:
        assert (await client.delete(f"/api/v1/documents/{doc_id}")).status_code == 204
    mid, history = await begin_turn(db, uid, cid, None, "现在还一样吗？")
    assert history == [{"role": "user", "content": "应提前多久？"}]
    await finish_turn(db.bind, uid, mid, "暂无依据", context())
    stored = (await read(client, f"{BASE}/{cid}/messages"))["items"][1]["context"]
    assert stored["sources"] == [citation] and stored["count"] == 1
    assert stored["rerank_enabled"] and stored["rerank_status"] == "applied"


async def test_concurrent_turns_recovery_and_cascading_delete(client, db, sessions):
    uid, cid = await owner(client), await create(client)
    path = f"{BASE}/{cid}"

    async def submit():
        async with sessions() as session:
            try:
                mid, _ = await begin_turn(session, uid, cid, None, "同时提交")
                return mid
            except AppError as exc:
                assert exc.status == 409
                return None

    outcomes = await asyncio.wait_for(asyncio.gather(submit(), submit()), timeout=5)
    assert outcomes.count(None) == 1
    assert (await read(client, path))["message_count"] == 2
    await recover_interrupted(db.bind)
    items = (await read(client, path + "/messages"))["items"]
    assert items[-1]["context"]["status"] == "interrupted"
    mid, history = await begin_turn(db, uid, cid, None, "恢复后重试")
    assert not history
    assert (await client.delete(path)).status_code == 204
    with pytest.raises(AppError):
        await finish_turn(db.bind, uid, mid, "删除后迟到的结果", context())
    assert (await client.get(path)).status_code == 404
    assert (await client.get(path + "/messages")).status_code == 404
    assert (
        await db.scalar(select(func.count(Message.id)).where(Message.conversation_id == cid)) == 0
    )


async def test_failed_insert_rolls_back_count_and_both_messages(client, db, sessions):
    uid, cid = await owner(client), await create(client)
    engine = db.bind.sync_engine

    def fail_after_insert(conn, cursor, statement, parameters, ctx, many):
        if statement.lower().startswith("insert into messages"):
            raise SQLAlchemyError("synthetic transaction failure")

    event.listen(engine, "after_cursor_execute", fail_after_insert)
    try:
        with pytest.raises((SQLAlchemyError, AppError)):
            async with sessions() as session:
                await begin_turn(session, uid, cid, None, "失败的提交")
    finally:
        event.remove(engine, "after_cursor_execute", fail_after_insert)
    assert (await read(client, f"{BASE}/{cid}"))["message_count"] == 0
    assert (
        await db.scalar(select(func.count(Message.id)).where(Message.conversation_id == cid)) == 0
    )
