import asyncio
import json

import pytest

from app.api.v1.endpoints.generation import _events
from app.core.config import settings
from app.core.errors import AppError
from app.services import generation


async def chunks(*values):
    for value in values:
        if isinstance(value, Exception):
            raise value
        yield value


async def read_stream(source, *, criteria=True):
    frames = []
    async for line in _events("req_test", source, branch=2 if criteria else 1):
        event, payload = line.strip().split("\n")
        frames.append((event.removeprefix("event: "), json.loads(payload.removeprefix("data: "))))
    assert [data["seq"] for _, data in frames] == list(range(1, len(frames) + 1))
    assert frames[0][0] == "meta" and frames[-1][0] == "done"
    return frames


async def test_check_structured_fragment_without_rewriting_text():
    raw = '说明\n~~~json\n{"total_score":100,"weights":[40,30,15,15]}\n~~~\n'
    frames = await read_stream(chunks(raw[:12], raw[12:]))
    assert [event for event, _ in frames] == ["meta", "delta", "delta", "artifact", "final", "done"]
    artifact, final = frames[-3][1], frames[-2][1]
    assert artifact["kind"] == "content_check" and "id" not in artifact
    assert final["response"] == raw and final["saved"] is False
    assert (
        artifact["stats"]
        == final["stats"]
        == {
            "detected_total": 100,
            "detected_dimensions": 4,
            "method": "structured",
        }
    )


async def test_detected_counts_and_no_final_on_error():
    frames = await read_stream(chunks("总分 80\n技能 40分\n工作 30分\n项目 10分"))
    assert [event for event, _ in frames] == ["meta", "delta", "error", "done"]
    error = frames[-2][1]
    assert error["code"] == "CONTENT_BELOW_THRESHOLD"
    assert error["details"]["detected_total"] == 80
    assert error["details"]["detected_dimensions"] == 3


@pytest.mark.parametrize(
    "values, expected",
    [
        (["", " "], "EMPTY_CONTENT"),
        (["已产出", AppError(502, "STREAM_INTERRUPTED", "断流")], "STREAM_INTERRUPTED"),
        (["字" * 50_001], "GENERATION_FAILED"),
        ([RuntimeError("不可泄露")], "GENERATION_FAILED"),
    ],
)
async def test_no_false_success(values, expected):
    frames = await read_stream(chunks(*values), criteria=False)
    assert frames[-2][0] == "error"
    assert frames[-2][1]["code"] == expected
    assert "不可泄露" not in str(frames)


async def test_jd_does_not_require_json_or_scores():
    frames = await read_stream(chunks("任何非空正文"), criteria=False)
    assert frames[-2][0] == "final"
    assert frames[-2][1]["response"] == "任何非空正文"


async def test_demo_template_uses_requirements_and_jd(monkeypatch):
    monkeypatch.setattr(settings, "dify_mode", "demo")
    source = generation.generate_criteria("# 工程师\n熟悉 Java，3年，本科", "核实项目职责")
    frames = await read_stream(source)
    final = frames[-2][1]
    assert final["stats"]["detected_dimensions"] == 4
    assert all(
        word in final["response"] for word in ("工程师", "Java", "3年", "本科", "核实项目职责")
    )


async def test_cancel_after_ping_releases_upstream(monkeypatch):
    closed = asyncio.Event()

    async def waiting():
        try:
            await asyncio.Event().wait()
            yield "不会返回"
        finally:
            closed.set()

    wait = asyncio.wait
    monkeypatch.setattr(asyncio, "wait", lambda tasks, timeout: wait(tasks, timeout=0.005))
    stream = _events("req_test", waiting(), branch=1)
    assert (await anext(stream)).startswith("event: meta")
    assert await anext(stream) == ": ping\n\n"
    await stream.aclose()
    assert closed.is_set()
