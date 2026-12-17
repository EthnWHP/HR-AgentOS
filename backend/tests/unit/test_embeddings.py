"""向量适配器的协议、异常与脱敏，不发外部请求。"""

import json

import httpx
import pytest

from app.adapters import embeddings
from app.core.config import settings
from app.core.errors import AppError


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(settings, "embedding_mode", "live")
    monkeypatch.setattr(settings, "embedding_api_key", "synthetic-test")
    return settings.embedding_model


async def test_batch_and_order(live, monkeypatch):
    sizes = []

    async def send(self, request):
        assert str(request.url) == settings.embedding_base_url + "/embeddings"
        assert request.headers["authorization"] == "Bearer synthetic-test"
        body = json.loads(request.content)
        assert set(body) == {"input", "model", "dimensions", "encoding_format"}
        assert body["model"] == live and body["dimensions"] == 1024
        sizes.append(len(body["input"]))
        rows = [{"index": i, "embedding": [int(t)] * 1024} for i, t in enumerate(body["input"])]
        return httpx.Response(200, json={"data": rows[::-1]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    result = await embeddings.embed_texts([str(i) for i in range(1, 24)], live)
    assert sizes == [10, 10, 3]
    assert [v[0] for v in result] == list(range(1, 24))


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"index": 0, "embedding": [1]}],
        [{"index": 1, "embedding": [1] * 1024}],
        [{"index": 0, "embedding": [0] * 1024}],
        [{"index": 0, "embedding": ["nan"] * 1024}],
        [{"index": 0, "embedding": [True] * 1024}],
        [None],
    ],
)
def test_invalid_vectors(rows):
    with pytest.raises(AppError) as exc:
        embeddings.decode_batch(httpx.Response(200, json={"data": rows}), 1)
    assert exc.value.code == "EMBEDDING_INVALID"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "EMBEDDING_AUTH"),
        (403, "EMBEDDING_AUTH"),
        (429, "EMBEDDING_LIMIT"),
        (500, "EMBEDDING_ERROR"),
        (None, "EMBEDDING_NETWORK"),
    ],
)
async def test_errors_do_not_fallback_or_echo(live, monkeypatch, status, code):
    async def send(self, request):
        if status is None:
            raise httpx.ConnectError("private upstream")
        return httpx.Response(status, text="private upstream")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    with pytest.raises(AppError) as exc:
        await embeddings.embed_texts(["private sample"], live)
    assert exc.value.code == code
    assert "private" not in str(exc.value) and "synthetic-test" not in str(exc.value)


async def test_unexpected_model_is_rejected(live):
    with pytest.raises(AppError) as exc:
        await embeddings.embed_texts(["test"], "unknown-model")
    assert exc.value.code == "MODEL_CHANGED"
