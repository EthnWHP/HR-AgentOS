"""验证 HTTP/SSE 层的输入和终态。这里替代身份依赖，真实鉴权见集成测试。"""

import json

import httpx
import pytest

from app.core.auth import current_user
from app.core.config import settings
from app.main import app
from app.services import generation

BASE = "/api/v1/recruitment/"


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, current_user, lambda: object())
    monkeypatch.setattr(settings, "dify_mode", "demo")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as api:
        yield api


@pytest.mark.parametrize(
    "path, body",
    [
        ("requirements/parse", {"requirement_text": "   "}),
        ("jd/generate", {"requirement_text": "A" * 10_001}),
        ("jd/generate", {"requirement_text": "A\x00B"}),
        ("jd/generate", {"requirement_text": "开发工程师", "type": 2}),
        ("scoring-criteria/generate", {"jd_content": ""}),
        ("scoring-criteria/generate", {"jd_content": "A", "extra_requirements": "x" * 2_001}),
    ],
)
async def test_invalid_input_before_stream(client, path, body):
    response = await client.post(BASE + path, json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_INPUT"


async def test_demo_routes(client):
    assert (await client.get(BASE + "generator")).json() == {"mode": "demo"}
    body = {"requirement_text": "职位：产品经理\n工作地点：上海\n工作经验：3年\n学历要求：本科"}
    parsed = await client.post(BASE + "requirements/parse", json=body)
    assert parsed.json()["empty_fields"] == ["salary"]
    response = await client.post(BASE + "jd/generate", json=body)
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text.startswith("event: meta\n")
    assert response.text.endswith("\n\n")
    assert "产品经理" in response.text and "访谈用户" in response.text
    response = await client.post(
        BASE + "scoring-criteria/generate", json={"jd_content": "产品经理"}
    )
    assert "event: artifact\n" in response.text
    assert response.text.index("event: final") < response.text.index("event: done")


async def test_invalid_parse_and_error_frames(client, monkeypatch):
    class Incomplete:
        async def generate(self, branch, query, *, stream=True):
            yield "生成不完整"

    monkeypatch.setattr(settings, "dify_mode", "live")
    monkeypatch.setattr(generation, "DifyClient", Incomplete)
    response = await client.post(BASE + "requirements/parse", json={"requirement_text": "测试"})
    assert response.status_code == 422 and response.json()["code"] == "PARSE_INCOMPLETE"
    stream = await client.post(BASE + "scoring-criteria/generate", json={"jd_content": "测试"})
    assert stream.status_code == 200
    frames = stream.text.strip().split("\n\n")
    assert frames[-1].startswith("event: done")
    assert frames[-2].startswith("event: error")
    error = json.loads(frames[-2].split("data: ")[1])
    assert error["code"] == "CONTENT_BELOW_THRESHOLD"
    assert error["details"]["detected_dimensions"] == 0
