"""真实 TLS 回环连接。验证停机窗口只读元数据，以及 SMTP 结果边界。"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser

import pytest

from app.adapters import mail
from tests.integration.mailbox_fixture import Mailbox


async def test_imap_uses_verified_tls_and_only_downloads_current_window(tmp_path, monkeypatch):
    with Mailbox(tmp_path) as box:
        server = mail.Server(box.host, box.imap_port, "ssl", box.username, box.password)
        with pytest.raises(mail.MailError) as bad_cert:
            await mail.test_connection(server, "imap")
        assert bad_cert.value.code == "MAIL_TLS"
        monkeypatch.setenv("SSL_CERT_FILE", box.ca_file)
        with pytest.raises(mail.MailError) as bad_login:
            await mail.test_connection(replace(server, password="wrong"), "imap")
        assert bad_login.value.code == "MAIL_AUTH"
        assert not box.downloaded
        assert not (await mail.fetch(server, limit=10)).messages

        now = datetime(2026, 12, 15, 0, 15, tzinfo=UTC)
        previous = now - timedelta(hours=2)
        since = now - timedelta(minutes=5)
        for when in (
            previous - timedelta(seconds=1),
            previous,
            since - timedelta(seconds=1),
            since,
        ):
            box.add(b"Subject: sample\r\n\r\nattachment\r\n", when)
        batch = await mail.fetch(server, limit=10, since=since, previous=previous)
        assert (batch.found, batch.scanned, batch.skipped) == (1, 1, 2)
        assert box.downloaded == [4]
        assert batch.messages[0].raw == box.inbox[-1][1]
        manual = await mail.fetch(server, limit=2)
        assert (manual.found, manual.scanned) == (4, 2)
        assert [item.uid for item in manual.messages] == ["4", "3"]


async def test_smtp_distinguishes_rejection_from_lost_acknowledgement(tmp_path, monkeypatch):
    with Mailbox(tmp_path) as box:
        monkeypatch.setenv("SSL_CERT_FILE", box.ca_file)
        server = mail.Server(box.host, box.smtp_port, "ssl", box.username, box.password)
        await mail.test_connection(server, "smtp")
        assert not box.sent

        async def submit(key):
            await mail.send(
                server,
                box.username,
                "test@example.com",
                "合成面试邀请",
                "仅供本机测试。",
                f"<{key}@example.com>",
            )

        box.reject = True
        with pytest.raises(mail.MailError) as rejected:
            await submit("rejected")
        assert rejected.value.code == "MAIL_REJECTED" and not rejected.value.uncertain
        assert not box.sent
        box.reject = False
        await submit("accepted")
        assert len(box.sent) == 1
        message = BytesParser(policy=policy.default).parsebytes(box.sent[0])
        assert message["Message-ID"] == "<accepted@example.com>"
        assert message["Subject"] == "合成面试邀请"
        assert message.get_content().strip() == "仅供本机测试。"
        box.drop_after_data = True
        with pytest.raises(mail.MailError) as uncertain:
            await submit("unknown")
        assert uncertain.value.code == "MAIL_UNCERTAIN" and uncertain.value.uncertain
        assert len(box.sent) == 2
