"""验证邮件传输边界。仅使用本地协议替身，无网络调用。"""

import imaplib
import smtplib
import ssl
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.parser import BytesParser
from email.policy import default
from unittest.mock import Mock

import pytest

from app.adapters import mail

ACCOUNT = mail.Server("mail.example.com", 993, "ssl", "hr@example.com", "fake-private-value")
MESSAGE = (ACCOUNT.username, "user@example.com", "面试邀请", "欢迎参加\n面试", "123@example.com")


@pytest.fixture
def imap(monkeypatch):
    connection = Mock()
    connection.return_value.select.return_value = ("OK", [])
    monkeypatch.setattr(imaplib, "IMAP4_SSL", connection)
    return connection


@pytest.fixture
def smtp(monkeypatch):
    connection = Mock()
    client = connection.return_value
    client.mail.return_value = client.rcpt.return_value = client.data.return_value = (250, b"ok")
    monkeypatch.setattr(smtplib, "SMTP_SSL", connection)
    return connection


@pytest.mark.parametrize(
    "changes",
    [
        {"host": "example.com:1001"},
        {"host": "example.com\r\nDATA"},
        {"host": "https://example.org/path"},
        {"host": "a..local"},
        {"security": "plain"},
        {"port": 65536},
        {"username": "hr\nfoo"},
        {"password": "xyz\r\n"},
        {"password": ""},
    ],
)
async def test_invalid_config_rejected_before_network(changes, imap):
    assert ACCOUNT.password not in repr(ACCOUNT)
    with pytest.raises(mail.MailError, match="授权码"):
        await mail.test_connection(replace(ACCOUNT, **changes), "imap")
    imap.assert_not_called()


@pytest.mark.parametrize("protocol", ["imap", "smtp"])
@pytest.mark.parametrize("upgrade", ["success", "failure", "exception"])
async def test_starttls_must_succeed_before_login(protocol, upgrade, monkeypatch, smtp, imap):
    factory = Mock()
    tls_client = factory.return_value
    inbound = protocol == "imap"
    if inbound:
        monkeypatch.setattr(imaplib, "IMAP4", factory)
    else:
        monkeypatch.setattr(smtplib, "SMTP", factory)
    server = replace(ACCOUNT, security="starttls", port=143 if inbound else 587)
    if upgrade == "success":
        tls_client.starttls.return_value = ("OK" if inbound else 220, [])
        await mail.test_connection(server, protocol)
        tls_client.login.assert_called_once()
    else:
        tls_client.starttls.return_value = ("NO" if inbound else 454, [])
        if upgrade == "exception":
            tls_client.starttls.side_effect = ssl.SSLError("secret")
        with pytest.raises(mail.MailError, match="TLS") as failed:
            await mail.test_connection(server, protocol)
        assert failed.value.code == "MAIL_TLS"
        tls_client.login.assert_not_called()
    context = tls_client.starttls.call_args.kwargs["ssl_context" if inbound else "context"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    smtp.assert_not_called()
    imap.assert_not_called()


@pytest.mark.parametrize(
    ("stage", "exc", "code"),
    [
        ("connect", ssl.SSLCertVerificationError(ACCOUNT.password), "MAIL_TLS"),
        ("connect", ConnectionRefusedError(ACCOUNT.password), "MAIL_CONNECTION"),
        ("login", smtplib.SMTPAuthenticationError(535, ACCOUNT.password), "MAIL_AUTH"),
        ("login", TimeoutError(ACCOUNT.password), "MAIL_CONNECTION"),
        ("rcpt", smtplib.SMTPServerDisconnected(ACCOUNT.password), "MAIL_CONNECTION"),
        ("data", smtplib.SMTPServerDisconnected(ACCOUNT.password), "MAIL_UNCERTAIN"),
        ("data", smtplib.SMTPDataError(554, ACCOUNT.password), "MAIL_REJECTED"),
    ],
)
async def test_smtp_failures_sanitized_and_no_retry(smtp, stage, exc, code):
    client = smtp.return_value
    target = smtp if stage == "connect" else getattr(client, stage)
    target.side_effect = exc
    with pytest.raises(mail.MailError) as failure:
        await mail.send(ACCOUNT, *MESSAGE)
    assert failure.value.code == code
    assert failure.value.uncertain == (code == "MAIL_UNCERTAIN")
    assert ACCOUNT.password not in repr(failure.value)
    assert client.data.call_count == (stage == "data")


@pytest.mark.parametrize("stage", ["mail", "rcpt", "data"])
async def test_explicit_refusal_never_submitted(stage, smtp):
    client = smtp.return_value
    getattr(client, stage).return_value = (550, b"no")
    with pytest.raises(mail.MailError) as failure:
        await mail.send(ACCOUNT, *MESSAGE)
    assert failure.value.code == "MAIL_REJECTED"
    assert not failure.value.uncertain
    assert client.data.call_count == (stage == "data")


@pytest.mark.parametrize(
    ("index", "content"),
    [
        (1, "test@example.com,another@example.com"),
        (1, "local"),
        (1, "test(other)@example.com"),
        (1, "a@example.com\r\nBcc:test@example.com"),
        (2, "hello\r\nCc: other@example.com"),
        (3, "  "),
        (4, "bad-id\nother"),
    ],
)
async def test_header_safety(index, content, smtp):
    args = list(MESSAGE)
    args[index] = content
    with pytest.raises(mail.MailError):
        await mail.send(ACCOUNT, *args)
    smtp.assert_not_called()


async def test_utf8_message_and_quit_failure_preserves_submission(smtp):
    client = smtp.return_value
    client.quit.side_effect = TimeoutError
    await mail.send(replace(ACCOUNT, host="::1"), *MESSAGE)
    assert smtp.call_args.kwargs["context"].check_hostname
    client.data.assert_called_once()
    message = BytesParser(policy=default).parsebytes(client.data.call_args.args[0])
    assert message["Message-ID"] == "<123@example.com>"
    assert message["Subject"] == MESSAGE[2]
    assert message.get_content_type() == "text/plain"
    assert message.get_content().splitlines() == MESSAGE[3].splitlines()
    client.close.assert_called_once()


def metadata(uid, size, timestamp="12:00:00"):
    return (
        f'{uid} (UID {uid} RFC822.SIZE {size} INTERNALDATE "15-Dec-2026 {timestamp} +0800")'
    ).encode()


async def test_manual_scan_limits_size_and_broken_items(imap, monkeypatch):
    monkeypatch.setattr(mail, "MAX_BATCH", 4)
    client = imap.return_value
    client.uid.side_effect = [
        ("OK", [b"1 2 3 4 5 6 7"]),
        (
            "OK",
            [
                None,
                metadata(4, 2),
                metadata(5, 2),
                metadata(6, mail.MAX_MESSAGE + 1),
                metadata(7, 3),
            ],
        ),
        ("OK", [(b"7 (UID 7 BODY[]<0>", b"raw"), b")"]),
    ]
    result = await mail.fetch(ACCOUNT, limit=5)
    assert (result.found, result.scanned, result.skipped) == (7, 5, 0)
    assert result.messages[0].raw == b"raw"
    assert "25 MiB" in result.messages[1].error
    assert "100 MiB" in result.messages[2].error
    assert all(item.error and not item.raw for item in result.messages[1:])
    assert client.uid.call_count == 3
    client.select.assert_called_once_with("INBOX", readonly=True)
    client.logout.assert_called_once()


async def test_scheduled_downtime_only_uses_metadata(imap):
    client = imap.return_value
    client.uid.side_effect = [
        ("OK", [b"1 2 3 4 5"]),
        (
            "OK",
            [
                metadata(1, 1, "09:59:59"),
                metadata(2, 1, "10:00:00"),
                metadata(3, 1, "11:59:59"),
                metadata(4, 1, "12:00:00"),
                metadata(5, 1, "12:00:01"),
            ],
        ),
        ("NO", [b"failed"]),
        ("OK", [(b"4 (UID 4 BODY[]<0>", b"x")]),
    ]
    since = datetime(2026, 12, 15, 4, tzinfo=UTC)
    results = await mail.fetch(ACCOUNT, limit=10, since=since, previous=since - timedelta(hours=2))
    assert (results.found, results.scanned, results.skipped) == (2, 2, 2)
    assert results.messages[0].error
    assert results.messages[1].raw == b"x"
    assert [call.args[1] for call in client.uid.call_args_list[2:]] == ["5", "4"]
    assert all("BODY.PEEK[]" in call.args[2] for call in client.uid.call_args_list[2:])


async def test_missing_and_malformed_metadata_avoid_body_download(imap):
    client = imap.return_value
    client.file.closed = False
    client.logout.side_effect = TimeoutError
    client.uid.side_effect = [
        ("OK", [b"1 2 3"]),
        ("OK", [metadata(1, 1, "invalid"), metadata(3, 1)]),
        ("OK", [(b"3 (UID 3 BODY[]<0>", b"x")]),
    ]
    since = datetime(2026, 12, 15, 4, tzinfo=UTC)
    results = await mail.fetch(ACCOUNT, limit=10, since=since, previous=since - timedelta(hours=2))
    assert results.messages[0].raw == b"x"
    assert all(item.error and not item.raw for item in results.messages[1:])
    assert client.uid.call_count == 3
    client.shutdown.assert_called_once()


@pytest.mark.parametrize(
    "responses",
    [
        [("NO", [b"failed"])],
        [("OK", [b"1:9"])],
        [("OK", [b"1"]), ("NO", [])],
        [("OK", [b"1"]), ("OK", [metadata(1, 2)]), imaplib.IMAP4.abort(ACCOUNT.password)],
    ],
)
async def test_read_failure_is_visible_and_sanitized(imap, responses):
    imap.return_value.uid.side_effect = responses
    with pytest.raises(mail.MailError) as failed:
        await mail.fetch(ACCOUNT, limit=50)
    assert failed.value.code == "MAIL_READ" and ACCOUNT.password not in str(failed.value)


async def test_search_and_limit_sanity(imap):
    with pytest.raises(mail.MailError, match="扫描"):
        await mail.fetch(ACCOUNT, limit=0)
    imap.assert_not_called()
    imap.return_value.select.return_value = ("NO", [])
    with pytest.raises(mail.MailError, match="收件箱"):
        await mail.fetch(ACCOUNT, limit=1)
