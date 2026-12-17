"""显式联调定时收件、模型评分、邮件草稿和拒收后的二次确认。所有投递仅至回环夹具。"""

import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from uuid import UUID

from browser_mail import application
from mailbox_fixture import Mailbox
from sqlalchemy import select

from app.api.v1.endpoints.auth import Registration
from app.core.config import settings
from app.init_admin import initialize
from app.models.mail import Mailbox as Account
from app.models.mail import MailSubmission
from app.services.mail_poll import poll_once

BASE = "/api/v1/email-configs"
CHAT = "/api/v1/agent/chat"
SEND = "/api/v1/agent/send-email"


def events(response):
    assert response.status_code == 200, response.status_code
    output = {}
    for frame in response.text.strip().split("\n\n"):
        if frame.startswith("event: "):
            event, data = frame.splitlines()
            output[event[7:]] = json.loads(data[6:])
    assert list(output)[-1] == "done"
    return output


async def test_poll_and_rejection(anonymous, other_client, db, monkeypatch, tmp_path):
    mode = "live" if os.getenv("LIVE_MAIL") == "1" else "demo"
    for name in ("dify_mode", "knowledge_mode"):
        monkeypatch.setattr(settings, name, mode)
    if mode == "live":
        assert settings.dify_api_key and settings.llm_api_key
    user = (await other_client.get("/api/v1/auth/me")).json()["id"]
    auth = Registration(
        username="mail_test_admin", email="admin@example.com", password=secrets.token_urlsafe(24)
    )
    assert await initialize(db, auth)
    assert not await initialize(db, auth)
    await db.rollback()
    login = await anonymous.post(
        "/api/v1/auth/login", data=auth.model_dump(include={"username", "password"})
    )
    assert login.status_code == 200
    anonymous.headers["Authorization"] = "Bearer " + login.json()["access_token"]
    with Mailbox(tmp_path) as box:
        assert box.host == "127.0.0.1"
        monkeypatch.setenv("SSL_CERT_FILE", box.ca_file)
        for name, value in {
            "mail_dir": tmp_path / "inbox",
            "mail_sender": box.username,
            "mail_sender_password": box.password,
            "mail_sender_users": user,
            "mail_smtp_host": box.host,
            "mail_smtp_port": box.smtp_port,
            "mail_smtp_security": "ssl",
        }.items():
            monkeypatch.setattr(settings, name, value)
        created = await anonymous.post(
            BASE,
            json={
                "email": box.username,
                "password": box.password,
                "imap_host": box.host,
                "imap_port": box.imap_port,
                "job_titles": ["产品经理", "数据分析师"],
                "auto_fetch": True,
                "interval_minutes": 5,
                "use_default": True,
            },
        )
        assert created.status_code == 201, created.status_code
        config = created.json()["id"]
        row = await db.get(Account, UUID(config))
        now = datetime.now(UTC)
        row.last_poll_at = now - timedelta(hours=2)
        await db.commit()
        for minute in (90, 20, 1):
            box.add(application(box.username), now - timedelta(minutes=minute))
        await poll_once(db.bind, now)
        logs = (await anonymous.get(f"{BASE}/{config}/logs")).json()
        assert len(logs) == 1 and logs[0]["trigger"] == "scheduled"
        assert logs[0]["skipped"] == 2 and logs[0]["evaluated"] == 1, logs[0]["status"]
        assert box.downloaded == [3]
        attachment = (await anonymous.get(BASE + "/attachments")).json()["items"][0]
        url = BASE + "/evaluations/" + attachment["evaluation_id"]
        data = (await anonymous.get(url)).json()
        assert (
            data["mode"] == mode
            and data["status"] == "pending"
            and data["job_title"] == "数据分析师"
        )
        denied = await other_client.get(url)
        assert denied.status_code == 404 and denied.json()["code"] == "NOT_FOUND"
        print(
            "scheduled",
            mode,
            "only UID 3 downloaded, skipped 2, score",
            data["total_score"],
            "metrics",
            len(data["metrics"]),
            flush=True,
        )
        prompt = "请给 candidate@example.com 起草一封数据分析师岗位的应聘感谢邮件，已收到简历，下一步请等待招聘组通知。"
        draft = events(await other_client.post(CHAT, json={"message": prompt}))
        card = draft["interrupt"]["payload"]["card"]
        assert (
            card["type"] == "email" and card["values"]["recipient_email"] == "candidate@example.com"
        )
        assert not box.sent
        print(
            "draft",
            settings.llm_model if mode == "live" else mode,
            "characters",
            len(card["values"]["body"]),
            "sent",
            len(box.sent),
            flush=True,
        )
        payload = {
            "thread_id": draft["meta"]["thread_id"],
            "digest": card["digest"],
            **card["values"],
            "body": "您好，已收到您的简历，感谢关注数据分析师岗位，请等待招聘组通知。",
            "subject": "数据分析师应聘反馈",
        }
        box.reject = True
        refused = events(await other_client.post(SEND, json=payload))
        retry = refused["interrupt"]["payload"]["card"]
        assert retry["digest"] != card["digest"] and retry["values"]["body"] == payload["body"]
        assert not box.sent
        assert (await other_client.post(SEND, json=payload)).status_code == 409
        box.reject = False
        payload["digest"] = retry["digest"]
        saved = events(await other_client.post(SEND, json=payload))
        assert saved["final"]["artifacts"][0]["stats"]["status"] == "submitted"
        assert (await other_client.post(SEND, json=payload)).status_code == 409
        assert len(box.sent) == 1
        letter = BytesParser(policy=policy.default).parsebytes(box.sent[0])
        assert letter.get_content().strip() == payload["body"]
        statuses = (
            await db.scalars(
                select(MailSubmission.status)
                .where(MailSubmission.owner_id == UUID(user))
                .order_by(MailSubmission.created_at)
            )
        ).all()
        assert statuses == ["failed", "submitted"]
        print("SMTP 550, reconfirm, submitted 1, duplicate 409, records", statuses, flush=True)
