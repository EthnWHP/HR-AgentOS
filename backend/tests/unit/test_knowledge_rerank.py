import json
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.adapters import knowledge_rerank as adapter
from app.core.config import settings
from app.services import knowledge_qa as qa
from app.services.knowledge_retrieval import Candidate


@pytest.fixture
def candidates(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "live")
    monkeypatch.setattr(settings, "knowledge_api_key", "synthetic-chat")
    monkeypatch.setattr(settings, "rerank_enabled", True)
    monkeypatch.setattr(settings, "rerank_api_key", "synthetic")
    return [
        Candidate(uuid4(), uuid4(), uuid4(), "保密文件名", i, content, score)
        for i, (content, score) in enumerate([("调休结转", 0.9), ("年假结转", 0.7)])
    ]


def transport(monkeypatch, rows):
    async def send(self, request):
        assert str(request.url) == settings.rerank_base_url
        assert request.headers["authorization"] == "Bearer synthetic"
        assert json.loads(request.content) == {
            "model": "qwen3.7-text-rerank",
            "input": {"query": "年假", "documents": ["调休结转", "年假结转"]},
            "parameters": {"top_n": 2},
        }
        if rows is None:
            raise httpx.ReadTimeout("private")
        if rows == 429:
            return httpx.Response(429, text="private")
        return httpx.Response(200, json={"output": {"results": rows}})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)


def hit(i, s):
    return {"index": i, "relevance_score": s}


async def test_sort_original_indexes_and_ties(candidates, monkeypatch):
    transport(monkeypatch, [hit(1, 0.98), hit(0, 0.13)])
    ranked = await qa.rerank(candidates, "年假")
    assert [(c.chunk_index, c.score) for c in ranked] == [(1, 0.98), (0, 0.13)]
    assert ranked[0].key == candidates[1].key and candidates[0].score == 0.9
    transport(monkeypatch, [hit(1, 0.5), hit(0, 0.5)])
    assert [c.key for c in await qa.rerank(candidates, "年假")] == [c.key for c in candidates]


@pytest.mark.parametrize(
    "rows",
    [
        None,
        429,
        [],
        [hit(0, 1), hit(0, 0)],
        [hit(1, 1), hit(2, 0)],
        [hit(False, 1), hit(1, 0)],
        [hit(0, 1.1), hit(1, 0)],
        [hit(0, "nan"), hit(1, 1)],
    ],
)
async def test_bad_rerank_preserves_fusion(candidates, monkeypatch, rows, caplog):
    transport(monkeypatch, rows)
    monkeypatch.setattr(qa, "resolve", AsyncMock(return_value=qa.Query("年假", [])))
    monkeypatch.setattr(qa, "retrieve", AsyncMock(return_value=candidates))

    async def verify(*args):
        return args[-1]

    monkeypatch.setattr(qa, "supported", verify)
    monkeypatch.setattr(qa, "recheck", verify)
    evidence = await qa.prepare(None, uuid4(), None, "年假", [])
    assert evidence.rerank_status == "fallback" and evidence.rerank_model is None
    assert [c.score for c in evidence.items] == [0.9, 0.7]
    assert "private" not in caplog.text and "年假" not in caplog.text


async def test_no_credentials_no_call(monkeypatch):
    monkeypatch.setattr(settings, "rerank_api_key", "")
    with pytest.raises(ValueError):
        await adapter.score_documents("问题", ["原文"])
