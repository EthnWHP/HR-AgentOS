"""问答兼容接口只连接本地 httpx 替身，不使用真实凭据。"""

import json
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.adapters import knowledge_chat as chat
from app.core.config import settings
from app.core.errors import AppError
from app.services import knowledge_qa as qa
from app.services.knowledge_retrieval import Candidate


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "live")
    monkeypatch.setattr(settings, "knowledge_model", "qwen4-max")
    monkeypatch.setattr(settings, "knowledge_api_key", "synthetic")

    async def forbidden(*args):
        pytest.fail("不应发起真实问答请求")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


def transport(monkeypatch, response):
    async def send(self, request):
        assert str(request.url) == settings.knowledge_base_url + "/chat/completions"
        assert request.headers["authorization"] == "Bearer synthetic"
        body = json.loads(request.content)
        assert body["model"] == settings.knowledge_model and body["enable_thinking"] is False
        if body["stream"]:
            assert "response_format" not in body
        else:
            assert body["response_format"]["type"] == "json_schema"
        if response is None:
            raise httpx.ReadTimeout("private error")
        return response

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)


async def read(stream):
    return "".join([text async for text in stream])


def frame(delta, end=None):
    chunk = {"choices": [{"delta": delta, "finish_reason": end}]}
    return "data: " + json.dumps(chunk) + "\n\n"


async def test_structured_decision(monkeypatch):
    choice = {"message": {"content": '{"intent":"general"}'}, "finish_reason": "stop"}
    transport(monkeypatch, httpx.Response(200, json={"choices": [choice]}))
    assert (await qa.resolve("帮我写首短诗", [])).general


def test_qwen4_schema_and_legacy_compatibility(monkeypatch):
    for data, name in [({"history": []}, "intent"), ({"candidates": []}, "evidence")]:
        options = chat.request_options("JSON", data, stream=False)
        spec = options["json"]["response_format"]["json_schema"]
        assert spec["strict"] is True and spec["name"] == name
        schema = spec["schema"]
        assert schema["additionalProperties"] is False
        if name == "intent":
            assert set(schema["required"]) == {"intent", "query", "keywords"}
        else:
            row = schema["properties"]["evidence"]["items"]
            assert set(row["required"]) == {"index", "quote"}
            assert row["additionalProperties"] is False
    monkeypatch.setattr(settings, "knowledge_model", "qwen3.8-flash")
    options = chat.request_options("JSON", {}, stream=False)
    assert options["json"]["response_format"] == {"type": "json_object"}


async def test_unfinished_decision_is_rejected(monkeypatch):
    choice = {"message": {"content": '{"evidence":[]}'}, "finish_reason": "length"}
    transport(monkeypatch, httpx.Response(200, json={"choices": [choice]}))
    with pytest.raises(AppError) as exc:
        await chat.decide("JSON", {"candidates": []})
    assert exc.value.code == "CHAT_INCOMPLETE"


async def test_model_stream_protocol(monkeypatch):
    body = ": ping\n\n" + frame({"reasoning_content": "private"}) + frame({"content": "业务"})
    body += (
        frame({"content": "答复"}, "stop") + 'data: {"choices":[],"usage":{}}\n\ndata: [DONE]\n\n'
    )
    transport(monkeypatch, httpx.Response(200, text=body))
    assert await read(chat.stream_reply("instruction", {})) == "业务答复"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("data: [DONE]\n\n", "CHAT_INTERRUPTED"),
        (frame({"content": "a"}, "stop"), "CHAT_INTERRUPTED"),
        (frame({"content": "a"}, "length"), "CHAT_INCOMPLETE"),
        (frame({"content": "\x00"}), "CHAT_INVALID"),
        (frame({"content": "a"}, "stop") + frame({"content": "b"}), "CHAT_INVALID"),
        ("data: private downstream text\n\n", "CHAT_INVALID"),
    ],
)
async def test_bad_stream(monkeypatch, body, code):
    transport(monkeypatch, httpx.Response(200, text=body))
    with pytest.raises(AppError) as exc:
        await read(chat.stream_reply("instruction", {}))
    assert exc.value.code == code and "private" not in str(exc.value)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "CHAT_AUTH"),
        (403, "CHAT_AUTH"),
        (429, "CHAT_LIMIT"),
        (500, "CHAT_INVALID"),
        (None, "CHAT_CONNECTION"),
    ],
)
async def test_decision_does_not_leak_upstream(monkeypatch, status, code):
    transport(monkeypatch, httpx.Response(status, text="private") if status else None)
    with pytest.raises(AppError) as exc:
        await chat.decide("question", {})
    assert exc.value.code == code and "private" not in str(exc.value)


async def test_no_key_and_fallback(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_api_key", "")
    with pytest.raises(AppError) as exc:
        await read(chat.stream_reply("system", {}))
    assert exc.value.code == "CHAT_NOT_CONFIGURED"
    assert await qa.resolve("转正流程", []) == qa.Query("转正流程", [])


async def test_rewrite_limited_and_invalid_response_keeps_question(monkeypatch):
    mock = AsyncMock(
        side_effect=[
            {
                "intent": "kb",
                "query": "转正申请条件",
                "keywords": ["转正", "转正", "工作年限", None, 1, "x", " "],
            },
            {"intent": "kb", "query": "bad\x00text"},
            {"intent": "other"},
        ]
    )
    monkeypatch.setattr(qa, "decide", mock)
    assert await qa.resolve("那申请条件呢？", []) == qa.Query("转正申请条件", ["转正", "工作年限"])
    for _ in range(2):
        assert await qa.resolve("测试", []) == qa.Query("测试", [])


def item(text):
    return Candidate(
        document_id=uuid4(),
        knowledge_base_id=uuid4(),
        owner_id=uuid4(),
        file_name="合成.txt",
        chunk_index=0,
        text=text,
        score=0.9,
    )


async def test_fake_evidence_cannot_become_a_source(monkeypatch):
    mock = AsyncMock(
        side_effect=[
            {
                "evidence": [
                    None,
                    {"index": 1, "quote": "不存在"},
                    {"index": 3, "quote": "机密"},
                    {"index": True, "quote": "甲甲"},
                    {"index": 2, "quote": "有效依据"},
                    {"index": 2, "quote": "有效依据"},
                ]
            },
            {},
        ]
    )
    monkeypatch.setattr(qa, "decide", mock)
    candidates = [item("甲甲"), item("这是有效依据")]
    assert await qa.supported("问题", candidates) == [candidates[1]]
    with pytest.raises(AppError, match="核验"):
        await qa.supported("另一个问题", candidates)


def mock_stream(monkeypatch, parts):
    async def generate(*args):
        for part in parts:
            yield part

    monkeypatch.setattr(qa, "stream_reply", generate)


async def test_cross_frame_numbered_references(monkeypatch):
    mock_stream(monkeypatch, ["依据[", "1", "]。", "虚假[9", "]"])
    source = item("某项制度")
    evidence = qa.Evidence("提问", [source], "off")
    assert await read(qa.checked_answer("题", evidence, source.owner_id)) == "依据[1]。虚假"
    mock_stream(monkeypatch, ["无来源[1]"])
    assert (
        await read(qa.checked_answer("题", qa.Evidence("题", [], "off"), source.owner_id))
        == qa.GENERAL_MARK + "无来源"
    )


@pytest.mark.parametrize("text", ["短篇公开条文不可整段复制", "这是公开制度的连续原文。" * 5])
async def test_public_verbatim_copy_stopped_before_output(monkeypatch, text):
    mock_stream(monkeypatch, [text[:5], text[5:]])
    stream = qa.checked_answer("给我原文", qa.Evidence("题", [item(text)], "off"), uuid4())
    with pytest.raises(AppError, match="概述"):
        await anext(stream)


async def test_shared_paraphrase_and_empty_answer(monkeypatch):
    mock_stream(monkeypatch, ["申请交给部门负责人", "审批。[1]"])
    answer = qa.checked_answer(
        "谁审批", qa.Evidence("题", [item("转正审批最终由部门负责人完成。")], "off"), uuid4()
    )
    assert await read(answer) == "申请交给部门负责人审批。[1]"
    mock_stream(monkeypatch, ["  ", "\n"])
    assert await read(qa.checked_answer("题", qa.Evidence("题", [], "off"), uuid4())) == ""
    mock_stream(monkeypatch, ["字" * 16001])
    with pytest.raises(AppError, match="过长"):
        await read(qa.checked_answer("题", qa.Evidence("题", [], "off"), uuid4()))


@pytest.mark.parametrize("agent,field", [(True, "LLM_API_KEY"), (False, "KNOWLEDGE_API_KEY")])
async def test_auth_error_identifies_only_the_relevant_key(monkeypatch, agent, field):
    monkeypatch.setattr(settings, "llm_api_key", "synthetic-agent")

    async def unauthorized(self, request):
        return httpx.Response(401, text="upstream-private")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", unauthorized)
    with pytest.raises(AppError, match=field) as err:
        await read(chat.stream_reply("prompt", {}, agent=agent))
    assert "synthetic" not in str(err.value) and "upstream-private" not in str(err.value)
