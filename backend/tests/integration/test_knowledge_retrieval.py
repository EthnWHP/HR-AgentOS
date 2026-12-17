"""M08。通过 M07 上传合成文档，在临时 PostgreSQL 中运行真实检索 SQL。"""

from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.errors import AppError
from app.models.knowledge import Document
from app.services import knowledge_retrieval as retrieval

BASES = "/api/v1/knowledge-bases"
DOCS = "/api/v1/documents"
POLICY = "青石计划的公章外借申请须由法务主管复核。"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    async def forbid_external_http(*args, **kwargs):
        pytest.fail("检索集成测试禁止访问外部模型")

    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    monkeypatch.setattr(settings, "embedding_api_key", "")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_external_http)


async def index(client):
    created = await client.post(
        BASES, json={"name": "青石计划"}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert created.status_code == 201
    kb_id = created.json()["id"]
    uploaded = await client.post(
        DOCS + "/upload",
        data={"knowledge_base_id": kb_id},
        files={"file": ("印章制度.txt", POLICY.encode(), "text/plain")},
    )
    assert uploaded.status_code == 202
    doc_id = uploaded.json()["id"]
    assert (await client.get(f"{DOCS}/{doc_id}")).json()["processing_status"] == "completed"
    user_id = (await client.get("/api/v1/auth/me")).json()["id"]
    return UUID(user_id), UUID(kb_id), UUID(doc_id)


async def search(db, user_id, kb_id=None):
    return await retrieval.retrieve(
        db.bind, user_id, kb_id, POLICY, POLICY, ["公章外借", "法务主管"]
    )


async def test_scope_same_filename_public_citations_and_revocation(client, other_client, db):
    # 两人上传同名、同正文的文件，不能按名称或内容合并，更不能越权。
    viewer, mine, my_doc = await index(client)
    owner, theirs, other_doc = await index(other_client)
    await retrieval.check_scope(db, viewer, None)
    await retrieval.check_scope(db, viewer, mine)
    for invalid in (theirs, uuid4()):
        with pytest.raises(AppError) as exc:
            await retrieval.check_scope(db, viewer, invalid)
        assert exc.value.status == 404
    with pytest.raises(AppError) as exc:
        await search(db, viewer, theirs)
    assert exc.value.status == 404
    ids = {hit.document_id for hit in await search(db, viewer)}
    assert my_doc in ids and other_doc not in ids

    path = f"{BASES}/{theirs}"
    assert (await other_client.put(path, json={"is_public": True})).status_code == 200
    await retrieval.check_scope(db, viewer, theirs)
    both = await search(db, viewer)
    assert {my_doc, other_doc} <= {hit.document_id for hit in both}
    (own,) = await search(db, viewer, mine)
    (public,) = await search(db, viewer, theirs)
    assert own.document_id == my_doc and own.source(viewer)["text"] == POLICY
    assert public.knowledge_base_id == theirs and public.owner_id == owner
    assert public.source(viewer) == {
        "document_id": str(other_doc),
        "file_name": "印章制度.txt",
        "chunk_index": 0,
        "score": public.score,
    }
    assert public.score > 0
    assert await retrieval.recheck(db.bind, viewer, mine, [public, own]) == [own]

    # 在等待模型期间撤销公开或关闭检索，已经召回的证据也必须失效。
    assert (await other_client.put(path, json={"is_public": False})).status_code == 200
    assert await retrieval.recheck(db.bind, viewer, None, [public, own]) == [own]
    assert (await other_client.put(path, json={"is_searchable": False})).status_code == 200
    with pytest.raises(AppError) as exc:
        await retrieval.check_scope(db, owner, theirs)
    assert exc.value.status == 404
    assert other_doc not in {hit.document_id for hit in await search(db, owner)}
    assert await retrieval.recheck(db.bind, owner, theirs, [public]) == []
    assert (await client.delete(f"{DOCS}/{my_doc}")).status_code == 204
    assert await retrieval.recheck(db.bind, viewer, mine, [own]) == []


@pytest.mark.parametrize(
    "change",
    [
        {"processing_status": "processing"},
        {"processing_status": "failed"},
        {"embedding_model": "retired-model"},
    ],
)
async def test_even_exact_text_requires_completed_current_index(client, db, change):
    viewer, kb_id, doc_id = await index(client)
    hits = await search(db, viewer, kb_id)
    assert len(hits) == 1
    # 保留旧分块和完全匹配的向量，单独验证两路均校验最新文档状态。
    await db.execute(update(Document).where(Document.id == doc_id).values(**change))
    await db.commit()
    assert await search(db, viewer, kb_id) == []
    assert await retrieval.recheck(db.bind, viewer, kb_id, hits) == []


@pytest.mark.parametrize("failed_route", ["_lexical", "_semantic"])
async def test_single_path_failure_still_finds_unique_chunk(client, db, monkeypatch, failed_route):
    viewer, kb_id, doc_id = await index(client)
    failure = (
        SQLAlchemyError("synthetic database error")
        if failed_route == "_lexical"
        else AppError(502, "EMBEDDING_NETWORK", "synthetic embedding error")
    )
    mock = AsyncMock(side_effect=failure)
    monkeypatch.setattr(retrieval, failed_route, mock)
    # 语义路使用改写句，词法路使用中文扩展词，原问题本身不包含主题。
    (hit,) = await retrieval.retrieve(
        db.bind, viewer, kb_id, "这件事归谁管？", POLICY, ["公章外借", "法务主管"]
    )
    mock.assert_awaited_once()
    assert hit.document_id == doc_id and hit.text == POLICY and hit.score > 0


async def test_both_paths_unavailable_is_distinct_from_no_match(client, db, monkeypatch, caplog):
    viewer, kb_id, _ = await index(client)
    unrelated = "南极企鹅栖息地"
    assert await retrieval.retrieve(db.bind, viewer, kb_id, unrelated, unrelated, []) == []
    for method in ("_lexical", "_semantic"):
        monkeypatch.setattr(retrieval, method, AsyncMock(side_effect=SQLAlchemyError(POLICY)))
    with pytest.raises(AppError) as exc:
        await search(db, viewer, kb_id)
    assert (exc.value.status, exc.value.code) == (503, "RETRIEVAL_FAILED")
    assert POLICY not in exc.value.message and POLICY not in caplog.text
