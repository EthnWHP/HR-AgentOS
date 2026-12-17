"""Dify 协议替身。所有请求均由 MockTransport 就地接收。"""

import json

import httpx
import pytest

from app.adapters.dify import DifyClient
from app.core.config import settings
from app.core.errors import AppError
from app.services import generation


@pytest.fixture(autouse=True)
def synthetic_settings(monkeypatch):
    monkeypatch.setattr(settings, "dify_mode", "live")
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid/v1/")
    monkeypatch.setattr(settings, "dify_api_key", "synthetic-key")
    monkeypatch.setattr(settings, "dify_user", "synthetic-user")


async def collect(source):
    return "".join([part async for part in source])


async def test_payloads_match_workflow(monkeypatch):
    calls = []

    def handle(request):
        assert request.url.path == "/v1/chat-messages"
        assert request.headers["authorization"] == "Bearer synthetic-key"
        payload = json.loads(request.content)
        calls.append(payload)
        assert payload["user"] == "synthetic-user"
        assert payload["conversation_id"] == ""
        if payload["response_mode"] == "blocking":
            fields = dict.fromkeys(generation.FIELDS, "")
            return httpx.Response(200, json={"data": {"answer": json.dumps(fields)}})
        return httpx.Response(
            200,
            text='event: ping\n\ndata: {"event":"message","answer":"测试"}\n\n'
            'data: {"event":"agent_message","answer":"文本"}\r\n\r\n'
            'data: {"event":"message_end"}\r\n\r\n',
        )

    client = DifyClient(httpx.MockTransport(handle))
    monkeypatch.setattr(generation, "DifyClient", lambda: client)
    assert (await generation.parse_requirements("岗位")).job_title == ""
    assert await collect(generation.generate_jd("岗位")) == "测试文本"
    assert await collect(generation.generate_criteria("职位描述", "额外要求")) == "测试文本"
    assert [call["inputs"] for call in calls] == [{"type": 1}, {"type": 1}, {"type": 2}]
    assert "仅输出" in calls[0]["query"] and "岗位" in calls[0]["query"]
    assert "岗位" in calls[1]["query"] and "仅输出" not in calls[1]["query"]
    assert all(word in calls[2]["query"] for word in ("职位描述", "额外要求", "40%", "30%", "15%"))


@pytest.mark.parametrize("branch", [1, 2])
async def test_same_answer_in_both_modes(branch):
    def handle(request):
        if json.loads(request.content)["response_mode"] == "blocking":
            return httpx.Response(200, json={"answer": "正文"})
        return httpx.Response(200, text='data: {"answer":"正文"}\n\ndata: [DONE]\n\n')

    client = DifyClient(httpx.MockTransport(handle))
    for stream in (True, False):
        assert await collect(client.generate(branch, "测试", stream=stream)) == "正文"


@pytest.mark.parametrize("branch", [0, -1, 9, 8, True, "1", 1.0, None])
async def test_bad_type_never_sends_request(branch):
    client = DifyClient(httpx.MockTransport(lambda _: pytest.fail("不应发送")))
    with pytest.raises(AppError) as error:
        await collect(client.generate(branch, "测试"))
    assert error.value.code == "TYPE_INVALID"


@pytest.mark.parametrize(
    "reply, code",
    [
        (httpx.Response(500, text="上游错误原文"), "GENERATION_FAILED"),
        (httpx.Response(200, text='data: {"event":"error"}'), "GENERATION_FAILED"),
        (httpx.Response(200, text="data: bad"), "GENERATION_FAILED"),
        (httpx.Response(200, text='data: {"answer":"一半"}'), "STREAM_INTERRUPTED"),
        (httpx.ReadTimeout("上游错误原文"), "GENERATION_FAILED"),
        (httpx.RemoteProtocolError("上游错误原文"), "STREAM_INTERRUPTED"),
    ],
)
async def test_no_fallback_or_retry(reply, code, caplog):
    calls = []

    def handle(request):
        calls.append(request.url)
        if isinstance(reply, Exception):
            raise reply
        return reply

    with pytest.raises(AppError) as error:
        client = DifyClient(httpx.MockTransport(handle))
        await collect(client.generate(1, "用户输入原文"))
    assert len(calls) == 1
    assert error.value.code == code
    for private in ("上游错误原文", "synthetic-key", "用户输入原文"):
        assert private not in str(error.value) + caplog.text


def stream_client(parts):
    body = "".join(
        "data: " + json.dumps({"event": "message", "answer": part}) + "\n\n" for part in parts
    )
    body += 'data: {"event":"message_end"}\n\n'
    return DifyClient(httpx.MockTransport(lambda _: httpx.Response(200, text=body)))


@pytest.mark.parametrize(
    "parts, expected",
    [
        (list(" \n<think>内部推理</think>\n正文"), "正文"),
        (["<think>内部推理</think>\n正文", "后半段"], "正文后半段"),
        (["<thin", "k>", "内部推理</th", "ink>", "<think>再次推理</think>正文"], "正文"),
        (["<", "p>示例 <think>标签</think>"], "<p>示例 <think>标签</think>"),
        (["<think>内部推理</think>\n"], ""),
    ],
)
@pytest.mark.parametrize("branch", [1, 2])
async def test_hide_leading_reasoning_only(parts, expected, branch):
    deltas = [part async for part in stream_client(parts).generate(branch, "测试")]
    assert "".join(deltas) == expected
    assert all("推理" not in delta for delta in deltas)


async def test_unclosed_reasoning_never_yields_partial_content():
    client = stream_client(["<th", "ink>内部推理", "总分100分</thi"])
    with pytest.raises(AppError) as error:
        async for _ in client.generate(2, "测试"):
            pytest.fail("不应传输未闭合标签中的文字")
    assert error.value.code == "GENERATION_FAILED"


async def test_parse_does_not_remove_reasoning_prefix(monkeypatch):
    raw = "<think>说明</think>" + json.dumps(dict.fromkeys(generation.FIELDS, ""))
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"answer": raw}))
    monkeypatch.setattr(generation, "DifyClient", lambda: DifyClient(transport))
    with pytest.raises(AppError) as error:
        await generation.parse_requirements("测试")
    assert error.value.code == "PARSE_INCOMPLETE"


@pytest.mark.parametrize(
    "branch, inputs, body",
    [
        (5, None, '{"question_types":["true_false"],"question_count":1,"total_score":6}'),
        (5, {"fileContent": "合成培训材料"}, "***能否共享密码？|判断||错误|6|不得共享"),
        (6, None, "3.5"),
    ],
)
@pytest.mark.parametrize("stream", [False, True])
async def test_exam_payload_and_visible_answer(branch, inputs, body, stream):
    parts = [" \n<TH", "INK>内部\n推理</thi", "nk>", body[:1], body[1:]]

    def handle(request):
        assert request.method == "POST" and request.url.path == "/v1/chat-messages"
        assert json.loads(request.content) == {
            "inputs": {"type": branch, **(inputs or {})},
            "query": "合成请求",
            "response_mode": "streaming" if stream else "blocking",
            "user": "synthetic-user",
            "conversation_id": "",
        }
        if not stream:
            return httpx.Response(200, json={"data": {"answer": "".join(parts)}})
        events = "".join(
            "data: " + json.dumps({"event": "message", "answer": part}) + "\n\n" for part in parts
        )
        return httpx.Response(200, text=events + 'data: {"event":"message_end"}\n\n')

    client = DifyClient(httpx.MockTransport(handle))
    assert await collect(client.generate(branch, "合成请求", stream=stream, inputs=inputs)) == body


@pytest.mark.parametrize(
    "branch, inputs",
    [
        (5, {"task": "parse_exam_intent"}),
        (5, {"fileContent": "正文", "question_scores": "6"}),
        (5, {"file": "文件"}),
        (5, {"type": 6}),
        (6, {"fileContent": "正文"}),
        (6, {"correctAnswers": "A"}),
        (6, {"type": 5}),
    ],
)
async def test_exam_undeclared_inputs_are_blocked_before_http(branch, inputs):
    client = DifyClient(httpx.MockTransport(lambda _: pytest.fail("非法字段不得发往 Dify")))
    with pytest.raises(AppError) as error:
        await collect(client.generate(branch, "测试", inputs=inputs))
    assert error.value.code == "INPUT_INVALID"


@pytest.mark.parametrize("branch", [1, 2, 5, 6])
async def test_blocking_prefix_cleanup_is_limited_to_exams(branch):
    # 只处理开头独立的思考段。围栏、正文中的标签、分数单位应原样交给业务层校验。
    body = "```json\n6分 <think>示例</think>\n```"
    raw = "<think>内部推理</think>" + body
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"answer": raw}))
    result = await collect(DifyClient(transport).generate(branch, "测试", stream=False))
    assert result == (body if branch in (5, 6) else raw)
