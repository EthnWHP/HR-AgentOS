"""腾讯会议 MCP 接口契约。合成请求只交给 MockTransport。"""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.adapters.tencent_meeting import TencentMeeting
from app.core.errors import AppError

TOKEN = "unit-test-tencent-token"
MID = "1234567890123456789"
START = datetime(2027, 1, 5, 2, tzinfo=UTC)
END = START + timedelta(hours=1)
INFO = {
    "meeting_id": MID,
    "meeting_code": "001234567",
    "subject": "合成面试",
    "join_url": "https://meeting.tencent.com/dm/abc",
    "start_time": "2027-01-05T10:00:00+08:00",
    "end_time": "2027-01-05T11:00:00+08:00",
    "status": "待开始",
    "password": "仅供应商可见",
}


def wrapped(body, status=200):
    # 响应中 result.content[].text 与 data.body 各编码一次。
    data = {"status_code": status, "body": json.dumps(body)}
    return {"content": [{"type": "text", "text": json.dumps({"data": data})}]}


def client(*results):
    calls = []

    def handle(request):
        assert request.method == "POST"
        assert str(request.url) == "https://mcp.meeting.tencent.com/mcp/wemeet-open/v1"
        assert request.headers["x-tencent-meeting-token"] == TOKEN
        assert request.headers["x-skill-version"] == "v1.1.0"
        rpc = json.loads(request.content)
        assert rpc["jsonrpc"] == "2.0" and rpc["method"] == "tools/call"
        assert TOKEN not in request.content.decode()
        params = rpc["params"]
        calls.append((params["name"], params["arguments"]))
        reply = results[len(calls) - 1]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        envelope = {"jsonrpc": "2.0", "id": rpc["id"]}
        if callable(reply):
            return reply(envelope)
        return httpx.Response(200, json={**envelope, "result": reply})

    return TencentMeeting(TOKEN, transport=httpx.MockTransport(handle)), calls


@pytest.mark.parametrize("record", [False, True])
async def test_create_records_only_by_explicit_choice_and_never_invites(record):
    service, calls = client(wrapped({"meeting_info_list": [INFO]}))
    result = await service.create(INFO["subject"], START, END, record)
    [(name, args)] = calls
    assert name == "schedule_meeting"
    assert args["subject"] == INFO["subject"] and args["time_zone"] == "Asia/Shanghai"
    assert args["start_time"] == INFO["start_time"] and args["end_time"] == INFO["end_time"]
    assert args["auto_record_type"] == ("cloud" if record else "none")
    assert args["auto_asr"] is record and args["auto_in_waiting_room"] is True
    assert "invitees" not in args
    assert result == {
        "meeting_id": MID,
        "meeting_code": INFO["meeting_code"],
        "subject": INFO["subject"],
        "join_url": INFO["join_url"],
        "status": "scheduled",
        "start_at": START,
        "end_at": END,
    }


async def test_sse_skips_keepalive_and_reads_matching_result():
    def reply(envelope):
        result = {"structuredContent": {"meeting_info_list": [{**INFO, "status": "进行中"}]}}
        data = json.dumps({**envelope, "result": result})
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text=f": ping\r\n\r\ndata: ping\n\ndata: {{}}\n\nevent: message\r\ndata: {data}\r\n\r\n",
        )

    service, calls = client(reply)
    assert (await service.get(MID))["status"] == "ongoing"
    [(name, args)] = calls
    assert name == "get_meeting" and args["meeting_id"] == MID


@pytest.mark.parametrize(
    "raw,expected,url",
    [
        ("MEETING_STATE_END", "completed", "http://meeting.tencent.com/demo"),
        ("已取消", "cancelled", "https://meeting.tencent.com.example.org/demo"),
        ("MEETING_STATE_INIT", "scheduled", "https://meeting.tencent.com@other.invalid/demo"),
        ("状态未知", "unknown", "javascript:alert(1)"),
        ("已结束", "completed", "https://[bad"),
    ],
)
async def test_status_mapping_and_unsafe_join_links(raw, expected, url):
    info = {**INFO, "status": raw, "join_url": url}
    service, _ = client({"structuredContent": {"meeting_info_list": [None, info]}})
    data = await service.get(MID)
    assert data["status"] == expected and data["join_url"] == ""


@pytest.mark.parametrize(
    "active,ended", [(True, False), (False, True), (True, True), (False, False)]
)
async def test_find_by_unique_subject_does_not_expose_other_meetings(active, ended):
    other = {**INFO, "subject": "合成面试-其他", "meeting_id": "999"}
    previous = {**INFO, "meeting_id": "888", "status": "已结束"}
    service, calls = client(
        wrapped({"meeting_info_list": [other, INFO] if active else [other]}),
        wrapped({"meeting_info_list": [previous] if ended else []}),
    )
    result = await service.find(INFO["subject"])
    assert [name for name, _ in calls] == ["get_user_meetings", "get_user_ended_meetings"]
    if active == ended:
        assert result is None
    else:
        assert result["meeting_id"] == (MID if active else previous["meeting_id"])
        assert "password" not in result and other["subject"] not in str(result)


async def test_find_rejects_blank_subject_and_malformed_list():
    service, calls = client(wrapped({"meeting_info_list": "invalid"}))
    assert await service.find(" ") is None and not calls
    with pytest.raises(AppError) as exc:
        await service.find(INFO["subject"])
    assert exc.value.code == "MEETING_UNKNOWN"


async def test_find_cannot_confirm_unique_subject_on_a_truncated_page():
    service, _ = client(
        wrapped({"meeting_info_list": [INFO], "more": True}),
        wrapped({"meeting_info_list": []}),
    )
    assert await service.find(INFO["subject"]) is None


async def test_partial_compact_response_accepts_epoch_and_naive_shanghai_time():
    body = {
        "meeting_id": int(MID),
        "start_time": int(START.timestamp()) * 1000,
        "end_time": "2027-01-05 11:00:00",
    }
    service, _ = client({"structuredContent": {"status_code": "200", "body": body}})
    result = await service.get(MID)
    assert (result["start_at"], result["end_at"]) == (START, END)
    assert result["meeting_id"] == MID and result["status"] == "unknown"


async def test_missing_start_or_bad_time_remains_unknown():
    service, _ = client(wrapped({"meeting_id": MID, "end_time": "bad"}))
    data = await service.get(MID)
    assert data["start_at"] is None and data["end_at"] is None


@pytest.mark.parametrize("token", [" ", "invalid\nheader", "无效凭据"])
async def test_invalid_token_never_sent(token):
    service = TencentMeeting(
        token, transport=httpx.MockTransport(lambda _: pytest.fail("不应调用"))
    )
    with pytest.raises(AppError) as exc:
        await service.get(MID)
    assert exc.value.code == "MEETING_AUTH"


async def test_invalid_slot_never_sent():
    service, calls = client()
    for start in (END, START.replace(tzinfo=None)):
        with pytest.raises(AppError) as exc:
            await service.create(INFO["subject"], start, END, False)
        assert exc.value.status == 422
    assert not calls


@pytest.mark.parametrize("operation", ["get", "cancel", "update", "transcript"])
async def test_blank_meeting_id_never_sent(operation):
    service, calls = client()
    args = (START, END) if operation == "update" else ()
    with pytest.raises(AppError) as exc:
        await getattr(service, operation)(" ", *args)
    assert (exc.value.status, exc.value.code) == (422, "INVALID_INPUT")
    assert not calls


async def test_reschedule_and_cancel_only_the_bound_meeting():
    service, calls = client(wrapped({"meeting_info_list": [INFO]}), wrapped({}))
    assert await service.update(MID, START, END) is None
    assert await service.cancel(MID) is None
    [(update, changed), (cancel, cancelled)] = calls
    assert (update, cancel) == ("update_meeting", "cancel_meeting")
    assert changed["meeting_id"] == cancelled["meeting_id"] == MID
    assert (changed["start_time"], changed["end_time"]) == (INFO["start_time"], INFO["end_time"])
    assert "auto_record_type" not in changed and "auto_asr" not in changed


@pytest.mark.parametrize(
    "reply,code",
    [
        (httpx.ReadTimeout("上游原文"), "MEETING_UNKNOWN"),
        (httpx.ConnectError("上游原文"), "MEETING_UNKNOWN"),
        (httpx.Response(503, text="上游原文"), "MEETING_UNKNOWN"),
        (httpx.Response(200, text="上游原文"), "MEETING_UNKNOWN"),
        (
            httpx.Response(
                200, headers={"content-type": "text/event-stream"}, text="data: ping\n\n"
            ),
            "MEETING_UNKNOWN",
        ),
        (httpx.Response(429), "MEETING_LIMIT"),
        (None, "MEETING_UNKNOWN"),
        ({"content": [{"type": "text", "text": "[]"}]}, "MEETING_UNKNOWN"),
        ({"structuredContent": {}}, "MEETING_UNKNOWN"),
        ({"structuredContent": {"message": "上游原文"}}, "MEETING_UNKNOWN"),
        (wrapped([]), "MEETING_UNKNOWN"),
        (wrapped({}, 408), "MEETING_UNKNOWN"),
        (wrapped({"meeting_id": "bad\0id"}), "MEETING_UNKNOWN"),
        (
            {"structuredContent": {"data": {"status_code": 504, "body": "上游原文"}}},
            "MEETING_UNKNOWN",
        ),
        ({"isError": True, "content": [{"type": "text", "text": "上游原文"}]}, "MEETING_REJECTED"),
        ({"structuredContent": {"success": False, "message": "上游原文"}}, "MEETING_REJECTED"),
        (wrapped({"meeting_id": "999"}), "MEETING_UNKNOWN"),
        (wrapped({"meeting_info_list": [INFO]}), "MEETING_UNKNOWN"),
        (
            lambda e: httpx.Response(
                200, json={**e, "error": {"code": -32603, "message": "上游原文"}}
            ),
            "MEETING_UNKNOWN",
        ),
        (
            httpx.Response(200, json={"jsonrpc": "2.0", "id": "wrong", "result": wrapped({})}),
            "MEETING_UNKNOWN",
        ),
        (
            wrapped({"error_info": {"error_code": 190200, "message": "上游原文"}}, 403),
            "MEETING_AUTH",
        ),
        (
            wrapped({"error_info": {"new_error_code": 500246, "message": "上游原文"}}, 400),
            "MEETING_QUOTA_EXHAUSTED",
        ),
    ],
)
async def test_failed_or_unknown_write_never_retried_or_leaked(reply, code, caplog):
    service, calls = client(reply)
    with pytest.raises(AppError) as exc:
        await service.cancel(MID)
    assert exc.value.code == code and len(calls) == 1
    if code == "MEETING_UNKNOWN":
        assert exc.value.status == 502
    public = str(exc.value) + str(exc.value.details) + caplog.text
    assert all(value not in public for value in (TOKEN, MID, "上游原文"))


@pytest.mark.parametrize(
    "code,expected,hint",
    [
        (500245, "MEETING_LIMIT", "稍后重试"),
        (500246, "MEETING_QUOTA_EXHAUSTED", "每日 0 点重置"),
    ],
)
async def test_sync_reports_quota_and_rate_limit_separately(code, expected, hint):
    service, calls = client(wrapped({"error_info": {"error_code": str(code)}}, 400))
    with pytest.raises(AppError) as exc:
        await service.get(MID)
    assert exc.value.status == 429 and exc.value.code == expected
    assert hint in exc.value.message and str(code) in exc.value.message
    assert len(calls) == 1


@pytest.mark.parametrize("items", [[{**INFO, "meeting_id": "999"}], None, 42])
async def test_bad_meeting_list_or_wrong_id_cannot_be_used(items):
    service, _ = client(wrapped({"meeting_info_list": items}))
    with pytest.raises(AppError) as exc:
        await service.get(MID)
    assert exc.value.code == "MEETING_UNKNOWN"


async def test_unknown_create_never_tries_to_duplicate_meeting():
    service, calls = client(wrapped({"meeting_info_list": []}))
    with pytest.raises(AppError) as exc:
        await service.create(INFO["subject"], START, END, False)
    assert exc.value.code == "MEETING_UNKNOWN" and len(calls) == 1


async def test_transcript_filters_record_ownership_and_joins_speakers_across_files():
    records = [
        {"meeting_id": "999", "record_file_id": "100"},
        {"meeting_id": MID, "record_file_id": "101"},
        {"meeting_id": MID, "record_file_id": "101"},
        {"meeting_id": MID, "record_file": {"meeting_id": "999", "record_file_id": "100"}},
        {"meeting_id": MID, "record_file": {"record_file_id": "102"}},
    ]
    paragraph = {
        "speaker": {"user_name": "张三"},
        "sentences": [{}, {"words": [{"text": word} for word in ["你", "好", "", "HR", "Agent"]]}],
    }
    service, calls = client(
        wrapped({"records": records}),
        wrapped({"minutes": {"paragraphs": [paragraph]}}),
        wrapped({"sentences": [{"speaker_name": "李四", "text": "你好。"}]}),
    )
    text = await service.transcript(MID)
    assert text.splitlines() == ["[张三] 你好HR Agent", "[李四] 你好。"]
    assert [name for name, _ in calls] == ["search_records", "record_content", "record_content"]
    assert calls[0][1]["meeting_id"] == MID
    assert [args["record_file_id"] for _, args in calls[1:]] == ["101", "102"]
    assert all(args["action"] == "transcript" for _, args in calls[1:])


async def test_no_real_speaker_ids_in_text_and_same_alias_across_recording_files():
    records = [{"meeting_id": MID, "record_file_id": key} for key in ("101", "102")]
    first = [
        {"speaker_id": 3517, "text": "请介绍项目。"},
        {"speaker": {"user_id": "8361"}, "text": "负责数据分析。"},
    ]
    second = [{"speaker_id": "3517", "text": "继续。"}]
    service, _ = client(
        wrapped({"records": records}),
        wrapped({"sentences": first}),
        wrapped({"sentences": second}),
    )
    assert (await service.transcript(MID)).splitlines() == [
        "[说话人1] 请介绍项目。",
        "[说话人2] 负责数据分析。",
        "[说话人1] 继续。",
    ]


@pytest.mark.parametrize(
    "records",
    [
        [],
        [{"meeting_id": "999", "record_file_id": "100"}],
        [{"meeting_id": MID, "record_file_id": "0"}],
        [{"meeting_id": MID, "record_file_id": key} for key in ("101", "0")],
        [{"meeting_id": MID, "record_file_id": key} for key in ("101", "")],
    ],
)
async def test_no_owned_record_does_not_fetch_any_file(records):
    service, calls = client(wrapped({"record_list": records}))
    with pytest.raises(AppError) as exc:
        await service.transcript(MID)
    assert exc.value.code == "TRANSCRIPT_NOT_READY" and len(calls) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"minutes": {"paragraphs": []}},
        {"data": {"record": {"result": {"body": {"minutes": {"text": "嵌套过深"}}}}}},
    ],
)
async def test_empty_or_unreadable_transcript_is_not_a_success(payload):
    service, _ = client(
        wrapped({"records": [{"meeting_id": MID, "record_file_id": "101"}]}),
        wrapped(payload),
    )
    with pytest.raises(AppError) as exc:
        await service.transcript(MID)
    assert exc.value.code == "TRANSCRIPT_NOT_READY"


@pytest.mark.parametrize(
    "search,content,code",
    [
        ({"meeting_id": "999"}, {}, "MEETING_UNKNOWN"),
        ({"more": True}, {}, "TRANSCRIPT_INCOMPLETE"),
        ({}, {"minutes": {"meeting_id": "999"}}, "MEETING_UNKNOWN"),
        ({}, {"minutes": {"more": True}}, "TRANSCRIPT_INCOMPLETE"),
    ],
)
async def test_conflicting_or_incomplete_recording_never_becomes_text(search, content, code):
    records = {"records": [{"meeting_id": MID, "record_file_id": "101"}], **search}
    service, _ = client(wrapped(records), wrapped(content))
    with pytest.raises(AppError) as exc:
        await service.transcript(MID)
    assert exc.value.code == code


async def test_plain_transcript_and_file_id_check():
    found = wrapped({"records": [{"meeting_id": MID, "record_file_id": "101"}]})
    content = {"transcript": "面试官：你好\n候选人：你好"}
    service, _ = client(
        found, wrapped(content), found, wrapped({**content, "record_file_id": "999"})
    )
    assert await service.transcript(MID) == content["transcript"]
    with pytest.raises(AppError) as exc:
        await service.transcript(MID)
    assert exc.value.code == "MEETING_UNKNOWN" and content["transcript"] not in str(exc.value)
