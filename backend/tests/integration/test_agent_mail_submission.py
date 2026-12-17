"""M11 独立确认接口、图恢复、SMTP 结果和收据。只使用临时库与本进程传输替身。"""

import asyncio
import json
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.adapters import mail
from app.agent import threads
from app.agent.stream import events as agent_events
from app.core.config import settings
from app.models.mail import MailSubmission
from app.services import mail_sender

CHAT = "/api/v1/agent/chat"
RESUME = "/api/v1/agent/resume"
SEND = "/api/v1/agent/send-email"
CONVS = "/api/v1/conversations"
PROMPT = "给 lin@example.com 起草一封面试邀请邮件，线上面试。"
VALUES = {
    "recipient_email": "lin+hr@example.com",
    "subject": "数据分析师面试邀请",
    "body": "您好，\n\n邀请您周五参加线上面试，请回复方便的时间。\n招聘团队",
}


@pytest.fixture
async def smtp(client, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("离线测试不访问外部服务")

    uid = (await client.get("/api/v1/auth/me")).json()["id"]
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(settings, "knowledge_mode", "demo")
    monkeypatch.setattr(settings, "mail_sender", "hr@example.com")
    monkeypatch.setattr(settings, "mail_sender_password", "test-secret")
    monkeypatch.setattr(settings, "mail_sender_users", uid)
    monkeypatch.setattr(settings, "mail_smtp_host", "smtp.example.com")
    submit = AsyncMock()
    monkeypatch.setattr(mail, "send", submit)
    return submit


def stream(response):
    assert response.status_code == 200
    assert "test-secret" not in response.text
    result = {}
    for frame in response.text.rstrip().split("\n\n"):
        if frame.startswith("event: "):
            name, data = frame.splitlines()
            result[name[7:]] = json.loads(data[6:])
    assert list(result)[-1] == "done"
    return result


async def draft(client, prompt=PROMPT):
    events = stream(await client.post(CHAT, json={"message": prompt}))
    assert events["final"]["requires_confirmation"] and not events["final"]["saved"]
    card = events["interrupt"]["payload"]["card"]
    assert card["type"] == "email"
    assert card["values"]["recipient_email"] == "lin@example.com"
    assert "_private" not in card
    return {"thread_id": events["meta"]["thread_id"], "digest": card["digest"], **VALUES}


def pending(payload):
    return f"{CONVS}/{payload['thread_id']}/pending-confirmation"


async def records(db, payload):
    return (
        await db.scalars(
            select(MailSubmission)
            .where(MailSubmission.conversation_id == UUID(payload["thread_id"]))
            .order_by(MailSubmission.created_at)
        )
    ).all()


async def test_only_explicit_confirm_can_submit_once(client, other_client, smtp, db):
    payload = await draft(client)
    thread = payload["thread_id"]
    assert (await other_client.post(SEND, json=payload)).status_code == 404
    generic = {"thread_id": thread, "value": {"digest": payload["digest"], **VALUES}}
    blocked = await client.post(RESUME, json=generic)
    assert blocked.status_code == 422 and blocked.json()["code"] == "WRONG_CONFIRMATION_ACTION"
    assert (
        await client.post(SEND, json={**payload, "sender": "attacker@example.com"})
    ).status_code == 422
    for change in [
        {"body": "时间待补【待补充】"},
        {"recipient_email": "lin@example.com,kai@example.com"},
        {"subject": "邀请\r\nBCC: kai@example.com"},
    ]:
        assert (await client.post(SEND, json={**payload, **change})).status_code == 422
    patch = await client.patch(
        pending(payload), json={"digest": payload["digest"], "values": VALUES}
    )
    assert patch.status_code == 200
    for text in ("发送邮件", "确认", "立即发信"):
        reply = stream(await client.post(CHAT, json={"conversation_id": thread, "message": text}))
        assert reply["final"]["requires_confirmation"]
        assert not reply["final"]["saved"] and "尚未发送" in reply["final"]["response"]
    restored = (await client.get(pending(payload))).json()
    assert restored["values"] == VALUES and restored["card"]["digest"] == payload["digest"]
    assert not await records(db, payload)
    smtp.assert_not_awaited()

    first, second = sorted(
        await asyncio.gather(client.post(SEND, json=payload), client.post(SEND, json=payload)),
        key=lambda r: r.status_code,
    )
    assert second.status_code == 409 and second.json()["code"] == "CONFIRMATION_DUPLICATE"
    events = stream(first)
    artifact = events["final"]["artifacts"][0]
    assert artifact["kind"] == "email_submission"
    assert artifact["stats"] == {
        "status": "submitted",
        "recipient_email": VALUES["recipient_email"],
        "sender": settings.mail_sender,
    }
    assert events["final"]["saved"] and "已提交" in first.text and "已送达" not in first.text
    assert not events["final"]["requires_confirmation"]
    assert (await client.get(pending(payload))).json()["card"] is None
    assert (await client.post(SEND, json=payload)).status_code == 409
    smtp.assert_awaited_once()
    args = smtp.await_args.args
    assert args[1:5] == (settings.mail_sender, *VALUES.values())
    [row] = await records(db, payload)
    assert row.status == "submitted" and str(row.id) == artifact["id"]
    assert str(row.id) in args[-1]
    history = await client.get(f"{CONVS}/{thread}/messages")
    assert history.json()["items"][-1]["context"]["artifacts"] == [artifact]
    assert all(VALUES["body"] not in row["content"] for row in history.json()["items"])


async def test_sender_identity_must_match_the_displayed_draft(client, smtp, monkeypatch, db):
    payload = await draft(client)
    monkeypatch.setattr(settings, "mail_sender", "another@example.com")
    refused = await client.post(SEND, json=payload)
    assert refused.status_code == 409 and refused.json()["code"] == "MAIL_SENDER_CHANGED"
    assert not await records(db, payload)
    smtp.assert_not_awaited()


async def test_denied_preflight_retains_draft(client, smtp, monkeypatch, db):
    uid = settings.mail_sender_users
    monkeypatch.setattr(settings, "mail_sender_users", "")
    payload = await draft(client)
    forbidden = await client.post(SEND, json=payload)
    assert forbidden.status_code == 403 and forbidden.json()["code"] == "MAIL_FORBIDDEN"
    monkeypatch.setattr(settings, "mail_sender_users", uid)
    monkeypatch.setattr(settings, "mail_smtp_host", "")
    missing = await client.post(SEND, json=payload)
    assert missing.status_code == 409 and missing.json()["code"] == "MAIL_NOT_CONFIGURED"
    assert (await client.get(pending(payload))).json()["card"]["digest"] == payload["digest"]
    assert not await records(db, payload)
    smtp.assert_not_awaited()


@pytest.mark.parametrize("failure", ["MAIL_AUTH", "MAIL_REJECTED"])
async def test_explicit_rejection_requires_fresh_confirmation(client, smtp, db, failure):
    payload = await draft(client)
    smtp.side_effect = [mail.MailError(failure, "明确拒绝"), None]
    reply = stream(await client.post(SEND, json=payload))
    assert "明确拒绝" in reply["final"]["response"]
    assert not reply["final"]["saved"] and reply["final"]["requires_confirmation"]
    retry = reply["interrupt"]["payload"]["card"]
    assert retry["digest"] != payload["digest"] and retry["values"] == VALUES
    assert (await client.get(pending(payload))).json()["card"] == retry
    assert (await client.post(SEND, json=payload)).status_code == 409
    smtp.assert_awaited_once()
    revised = {**payload, "digest": retry["digest"], "recipient_email": "li@example.org"}
    sent = stream(await client.post(SEND, json=revised))
    assert sent["final"]["saved"] and not sent["final"]["requires_confirmation"]
    assert smtp.await_count == 2 and smtp.await_args.args[2] == "li@example.org"
    assert [r.status for r in await records(db, payload)] == ["failed", "submitted"]


@pytest.mark.parametrize("broken_storage", [False, True])
async def test_unknown_has_no_retry_and_no_success(client, smtp, db, monkeypatch, broken_storage):
    payload = await draft(client)
    if broken_storage:
        monkeypatch.setattr(
            mail_sender, "submit", AsyncMock(side_effect=RuntimeError("test-secret"))
        )
    else:
        smtp.side_effect = mail.MailError("MAIL_UNCERTAIN", "test-secret", uncertain=True)
    events = stream(await client.post(SEND, json=payload))
    assert events["error"]["code"] == "MAIL_SUBMISSION_UNKNOWN"
    assert not {"final", "artifact", "interrupt"}.intersection(events)
    assert (await client.get(pending(payload))).json()["card"] is None
    assert (await client.post(SEND, json=payload)).status_code == 409
    if broken_storage:
        smtp.assert_not_awaited()
    else:
        smtp.assert_awaited_once()
        [row] = await records(db, payload)
        assert row.status == "unknown"


async def test_jd_card_cannot_invoke_mail_and_new_task_invalidates_email(client, smtp):
    original = await draft(client)
    event = stream(
        await client.post(
            CHAT, json={"conversation_id": original["thread_id"], "message": "招聘数据分析师"}
        )
    )
    card = event["interrupt"]["payload"]["card"]
    assert card["type"] == "jd" and event["final"]["abandoned"]
    assert (await client.post(SEND, json=original)).status_code == 409
    assert (await client.post(SEND, json={**original, "digest": card["digest"]})).status_code == 422
    assert (await client.get(pending(original))).json()["card"]["type"] == "jd"
    smtp.assert_not_awaited()


async def test_close_stream_during_smtp_does_not_reopen_confirmation(client, smtp, db):
    payload = await draft(client)
    started = asyncio.Event()

    async def blocked(*args):
        started.set()
        await asyncio.Event().wait()

    smtp.side_effect = blocked
    thread = UUID(payload["thread_id"])
    owner = UUID(settings.mail_sender_users)
    turn, start = await threads.begin(
        db, owner, thread, "", digest=payload["digest"], changes=VALUES, send_email=True
    )
    events = agent_events(db.bind, turn, start, "disconnect")
    assert "event: meta" in await anext(events)
    assert "event: progress" in await anext(events)
    await asyncio.wait_for(started.wait(), timeout=5)
    await events.aclose()
    history = (await client.get(f"{CONVS}/{thread}/messages")).json()["items"]
    assert history[-1]["context"]["failure_code"] == "MAIL_SUBMISSION_UNKNOWN"
    assert (await client.get(pending(payload))).json()["card"] is None
    assert (await client.post(SEND, json=payload)).status_code == 409
    [row] = await records(db, payload)
    assert row.status == "unknown"
    smtp.assert_awaited_once()
