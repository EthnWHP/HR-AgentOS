"""显式执行的 M07 真实向量验收。用 conftest 的临时数据库与合成账号，不读取用户文件。"""

import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models.knowledge import Document, DocumentChunk, KnowledgeBase

pytestmark = pytest.mark.skipif(
    os.environ.get("LIVE_KNOWLEDGE") != "1", reason="需显式设置 LIVE_KNOWLEDGE=1"
)


async def test_live_knowledge(client, other_client, db, tmp_path, monkeypatch):
    assert settings.embedding_mode == "live" and settings.embedding_api_key
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    sample = Path(__file__).resolve().parents[3] / "docs/examples/knowledge/员工手册.md"
    bases = "/api/v1/knowledge-bases"
    docs = "/api/v1/documents"
    created = await client.post(
        bases, json={"name": "员工手册"}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert created.status_code == 201
    kb = created.json()
    endpoint = f"{bases}/{kb['id']}"
    question = {"question": "试用期转正申请需要提前多久提交，最终由谁审批？"}

    async def upload():
        return await client.post(
            docs + "/upload",
            data={"knowledge_base_id": kb["id"]},
            files={"file": (sample.name, sample.read_bytes(), "text/markdown")},
        )

    pending = await upload()
    assert pending.status_code == 202 and not pending.json()["reused"]
    doc_id = pending.json()["id"]
    doc_url = f"{docs}/{doc_id}"
    doc = (await client.get(doc_url)).json()
    assert doc["processing_status"] == "completed", doc["processing_error"]
    assert doc["embedding_model"] == settings.embedding_model
    dims = (
        await db.scalars(
            select(func.vector_dims(DocumentChunk.embedding)).where(
                DocumentChunk.document_id == UUID(doc_id)
            )
        )
    ).all()
    assert dims == [1024, 1024, 1024]
    record = await db.get(Document, UUID(doc_id))
    assert (tmp_path / record.file_path).read_bytes() == sample.read_bytes()
    assert record.extracted_content == sample.read_text().strip()
    print("model", doc["embedding_model"], "dimensions", dims, "original and extracted text OK")
    again = await upload()
    assert again.status_code == 200 and again.json()["id"] == doc_id and again.json()["reused"]
    assert (await other_client.post(endpoint + "/search", json=question)).status_code == 404
    assert (await client.put(endpoint, json={"is_public": True})).status_code == 200
    other_results = await other_client.post(endpoint + "/search", json=question)
    assert other_results.status_code == 200
    hits = other_results.json()["items"]
    assert hits[0]["document_id"] == doc_id and hits[0]["chunk_index"] == 1
    assert all(set(hit) == {"file_name", "document_id", "chunk_index", "score"} for hit in hits)
    assert (await other_client.get(doc_url + "/chunks")).status_code == 404
    assert (await other_client.delete(doc_url)).status_code == 404
    print("public top hit", hits[0]["chunk_index"], round(hits[0]["score"], 4), sorted(hits[0]))
    assert (await client.put(endpoint, json={"is_searchable": False})).status_code == 200
    assert (await other_client.post(endpoint + "/search", json=question)).status_code == 404
    assert (await client.delete(endpoint)).status_code == 204
    for table in (KnowledgeBase, Document, DocumentChunk):
        assert await db.scalar(select(func.count()).select_from(table)) == 0
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
    print("private, preview, delete, disabled -> 404. remaining bases/docs/chunks/files: 0/0/0/0")
