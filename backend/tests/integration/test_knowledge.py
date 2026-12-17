"""M07。使用真实 FastAPI、临时 PostgreSQL/pgvector 和隔离目录，不连接模型供应商。"""

import asyncio
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from conftest import sign_up
from pypdf import PdfWriter
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.main import app
from app.models.identity import Role, User
from app.models.knowledge import Document, DocumentChunk, KnowledgeAudit, KnowledgeBase
from app.services import knowledge

BASES = "/api/v1/knowledge-bases"
DOCS = "/api/v1/documents"
MIB = 1024**2
POLICY = "入职材料由人事专员在三个工作日内核验。"
DOCUMENT = POLICY.encode()
LONG_TEXT = ("# 入职指引\n" + POLICY * 180 + "\n# 附录\n纸质原件请归还。").encode()


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    async def forbid_http(*args, **kwargs):
        pytest.fail("集成测试禁止调用真实模型")

    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    monkeypatch.setattr(settings, "embedding_api_key", "")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_http)


@pytest.fixture
async def admin(db):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as http:
        await sign_up(http)
        user = await db.get(User, UUID((await http.get("/api/v1/auth/me")).json()["id"]))
        user.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
        await db.commit()
        yield http


def originals():
    return [p for p in settings.knowledge_dir.rglob("*") if p.is_file()]


async def create(client, name="入职规范", **flags):
    response = await client.post(
        BASES, json={"name": name, **flags}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def upload(client, kb_id, data=DOCUMENT, name="入职材料.txt"):
    return await client.post(
        f"{DOCS}/upload",
        data={"knowledge_base_id": kb_id},
        files={"file": (name, data, "application/octet-stream")},
    )


async def read(client, path, **params):
    response = await client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def search(client, kb_id, question=POLICY):
    return await client.post(f"{BASES}/{kb_id}/search", json={"question": question})


async def index(client, kb_id, data=DOCUMENT, name="入职材料.txt"):
    # ASGITransport 在后台任务结束后才返回；响应快照和二次 GET 分别检验两种状态。
    response = await upload(client, kb_id, data, name)
    assert response.status_code == 202, response.text
    pending = response.json()
    assert pending["processing_status"] == "processing" and not pending["reused"]
    row = await read(client, f"{DOCS}/{pending['id']}")
    assert row["processing_status"] == "completed" and row["chunk_count"] > 0, row
    assert row["knowledge_base_id"] == kb_id and row["file_size"] == len(data)
    assert not {"file_path", "content_hash", "extracted_content", "embedding"} & row.keys()
    return row


async def counts(db, kb_id):
    documents = await db.scalar(
        select(func.count()).select_from(Document).where(Document.knowledge_base_id == UUID(kb_id))
    )
    chunks = await db.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.knowledge_base_id == UUID(kb_id))
    )
    return documents, chunks


async def test_requires_login(anonymous):
    kb_id = str(uuid4())
    assert (await anonymous.get(BASES)).status_code == 401
    assert (await anonymous.get(DOCS)).status_code == 401
    assert (await upload(anonymous, kb_id)).status_code == 401
    assert (await search(anonymous, kb_id)).status_code == 401


async def test_directory_validation_and_pagination(client):
    for fields in (
        {"name": "  "},
        {"name": "文" * 101},
        {"name": "资料", "owner_id": str(uuid4())},
    ):
        response = await client.post(BASES, json=fields, headers={"Idempotency-Key": str(uuid4())})
        assert response.status_code == 422
    key = {"Idempotency-Key": str(uuid4())}
    payload = {"name": "入职规范"}
    created = await client.post(BASES, json=payload, headers=key)
    assert created.status_code == 201
    kb = created.json()
    replay = await client.post(BASES, json=payload, headers=key)
    assert replay.status_code == 200 and replay.json()["id"] == kb["id"]
    assert not kb["is_public"] and kb["is_searchable"]
    assert kb["is_owner"] and kb["can_manage"] and kb["document_count"] == 0
    duplicate = await client.post(
        BASES, json={"name": kb["name"]}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert duplicate.status_code == 409
    other = await create(client, "员工入职材料")
    page = await read(client, BASES, search="入职", page=2, size=1)
    assert (page["page"], page["size"], page["total"], len(page["items"])) == (2, 1, 2, 1)
    assert not page["is_admin"] and page["embedding_model"] == "demo"
    assert (await read(client, BASES, search="员工"))["items"][0]["id"] == other["id"]
    path = f"{BASES}/{kb['id']}"
    assert (await client.put(path, json={"name": other["name"]})).status_code == 409
    assert (await client.put(path, json={"name": "  "})).status_code == 422
    assert (await client.get(BASES, params={"size": 101})).status_code == 422
    assert (await client.get(DOCS, params={"page": 0})).status_code == 422
    for question in ("  ", "问" * 501):
        assert (await search(client, kb["id"], question)).status_code == 422


async def test_upload_chunks_vector_metadata_dedup_and_delete(client, db):
    owner_id = UUID((await read(client, "/api/v1/auth/me"))["id"])
    kb_id = (await create(client))["id"]
    row = await index(client, kb_id, LONG_TEXT, "制度.md")
    path = f"{DOCS}/{row['id']}"
    doc = await db.get(Document, UUID(row["id"]))
    assert doc.content_hash == sha256(LONG_TEXT).hexdigest()
    assert doc.owner_id == owner_id and POLICY in doc.extracted_content
    (original,) = originals()
    assert not Path(doc.file_path).is_absolute()
    assert original == settings.knowledge_dir / doc.file_path
    assert original.read_bytes() == LONG_TEXT
    chunks = await read(client, path + "/chunks")
    assert chunks["total"] == row["chunk_count"] > 1
    assert [c["chunk_index"] for c in chunks["items"]] == list(range(chunks["total"]))
    assert all(set(c) == {"chunk_index", "content"} for c in chunks["items"])
    assert POLICY in chunks["items"][0]["content"] and "归还" in chunks["items"][-1]["content"]
    page = await read(client, path + "/chunks", page=2, size=1)
    assert page["items"] == chunks["items"][1:2] and page["total"] == chunks["total"]
    vector_count = await db.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(
            DocumentChunk.document_id == doc.id,
            DocumentChunk.owner_id == owner_id,
            DocumentChunk.knowledge_base_id == UUID(kb_id),
            func.vector_dims(DocumentChunk.embedding) == 1024,
        )
    )
    assert vector_count == chunks["total"]
    duplicate = await upload(client, kb_id, LONG_TEXT, "改名后.md")
    assert duplicate.status_code == 200 and duplicate.json()["reused"]
    assert duplicate.json()["id"] == row["id"] and originals() == [original]
    assert (await read(client, BASES))["items"][0]["document_count"] == 1
    assert (await read(client, DOCS, knowledge_base_id=kb_id))["total"] == 1
    assert await counts(db, kb_id) == (1, chunks["total"])
    own_results = (await search(client, kb_id)).json()["items"]
    assert own_results and POLICY in own_results[0]["content"]
    assert (await client.delete(path)).status_code == 204
    assert (await client.get(path)).status_code == 404
    assert (await client.get(path + "/chunks")).status_code == 404
    assert (await read(client, BASES))["items"][0]["document_count"] == 0
    assert await counts(db, kb_id) == (0, 0) and not originals()


async def test_independent_copies_and_missing_original_rebuild(client, db):
    first = (await create(client))["id"]
    second = (await create(client, "入职培训"))["id"]
    a = await index(client, first, LONG_TEXT)
    (original,) = originals()
    b = await index(client, second, LONG_TEXT)
    assert a["id"] != b["id"] and len(originals()) == 2
    chunks_a = await read(client, f"{DOCS}/{a['id']}/chunks")
    assert chunks_a == await read(client, f"{DOCS}/{b['id']}/chunks")
    old_ids = set(
        await db.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id == UUID(a["id"])))
    )
    original.unlink()
    rebuilt = await index(client, first, LONG_TEXT)
    assert rebuilt["id"] == a["id"] and len(originals()) == 2
    assert await counts(db, first) == (1, a["chunk_count"])
    assert not await db.scalar(select(DocumentChunk.id).where(DocumentChunk.id.in_(old_ids)))
    assert (await client.delete(f"{BASES}/{first}")).status_code == 204
    assert (await search(client, first)).status_code == 404
    assert await counts(db, first) == (0, 0) and len(originals()) == 1
    assert await counts(db, second) == (1, b["chunk_count"])
    assert originals()[0].read_bytes() == LONG_TEXT
    assert await read(client, f"{DOCS}/{b['id']}/chunks") == chunks_a


@pytest.mark.parametrize("during_indexing", ["duplicate", "delete_document", "delete_base"])
async def test_during_indexing(client, db, monkeypatch, during_indexing):
    kb_id = (await create(client))["id"]
    started, release = asyncio.Event(), asyncio.Event()
    original_embed = knowledge.embed_texts
    calls = 0

    async def pause(texts, model):
        nonlocal calls
        calls += 1
        started.set()
        await asyncio.wait_for(release.wait(), timeout=10)
        return await original_embed(texts, model)

    monkeypatch.setattr(knowledge, "embed_texts", pause)
    first = asyncio.create_task(upload(client, kb_id))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        (pending,) = (await read(client, DOCS, knowledge_base_id=kb_id))["items"]
        assert pending["processing_status"] == "processing"
        if during_indexing == "duplicate":
            second = await asyncio.wait_for(upload(client, kb_id), timeout=5)
            assert second.status_code in (200, 202)
            assert second.json()["reused"] and second.json()["id"] == pending["id"]
        else:
            target = (
                f"{BASES}/{kb_id}"
                if during_indexing == "delete_base"
                else f"{DOCS}/{pending['id']}"
            )
            assert (await client.delete(target)).status_code == 204
    finally:
        release.set()
        response = await first
    assert response.status_code == 202 and response.json()["id"] == pending["id"] and calls == 1
    remaining = int(during_indexing == "duplicate")
    assert len(originals()) == remaining and await counts(db, kb_id) == (remaining, remaining)


async def test_interrupted_upload_recovery_and_concurrent_retry(client, db, monkeypatch):
    kb_id = (await create(client))["id"]
    row = await index(client, kb_id)
    doc = await db.get(Document, UUID(row["id"]))
    # 模拟任务在替换旧分块时服务被重启，磁盘原件与旧索引仍留在库中。
    doc.processing_status = "processing"
    await db.commit()
    await knowledge.recover_interrupted(db.bind)
    failed = await read(client, f"{DOCS}/{row['id']}")
    assert failed["processing_status"] == "failed" and failed["processing_error"]
    assert await counts(db, kb_id) == (1, 0)
    assert [p.read_bytes() for p in originals()] == [POLICY.encode()]

    # 两个请求均已读到 failed，再一起争抢库行锁。取得锁后须重新检查当前状态。
    both_read = Barrier(2, timeout=5)
    parse_document = knowledge.parse_document
    embed = AsyncMock(wraps=knowledge.embed_texts)

    def parse_after_both_read(name, data):
        both_read.wait()
        return parse_document(name, data)

    monkeypatch.setattr(knowledge, "parse_document", parse_after_both_read)
    monkeypatch.setattr(knowledge, "embed_texts", embed)
    responses = await asyncio.gather(upload(client, kb_id), upload(client, kb_id))
    assert all(r.status_code in (200, 202) and r.json()["id"] == row["id"] for r in responses)
    assert sum(r.json()["reused"] for r in responses) == 1
    embed.assert_awaited_once()
    assert await counts(db, kb_id) == (1, 1) and len(originals()) == 1


@pytest.mark.parametrize("stage", ["embedding", "vector_insert"])
async def test_failure_rolls_back_and_same_record_can_retry(client, db, monkeypatch, stage):
    kb_id = (await create(client))["id"]
    injected = False

    async def fail_model(*args, **kwargs):
        nonlocal injected
        injected = True
        raise RuntimeError("synthetic-private-error")

    def fail_written_chunks(conn, cursor, statement, parameters, context, many):
        # 让 INSERT 真正到达 PostgreSQL，确认失败后回滚了已写入的向量。
        nonlocal injected
        if statement.lower().startswith("insert into document_chunks"):
            injected = True
            raise SQLAlchemyError("synthetic-private-error")

    with monkeypatch.context() as patch:
        if stage == "embedding":
            patch.setattr(knowledge, "embed_texts", fail_model)
        engine = db.bind.sync_engine
        if stage == "vector_insert":
            event.listen(engine, "after_cursor_execute", fail_written_chunks)
        try:
            response = await upload(client, kb_id, LONG_TEXT)
        finally:
            if stage == "vector_insert":
                event.remove(engine, "after_cursor_execute", fail_written_chunks)
    assert response.status_code == 202 and injected
    failed = await read(client, f"{DOCS}/{response.json()['id']}")
    assert failed["processing_status"] == "failed" and failed["chunk_count"] == 0
    assert (
        failed["processing_error"] and "synthetic-private-error" not in failed["processing_error"]
    )
    assert await counts(db, kb_id) == (1, 0) and not originals()
    completed = await index(client, kb_id, LONG_TEXT)
    assert completed["id"] == failed["id"] and not completed["processing_error"]
    assert await counts(db, kb_id) == (1, completed["chunk_count"]) and len(originals()) == 1


@pytest.mark.parametrize("delete_base", [False, True])
async def test_disk_delete_failure_is_visible_and_retryable(client, db, monkeypatch, delete_base):
    kb_id = (await create(client))["id"]
    row = await index(client, kb_id)
    path = f"{BASES}/{kb_id}" if delete_base else f"{DOCS}/{row['id']}"
    (original,) = originals()
    unlink = Path.unlink

    def fail_unlink(self, *args, **kwargs):
        if self == original:
            raise PermissionError("synthetic-private-path")
        return unlink(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_unlink)
        response = await client.delete(path)
    assert response.status_code == 503 and "synthetic-private-path" not in response.text
    assert await counts(db, kb_id) == (1, 1) and original.exists()
    assert (await client.delete(path)).status_code == 204
    assert await counts(db, kb_id) == (0, 0) and not originals()


async def test_partial_cleanup_restores_prior_files(client, db, monkeypatch):
    kb_id = (await create(client))["id"]
    await index(client, kb_id)
    await index(client, kb_id, b"Another policy", "second.txt")
    expected = {p: p.read_bytes() for p in originals()}
    unlink = Path.unlink
    attempts = 0

    def fail_second(path, *args, **kwargs):
        nonlocal attempts
        if path in expected:
            attempts += 1
            if attempts == 2:
                raise PermissionError
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_second)
        assert (await client.delete(f"{BASES}/{kb_id}")).status_code == 503
    assert attempts == 2 and await counts(db, kb_id) == (2, 2)
    assert {p: p.read_bytes() for p in originals()} == expected
    assert (await client.delete(f"{BASES}/{kb_id}")).status_code == 204
    assert not originals()


async def test_crash_recovery_restores_or_cleans_links(client, db):
    kb_id = (await create(client))["id"]
    await index(client, kb_id)
    (path,) = originals()
    path.rename(path.with_suffix(".deleting"))
    path.with_name(f"{uuid4()}.deleting").write_bytes(b"committed deletion")
    await knowledge.recover_interrupted(db.bind)
    assert originals() == [path] and path.read_bytes() == POLICY.encode()


async def test_delete_stops_remaining_batches(client, db, monkeypatch):
    kb_id = (await create(client))["id"]
    embed = knowledge.embed_texts
    sizes = []

    async def remove_after_first_batch(texts, model):
        sizes.append(len(texts))
        assert (await client.delete(f"{BASES}/{kb_id}")).status_code == 204
        return await embed(texts, model)

    monkeypatch.setattr(knowledge, "embed_texts", remove_after_first_batch)
    assert (await upload(client, kb_id, b"a" * 18000)).status_code == 202
    assert sizes == [10] and await counts(db, kb_id) == (0, 0) and not originals()


async def test_failed_model_switch_preserves_original(client, db, monkeypatch):
    kb_id = (await create(client))["id"]
    doc_id = (await index(client, kb_id))["id"]
    row = await db.get(Document, UUID(doc_id))
    row.embedding_model = "retired-model"
    await db.commit()
    assert (await search(client, kb_id)).status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr(knowledge, "embed_texts", AsyncMock(side_effect=RuntimeError))
        assert (await upload(client, kb_id)).status_code == 202
    assert (await read(client, f"{DOCS}/{doc_id}"))["processing_status"] == "failed"
    assert [p.read_bytes() for p in originals()] == [POLICY.encode()]
    assert (await index(client, kb_id))["id"] == doc_id and len(originals()) == 1


async def test_invalid_content_and_large_files_leave_no_artifacts(client, db):
    kb_id = (await create(client))["id"]
    writer, blank = PdfWriter(), BytesIO()
    writer.add_blank_page(width=100, height=100)
    writer.write(blank)
    for name, data in (
        ("空.txt", b""),
        ("旧版.doc", b"legacy"),
        ("表格.xlsx", b"sheet"),
        ("图片.pdf", blank.getvalue()),
        ("破损.docx", b"bad zip"),
    ):
        response = await upload(client, kb_id, data, name)
        assert response.status_code == 422 and response.json()["message"]
    too_large = await upload(client, kb_id, b"1" * (51 * MIB))
    assert too_large.status_code == 413 and too_large.json()["code"] == "DOCUMENT_TOO_LARGE"
    too_many = await upload(client, kb_id, b"1" * (5000 * 1500 + 1))
    assert too_many.status_code == 413 and too_many.json()["code"] == "DOCUMENT_TOO_MANY_CHUNKS"
    assert await counts(db, kb_id) == (0, 0) and not originals()
    body = DOCUMENT.ljust(49 * MIB, b" ")
    row = await index(client, kb_id, body)
    assert row["chunk_count"] == 1 and originals()[0].stat().st_size == 49 * MIB
    assert (await client.delete(f"{BASES}/{kb_id}")).status_code == 204
    assert await counts(db, kb_id) == (0, 0) and not originals()


async def denied_access(http, kb_id, doc_id):
    path = f"{DOCS}/{doc_id}"
    for response in (
        await http.get(path),
        await http.get(path + "/chunks"),
        await http.delete(path),
        await upload(http, kb_id),
    ):
        assert response.status_code in (403, 404) and POLICY not in response.text
    listing = await http.get(DOCS, params={"knowledge_base_id": kb_id})
    if listing.status_code == 200:
        assert listing.json()["total"] == 0 and not listing.json()["items"]
    else:
        assert listing.status_code in (403, 404)


async def shared_hit(http, kb_id, doc_id):
    response = await search(http, kb_id)
    assert response.status_code == 200 and POLICY not in response.text
    (hit,) = response.json()["items"]
    assert set(hit) == {"file_name", "document_id", "chunk_index", "score"}
    assert hit["document_id"] == doc_id and hit["chunk_index"] == 0
    assert hit["file_name"] == "入职材料.txt" and hit["score"] > 0


async def test_public_search_never_grants_document_access(client, other_client, admin):
    kb_id = (await create(client))["id"]
    path = f"{BASES}/{kb_id}"
    doc_id = (await index(client, kb_id))["id"]
    for viewer in (other_client, admin):
        assert kb_id not in {b["id"] for b in (await read(viewer, BASES))["items"]}
        assert (await search(viewer, kb_id)).status_code == 404
        await denied_access(viewer, kb_id, doc_id)
        assert (await viewer.put(path, json={"name": "越权"})).status_code == 404
        assert (await viewer.delete(path)).status_code == 404
    assert (await client.put(path, json={"is_public": True})).status_code == 200
    for viewer in (other_client, admin):
        public = next(b for b in (await read(viewer, BASES))["items"] if b["id"] == kb_id)
        assert not public["is_owner"] and not public["can_manage"]
        assert (await viewer.put(path, json={"name": "越权"})).status_code == 404
        assert (await viewer.delete(path)).status_code == 404
        await denied_access(viewer, kb_id, doc_id)
        await shared_hit(viewer, kb_id, doc_id)
    assert (await client.put(path, json={"is_searchable": False})).status_code == 200
    for viewer in (other_client, admin):
        assert (await search(viewer, kb_id)).status_code == 404
        assert kb_id not in {b["id"] for b in (await read(viewer, BASES))["items"]}
    assert (await search(client, kb_id)).status_code == 404
    assert (await client.delete(path)).status_code == 204


async def test_legacy_admin_can_manage_own_knowledge_and_changes_are_audited(
    admin, other_client, db
):
    actor = UUID((await read(admin, "/api/v1/auth/me"))["id"])
    kb_id = (await create(admin, is_searchable=False))["id"]
    path = f"{BASES}/{kb_id}"
    doc_id = (await index(admin, kb_id))["id"]
    directory = await read(admin, BASES, search="入职规范")
    assert not directory["is_admin"] and any(
        b["id"] == kb_id and b["is_owner"] and b["can_manage"] for b in directory["items"]
    )
    assert POLICY in (await read(admin, f"{DOCS}/{doc_id}/chunks"))["items"][0]["content"]
    initial = {"name": "入职规范", "is_public": False, "is_searchable": False}
    enabled = {"name": "入职政策", "is_public": True, "is_searchable": True}
    disabled = {**enabled, "name": "修订中", "is_searchable": False}
    assert (await admin.put(path, json=enabled)).status_code == 200
    await shared_hit(other_client, kb_id, doc_id)
    await denied_access(other_client, kb_id, doc_id)
    assert POLICY in (await search(admin, kb_id)).json()["items"][0]["content"]
    assert (await admin.put(path, json=disabled)).status_code == 200
    assert (await search(other_client, kb_id)).status_code == 404
    assert (await admin.delete(path)).status_code == 204
    assert await counts(db, kb_id) == (0, 0) and not originals()
    assert await db.get(KnowledgeBase, UUID(kb_id)) is None
    logs = (
        await db.scalars(
            select(KnowledgeAudit)
            .where(
                KnowledgeAudit.actor_id == actor, KnowledgeAudit.knowledge_base_id == UUID(kb_id)
            )
            .order_by(KnowledgeAudit.created_at)
        )
    ).all()
    assert [(a.before, a.after) for a in logs if a.before and a.after] == [
        (initial, enabled),
        (enabled, disabled),
    ]
