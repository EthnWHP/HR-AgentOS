"""M10 第二阶段。请求通过真实 FastAPI 和临时库，仅替换腾讯会议、语音及模型调用。"""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import test_interviews as phase1

from app.adapters.tencent_meeting import TencentMeeting
from app.core.config import settings
from app.core.errors import AppError
from app.services import speech

# 复用第一阶段从注册、建岗到人工选择面试的完整准备过程。
candidate = phase1.candidate
path = phase1.path
detail = phase1.detail
CAPABILITIES = phase1.INTERVIEWS + "/capabilities"
MEETING = "1234567890123456789"
LINK = "https://meeting.tencent.com/dm/synthetic"
RECORD = {"record": True, "consent": True}
NO_RECORD = {"record": False, "consent": False}
CANCEL = {"schedule_status": "cancelled"}
FILE = {"file": ("合成.webm", b"synthetic-audio", "audio/webm")}


@pytest.fixture(autouse=True)
async def providers(client, monkeypatch):
    async def forbid_http(*args, **kwargs):
        pytest.fail("集成测试禁止访问真实云端")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_http)
    owner = await detail(client, "/api/v1/auth/me")
    monkeypatch.setattr(settings, "tencent_meeting_token", "fake-meeting-token")
    monkeypatch.setattr(settings, "tencent_meeting_owner_id", owner["id"])
    monkeypatch.setattr(settings, "dashscope_asr_api_key", "fake-asr-key")
    monkeypatch.setattr(settings, "dashscope_asr_owner_id", owner["id"])
    meeting = {
        "meeting_id": MEETING,
        "meeting_code": "123456789",
        "join_url": LINK,
        "status": "scheduled",
    }

    async def create(subject, start, end, record):
        meeting.update(subject=subject, start_at=start, end_at=end)
        return meeting.copy()

    async def update(meeting_id, start, end):
        assert meeting_id == MEETING
        meeting.update(start_at=start, end_at=end)

    async def cancel(meeting_id):
        assert meeting_id == MEETING
        meeting["status"] = "cancelled"

    mock = SimpleNamespace(
        meeting=meeting,
        create=AsyncMock(side_effect=create),
        update=AsyncMock(side_effect=update),
        cancel=AsyncMock(side_effect=cancel),
        get=AsyncMock(return_value=meeting),
        find=AsyncMock(return_value=None),
        transcript=AsyncMock(return_value=phase1.TRANSCRIPT),
        transcribe=AsyncMock(return_value=("合成.webm", "带有识别错误的转写草稿")),
    )
    for method in ("create", "update", "cancel", "get", "find", "transcript"):
        monkeypatch.setattr(TencentMeeting, method, getattr(mock, method))
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "transcribe", mock.transcribe)
    return mock


async def reserve(client, path, options=NO_RECORD):
    response = await client.post(path + "/meeting", json=options)
    assert response.status_code == 200, response.text
    return response.json()


def moved(row, minutes=120):
    delta = timedelta(minutes=minutes)
    return {
        key: (datetime.fromisoformat(row[key]) + delta).isoformat()
        for key in ("start_at", "end_at")
    }


async def test_capabilities_bound_to_authorized_account(
    client, path, providers, other_client, monkeypatch
):
    enabled = await detail(client, CAPABILITIES)
    assert enabled["meeting_enabled"] and enabled["asr_enabled"]
    assert "fake-meeting-token" not in str(enabled)
    assert "fake-asr-key" not in str(enabled)
    assert await detail(other_client, CAPABILITIES) == {
        "meeting_enabled": False,
        "asr_enabled": False,
    }
    monkeypatch.setattr(settings, "dashscope_asr_owner_id", str(uuid4()))
    denied = await client.post(path + "/media", files=FILE)
    assert denied.status_code == 403 and denied.json()["code"] == "ASR_FORBIDDEN"
    providers.transcribe.assert_not_awaited()
    monkeypatch.setattr(settings, "dashscope_asr_owner_id", "")
    assert (await detail(client, CAPABILITIES))["asr_enabled"]
    monkeypatch.setattr(settings, "tencent_meeting_owner_id", str(uuid4()))
    assert (await client.post(path + "/meeting", json=NO_RECORD)).status_code == 503
    owner = await detail(client, "/api/v1/auth/me")
    monkeypatch.setattr(settings, "tencent_meeting_owner_id", owner["id"])
    monkeypatch.setattr(settings, "tencent_meeting_token", "")
    monkeypatch.setattr(speech, "available", lambda: False)
    disabled = await detail(client, CAPABILITIES)
    assert not disabled["meeting_enabled"] and not disabled["asr_enabled"]
    assert (await client.post(path + "/meeting", json=NO_RECORD)).status_code == 503
    providers.create.assert_not_awaited()
    # 未配置云端时，仍能独立管理本地时段。
    times = moved(await detail(client, path))
    assert (await client.patch(path, json=times)).status_code == 200
    providers.update.assert_not_awaited()


async def test_create_sync_reschedule_and_cancel_preserve_analysis(client, path, providers):
    assert (await phase1.upload(client, path)).status_code == 202
    before = await detail(client, path)
    assert (await client.post(path + "/meeting/sync")).status_code == 409
    for invalid in (
        {"record": True, "consent": False},
        {"record": True, "consent": "yes"},
        {"record": True},
        {**NO_RECORD, "meeting_id": "999"},
        {**NO_RECORD, "invitees": ["other"]},
    ):
        assert (await client.post(path + "/meeting", json=invalid)).status_code == 422
    providers.create.assert_not_awaited()
    initial = await reserve(client, path, RECORD)
    meeting = initial["meeting"]
    assert meeting["meeting_id"] == MEETING and meeting["join_url"] == LINK
    assert meeting["state"] == "succeeded" and meeting["record"] is True
    assert "fake-meeting-token" not in str(meeting)
    assert (await client.post(path + "/meeting", json=RECORD)).status_code == 409
    assert (await client.delete(path)).status_code == 409
    providers.create.assert_awaited_once()
    assert (await client.post(path + "/meeting/sync")).status_code == 200
    providers.get.assert_awaited_with(MEETING)

    times = moved(before)
    combined = {**times, "candidate_name": "李青"}
    assert (await client.patch(path, json=combined)).status_code == 422
    assert (await client.patch(path, json=moved(before, -2880))).status_code == 422
    providers.update.assert_not_awaited()
    later = await client.patch(path, json=times)
    assert later.status_code == 200
    assert datetime.fromisoformat(later.json()["start_at"]) == providers.meeting["start_at"]
    providers.update.assert_awaited_once()
    cancelled = await client.patch(path, json=CANCEL)
    assert cancelled.status_code == 200
    providers.cancel.assert_awaited_once_with(MEETING)
    after = await detail(client, path)
    assert after["schedule_status"] == "cancelled"
    assert after["meeting"]["status"] == "cancelled"
    assert not after["meeting"]["join_url"]
    assert (await client.patch(path, json=times)).status_code == 409
    assert (await client.post(path + "/meeting", json=NO_RECORD)).status_code == 409
    assert after["evaluation"] == before["evaluation"]
    assert after["analysis_status"] == "completed"
    assert (await client.delete(path)).status_code == 204


async def test_local_cancel_does_not_hide_active_meeting(client, path, providers):
    await reserve(client, path)
    assert (await client.patch(path, json=CANCEL)).status_code == 200
    providers.meeting["status"] = "ongoing"
    synced = (await client.post(path + "/meeting/sync")).json()
    assert synced["schedule_status"] == "cancelled"
    assert synced["meeting"]["status"] == "ongoing"
    assert synced["meeting"]["state"] == "unknown"
    assert not synced["meeting"]["join_url"]
    assert (await client.delete(path)).status_code == 409
    providers.meeting["status"] = "cancelled"
    assert (await client.post(path + "/meeting/sync")).json()["meeting"]["state"] == "succeeded"
    assert (await client.delete(path)).status_code == 204


async def test_overlap_rejected_before_external_update(client, candidate, path, providers):
    first = await reserve(client, path)
    assert not first["meeting"]["record"]
    times = moved(first)
    other = await client.post(phase1.INTERVIEWS, json={"resume_evaluation_id": candidate, **times})
    assert other.status_code == 201
    conflict = await client.patch(path, json=times)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "INTERVIEW_TIME_CONFLICT"
    providers.update.assert_not_awaited()
    assert (await detail(client, path))["start_at"] == first["start_at"]


async def test_rejected_create_can_retry_but_unknown_create_cannot(client, path, providers):
    providers.create.side_effect = AppError(502, "MEETING_REJECTED", "腾讯会议拒绝了操作")
    assert (await client.post(path + "/meeting", json=NO_RECORD)).status_code == 502
    failed = await detail(client, path)
    assert failed["meeting"]["state"] == "failed" and failed["meeting"]["error"]
    providers.create.side_effect = AppError(502, "MEETING_UNKNOWN", "暂未确认")
    assert (await client.post(path + "/meeting", json=NO_RECORD)).status_code == 502
    unknown = await detail(client, path)
    assert unknown["meeting"]["state"] == "unknown" and not unknown["meeting"]["meeting_id"]
    assert (await client.post(path + "/meeting", json=NO_RECORD)).status_code == 409
    assert (await client.patch(path, json=CANCEL)).status_code == 409
    assert (await client.delete(path)).status_code == 409
    assert providers.create.await_count == 2
    providers.cancel.assert_not_awaited()
    assert (await client.post(path + "/meeting/sync")).status_code == 409
    assert (await detail(client, path))["meeting"] == unknown["meeting"]
    # 创建丢失响应时，按原来提交的唯一主题恢复绑定，不再次创建。
    subject = unknown["meeting"]["subject"]
    providers.find.reset_mock()
    providers.find.return_value = {
        **providers.meeting,
        "subject": subject,
        "start_at": datetime.fromisoformat(unknown["start_at"]),
        "end_at": datetime.fromisoformat(unknown["end_at"]),
    }
    resolved = await client.post(path + "/meeting/sync")
    assert resolved.status_code == 200
    providers.find.assert_awaited_once_with(subject)
    assert resolved.json()["meeting"]["meeting_id"] == MEETING
    assert providers.create.await_count == 2


async def test_rejected_reschedule_releases_reservation_and_keeps_origin(
    client, candidate, path, providers
):
    before = await reserve(client, path)
    times = moved(before)
    providers.update.side_effect = AppError(502, "MEETING_REJECTED", "该时段不可用")
    assert (await client.patch(path, json=times)).status_code == 502
    current = await detail(client, path)
    assert current["start_at"] == before["start_at"]
    assert current["meeting"]["state"] == "failed"
    another = await client.post(
        phase1.INTERVIEWS, json={"resume_evaluation_id": candidate, **times}
    )
    assert another.status_code == 201
    providers.update.assert_awaited_once()


async def test_sync_refuses_unrelated_external_meeting(client, path, providers):
    before = await reserve(client, path)
    providers.get.return_value = {**providers.meeting, "meeting_id": "888", "status": "cancelled"}
    mismatch = await client.post(path + "/meeting/sync")
    assert mismatch.status_code == 502 and mismatch.json()["code"] == "MEETING_UNKNOWN"
    assert await detail(client, path) == before


async def test_local_end_time_does_not_prove_the_meeting_ended(client, path, providers):
    original = await reserve(client, path)
    past = moved(original, -2880)
    providers.meeting.update(
        start_at=datetime.fromisoformat(past["start_at"]),
        end_at=datetime.fromisoformat(past["end_at"]),
        status="ongoing",
    )
    synced = await client.post(path + "/meeting/sync")
    assert synced.status_code == 200
    assert synced.json()["schedule_status"] == "completed"
    assert synced.json()["meeting"]["status"] == "ongoing"
    assert (await client.delete(path)).status_code == 409
    providers.meeting["status"] = "completed"
    assert (await client.post(path + "/meeting/sync")).status_code == 200
    assert (await client.delete(path)).status_code == 204


async def test_unknown_reschedule_reserves_both_slots_until_sync(
    client, candidate, path, providers
):
    original = await reserve(client, path)
    proposed = moved(original)
    providers.update.side_effect = AppError(502, "MEETING_UNKNOWN", "等待核对")
    assert (await client.patch(path, json=proposed)).status_code == 502
    assert (await detail(client, path))["start_at"] == original["start_at"]

    async def add_interview(times):
        body = {"resume_evaluation_id": candidate, **times}
        return await client.post(phase1.INTERVIEWS, json=body)

    assert (await add_interview(moved(original, 0))).status_code == 409
    assert (await add_interview(proposed)).status_code == 409
    providers.get.return_value = {**providers.meeting, "start_at": None, "end_at": None}
    assert (await client.post(path + "/meeting/sync")).status_code == 409
    assert (await add_interview(proposed)).status_code == 409
    # 腾讯仍持有原时段，核对后仅释放新时段，原时段仍被占用。
    providers.get.return_value = providers.meeting
    assert (await client.post(path + "/meeting/sync")).status_code == 200
    assert (await add_interview(proposed)).status_code == 201
    assert (await add_interview(moved(original, 0))).status_code == 409
    providers.update.assert_awaited_once()


async def test_unknown_cancel_requires_sync_and_never_replays(client, path, providers):
    await reserve(client, path)
    providers.cancel.side_effect = AppError(502, "MEETING_UNKNOWN", "等待核对")
    assert (await client.patch(path, json=CANCEL)).status_code == 502
    uncertain = await detail(client, path)
    assert uncertain["schedule_status"] == "scheduled"
    assert uncertain["meeting"]["state"] == "unknown"
    assert (await client.patch(path, json=CANCEL)).status_code == 409
    assert (await client.patch(path, json=moved(uncertain))).status_code == 409
    providers.meeting["status"] = "unknown"
    assert (await client.post(path + "/meeting/sync")).status_code == 409
    # 模拟云端已取消，只有响应丢失。核对结果不可触发第二次取消请求。
    providers.meeting["status"] = "cancelled"
    synced = await client.post(path + "/meeting/sync")
    assert synced.status_code == 200
    assert synced.json()["schedule_status"] == "cancelled"
    assert synced.json()["meeting"]["state"] == "succeeded"
    providers.cancel.assert_awaited_once()
    providers.update.assert_not_awaited()


async def test_concurrent_create_submits_once(client, path, providers):
    entered, release = asyncio.Event(), asyncio.Event()
    create = providers.create.side_effect

    async def paused(*args, **kwargs):
        entered.set()
        await release.wait()
        return await create(*args, **kwargs)

    providers.create.side_effect = paused
    creating = asyncio.create_task(client.post(path + "/meeting", json=NO_RECORD))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        concurrent = await asyncio.wait_for(client.post(path + "/meeting", json=NO_RECORD), 5)
        assert concurrent.status_code == 409
        assert (await detail(client, path))["meeting"]["state"] == "pending"
        assert (await client.post(path + "/meeting/sync")).status_code == 409
    finally:
        release.set()
        success = await creating
    assert success.status_code == 200
    providers.create.assert_awaited_once()


async def test_media_draft_and_confirmation_archive_only_on_approval(client, path, providers):
    assert (await phase1.upload(client, path, phase1.SHORT)).status_code == 202
    prior = await detail(client, path)
    result = await client.post(path + "/media", files=FILE)
    assert result.status_code == 200
    draft = result.json()["draft"]
    assert draft["source"] == "media" and draft["text"] == providers.transcribe.return_value[1]
    assert draft["provider"] == "dashscope"
    review = await detail(client, path)
    assert review["draft"] == draft
    assert review["evaluation"] == prior["evaluation"] and review["transcript"] == phase1.SHORT
    assert (await client.post(path + "/media", files=FILE)).status_code == 409
    assert (await phase1.upload(client, path)).status_code == 409
    providers.transcribe.assert_awaited_once()
    payload = {"draft_id": draft["id"], "text": phase1.TRANSCRIPT}
    confirm = path + "/draft/confirm"
    for invalid in (" ", "x" * 50_001, "x\x00"):
        assert (await client.post(confirm, json={**payload, "text": invalid})).status_code == 422
    stale = {**payload, "draft_id": str(uuid4())}
    assert (await client.post(confirm, json=stale)).status_code == 409
    assert (await detail(client, path))["draft"] == draft
    assert (await client.post(confirm, json=payload)).status_code == 202
    assert (await client.post(confirm, json=payload)).status_code == 409
    row = await detail(client, path)
    assert row["draft"] is None and row["transcript"] == phase1.TRANSCRIPT
    assert row["analysis_status"] == "completed"
    assert len(row["evaluation"]["qa_pairs"]) == 8
    assert len(row["analysis_history"]) == 1
    assert row["analysis_history"][0]["evaluation"] == prior["evaluation"]


async def test_no_cloud_fetch_without_recording_consent(client, path, providers):
    await reserve(client, path)
    response = await client.post(path + "/transcript/tencent")
    assert response.status_code == 409 and response.json()["code"] == "RECORDING_CONSENT_REQUIRED"
    providers.transcript.assert_not_awaited()


async def test_cloud_transcript_bound_to_meeting_and_discard(client, path, providers):
    fetch = path + "/transcript/tencent"
    assert (await client.post(fetch)).status_code == 409
    providers.transcript.assert_not_awaited()
    await reserve(client, path, RECORD)
    providers.transcript.side_effect = AppError(409, "TRANSCRIPT_NOT_READY", "录制还未就绪")
    early = await client.post(fetch)
    assert early.status_code == 409 and early.json()["code"] == "TRANSCRIPT_NOT_READY"
    assert (await detail(client, path))["draft"] is None
    providers.transcript.side_effect = None
    result = await client.post(fetch)
    assert result.status_code == 200
    draft = result.json()["draft"]
    assert draft["source"] == "tencent" and draft["text"] == phase1.TRANSCRIPT
    assert draft["provider"] is None
    providers.transcript.assert_awaited_with(MEETING)
    assert (await client.post(fetch)).status_code == 409
    assert providers.transcript.await_count == 2
    assert (await client.post(path + "/media", files=FILE)).status_code == 409
    providers.transcribe.assert_not_awaited()
    assert (await client.delete(path + "/draft/" + str(uuid4()))).status_code == 409
    discarded = await client.delete(path + "/draft/" + draft["id"])
    assert discarded.status_code == 200 and discarded.json()["draft"] is None
    assert discarded.json()["analysis_status"] == "not_started"


async def test_failed_transcription_keeps_existing_report(client, path, providers):
    assert (await phase1.upload(client, path)).status_code == 202
    before = await detail(client, path)
    providers.transcribe.side_effect = AppError(422, "MEDIA_UNREADABLE", "无法识别")
    failed = await client.post(path + "/media", files=FILE)
    assert failed.status_code == 422 and failed.json()["code"] == "MEDIA_UNREADABLE"
    providers.transcribe.side_effect = None
    for invalid in (" ", "\x00", "x" * 50_001):
        providers.transcribe.return_value = ("输入.webm", invalid)
        result = await client.post(path + "/media", files=FILE)
        assert result.status_code == 422 and result.json()["code"] == "INVALID_TRANSCRIPT"
    assert await detail(client, path) == before


async def test_late_media_never_overwrites_cloud_draft(client, path, providers):
    await reserve(client, path, RECORD)
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_asr(file):
        entered.set()
        await release.wait()
        return file.filename, "延迟返回的识别结果"

    providers.transcribe.side_effect = slow_asr
    media = asyncio.create_task(client.post(path + "/media", files=FILE))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        cloud = await asyncio.wait_for(client.post(path + "/transcript/tencent"), 5)
        assert cloud.status_code == 200
    finally:
        release.set()
        late = await media
    assert late.status_code == 409
    assert (await detail(client, path))["draft"] == cloud.json()["draft"]


async def test_other_users_cannot_use_meeting_or_draft(client, path, other_client, providers):
    await reserve(client, path)
    saved = await client.post(path + "/media", files=FILE)
    draft = saved.json()["draft"]
    summary = (await detail(client, phase1.INTERVIEWS))["items"][0]
    assert "draft" not in summary and LINK not in str(summary)
    assert MEETING not in str(summary) and draft["text"] not in str(summary)
    for result in (
        await other_client.post(path + "/meeting", json=NO_RECORD),
        await other_client.post(path + "/meeting/sync"),
        await other_client.patch(path, json=CANCEL),
        await other_client.post(path + "/transcript/tencent"),
        await other_client.post(path + "/media", files=FILE),
        await other_client.post(
            path + "/draft/confirm", json={"draft_id": draft["id"], "text": phase1.TRANSCRIPT}
        ),
        await other_client.delete(path + "/draft/" + draft["id"]),
    ):
        assert result.status_code == 404, (result.request.url.path, result.status_code)
        assert MEETING not in result.text and draft["text"] not in result.text
    del other_client.headers["Authorization"]
    assert (await other_client.get(CAPABILITIES)).status_code == 401
    assert (await other_client.post(path + "/media", files=FILE)).status_code == 401
    assert (await other_client.post(path + "/meeting", json=RECORD)).status_code == 401
    providers.create.assert_awaited_once()
    providers.transcribe.assert_awaited_once()
    providers.transcript.assert_not_awaited()
    providers.cancel.assert_not_awaited()
    providers.get.assert_not_awaited()
    assert await detail(client, path) == saved.json()


def delete_params(row, mode="local_only"):
    return {"mode": mode, "expected_updated_at": row["updated_at"]}


async def test_manual_cancel_and_quota_exhausted_can_delete_offline(
    client, path, providers, monkeypatch
):
    assert (await phase1.upload(client, path)).status_code == 202
    await reserve(client, path)
    quota = AppError(429, "MEETING_QUOTA_EXHAUSTED", "今日调用额度已用尽")
    providers.cancel.side_effect = quota
    assert (await client.patch(path, json=CANCEL)).status_code == 429
    # 用户改在腾讯客户端取消。本机查询受限，不可自行推断终态。
    providers.meeting["status"] = "cancelled"
    providers.get.side_effect = quota
    sync = await client.post(path + "/meeting/sync")
    assert sync.status_code == 429 and sync.json()["code"] == quota.code
    row = await detail(client, path)
    assert row["meeting"]["state"] == "failed" and row["meeting"]["status"] == "scheduled"
    assert row["evaluation"] and row["transcript"] and not row["draft"]
    assert (await client.delete(path)).status_code == 409
    # 显式仅本地删除不依赖腾讯令牌，不再尝试调用腾讯。
    monkeypatch.setattr(settings, "tencent_meeting_token", "")
    assert (await client.delete(path, params=delete_params(row))).status_code == 204
    assert (await client.get(path)).status_code == 404
    assert (await client.get(f"{phase1.RESUMES}/{row['resume_evaluation_id']}")).status_code == 200
    providers.cancel.assert_awaited_once_with(MEETING)
    providers.get.assert_awaited_once_with(MEETING)
    providers.find.assert_not_awaited()


async def test_local_only_leaves_active_meeting_untouched(client, path, providers):
    row = await reserve(client, path)
    assert (await client.delete(path, params=delete_params(row))).status_code == 204
    providers.cancel.assert_not_awaited()
    providers.get.assert_not_awaited()
    providers.find.assert_not_awaited()
    assert providers.meeting["status"] == "scheduled"


async def test_cancel_and_delete_once(client, path, providers):
    row = await reserve(client, path)
    params = delete_params(row, "cancel_and_delete")
    assert (await client.delete(path, params=params)).status_code == 204
    assert (await client.delete(path, params=params)).status_code == 404
    assert (await client.get(path)).status_code == 404
    providers.cancel.assert_awaited_once_with(MEETING)
    assert providers.meeting["status"] == "cancelled"
    providers.get.assert_not_awaited()


@pytest.mark.parametrize("mode", ["local_only", "cancel_and_delete"])
async def test_explicit_delete_validates_choice_version_and_owner(
    client, other_client, path, providers, mode
):
    row = await reserve(client, path)
    params = delete_params(row, mode)
    for invalid in (
        {"mode": mode},
        {"expected_updated_at": row["updated_at"]},
        {**params, "mode": "force"},
        {**params, "meeting_id": "333"},
        {**params, "expected_updated_at": "2026-12-15T12:00:00"},
    ):
        assert (await client.delete(path, params=invalid)).status_code == 422
    assert (await other_client.delete(path, params=params)).status_code == 404
    assert (await client.post(path + "/media", files=FILE)).status_code == 200
    stale = await client.delete(path, params=params)
    assert stale.status_code == 409 and stale.json()["code"] == "INTERVIEW_CHANGED"
    assert (await detail(client, path))["draft"]
    providers.cancel.assert_not_awaited()


@pytest.mark.parametrize(
    "code,status,state",
    [("MEETING_QUOTA_EXHAUSTED", 429, "failed"), ("MEETING_UNKNOWN", 502, "unknown")],
)
async def test_failed_combined_delete_preserves_data(client, path, providers, code, status, state):
    assert (await phase1.upload(client, path)).status_code == 202
    row = await reserve(client, path)
    providers.cancel.side_effect = AppError(status, code, "模拟取消失败")
    failed = await client.delete(path, params=delete_params(row, "cancel_and_delete"))
    assert failed.status_code == status and failed.json()["code"] == code
    saved = await detail(client, path)
    assert saved["meeting"]["state"] == state
    assert saved["transcript"] == row["transcript"] and saved["evaluation"] == row["evaluation"]
    assert (await client.delete(path)).status_code == 409
    if state == "unknown":
        assert (
            await client.delete(path, params=delete_params(saved, "cancel_and_delete"))
        ).status_code == 409
    assert (await client.delete(path, params=delete_params(saved))).status_code == 204
    providers.cancel.assert_awaited_once_with(MEETING)


async def test_combined_delete_does_not_drop_concurrent_draft(client, path, providers):
    row = await reserve(client, path)
    entered, release = asyncio.Event(), asyncio.Event()
    cancel = providers.cancel.side_effect

    async def wait_for_response(mid):
        entered.set()
        await release.wait()
        await cancel(mid)

    providers.cancel.side_effect = wait_for_response
    removing = asyncio.create_task(
        client.delete(path, params=delete_params(row, "cancel_and_delete"))
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        pending = await detail(client, path)
        assert pending["meeting"]["state"] == "pending"
        for mode in ("local_only", "cancel_and_delete"):
            rejected = await client.delete(path, params=delete_params(pending, mode))
            assert rejected.status_code == 409 and rejected.json()["code"] == "MEETING_PENDING"
        assert (await client.post(path + "/media", files=FILE)).status_code == 200
    finally:
        release.set()
        response = await removing
    assert response.status_code == 409 and response.json()["code"] == "INTERVIEW_CHANGED"
    saved = await detail(client, path)
    assert saved["draft"] and saved["meeting"]["status"] == "cancelled"
    providers.cancel.assert_awaited_once_with(MEETING)
