"""只通过校验证书的 TLS 收发邮件。阻塞式客户端在工作线程中使用并关闭。"""

import asyncio
import imaplib
import re
import smtplib
import ssl
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, parsedate_to_datetime
from ipaddress import ip_address

TIMEOUT = 20
MAX_MESSAGE = 25 * 1024 * 1024
MAX_BATCH = 100 * 1024 * 1024


@dataclass(frozen=True)
class Server:
    host: str
    port: int
    security: str
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class Incoming:
    uid: str
    raw: bytes = field(repr=False)
    error: str = ""


@dataclass(frozen=True)
class Batch:
    found: int
    scanned: int
    skipped: int
    messages: list[Incoming]


class MailError(Exception):
    def __init__(self, code: str, message: str, uncertain: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.uncertain = uncertain


def _host_valid(host: str) -> bool:
    if ":" in host:
        try:
            return "%" not in host and ip_address(host).version == 6
        except ValueError:
            return False
    return len(host) <= 253 and all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
        for label in host.split(".")
    )


@contextmanager
def _connection(server: Server, protocol: str):
    if (
        protocol not in ("imap", "smtp")
        or server.security not in ("ssl", "starttls")
        or not _host_valid(server.host)
        or not 1 <= server.port <= 65535
        or not re.fullmatch(r"[!-~]+", server.username)
        or not re.fullmatch(r"[ -~]+", server.password)
    ):
        raise MailError("MAIL_CONFIG", "请检查服务器、端口、加密方式、账号和授权码")
    inbound = protocol == "imap"
    implicit = server.security == "ssl"
    client = None
    stage = "connect"
    try:
        ctx = ssl.create_default_context()
        if inbound:
            if implicit:
                client = imaplib.IMAP4_SSL(
                    server.host, server.port, ssl_context=ctx, timeout=TIMEOUT
                )
            else:
                client = imaplib.IMAP4(server.host, server.port, timeout=TIMEOUT)
                stage = "tls"
                if client.starttls(ssl_context=ctx)[0] != "OK":
                    raise imaplib.IMAP4.error()
        elif implicit:
            client = smtplib.SMTP_SSL(server.host, server.port, context=ctx, timeout=TIMEOUT)
        else:
            client = smtplib.SMTP(server.host, server.port, timeout=TIMEOUT)
            stage = "tls"
            if client.starttls(context=ctx)[0] != 220:
                raise smtplib.SMTPNotSupportedError()
        stage = "login"
        client.login(server.username, server.password)
        stage = "ready"
        yield client
    except MailError:
        raise
    except Exception as exc:  # noqa: BLE001 - 传输边界统一脱敏。
        # IMAP / SMTP 异常可能带有账号、服务端回执或邮件内容，不传播原文。
        if stage == "tls" or isinstance(exc, ssl.SSLError):
            raise MailError("MAIL_TLS", "TLS 连接失败，请核对证书、端口及加密方式") from None
        if stage == "login" and not isinstance(
            exc, (ConnectionError, TimeoutError, smtplib.SMTPServerDisconnected)
        ):
            raise MailError("MAIL_AUTH", "邮箱认证失败，请检查账号、授权码和服务权限") from None
        if stage == "ready" and inbound:
            raise MailError("MAIL_READ", "收件箱读取失败，请检查邮箱访问权限并重试") from None
        raise MailError("MAIL_CONNECTION", "邮箱连接失败，请核对服务器地址及网络") from None
    finally:
        if client is not None:
            # QUIT / LOGOUT 失败不改变已经确认的提交或读取结果。
            with suppress(Exception):
                if inbound:
                    client.logout()
                else:
                    client.quit()
            with suppress(Exception):
                if inbound and client.file and not client.file.closed:
                    client.shutdown()
                elif not inbound and client.sock:
                    client.close()


def _test(server: Server, protocol: str):
    with _connection(server, protocol):
        pass


async def test_connection(server: Server, protocol: str) -> None:
    await asyncio.to_thread(_test, server, protocol)


def _header_address(address: str) -> Address:
    if not re.fullmatch(r"[!-~]+", address):
        raise ValueError
    parsed = Address(addr_spec=address)
    if not parsed.domain or parsed.addr_spec != address:
        raise ValueError
    return parsed


def _send(server: Server, sender: str, recipient: str, subject: str, body: str, message_id: str):
    try:
        msg = EmailMessage(policy=SMTP)
        msg["From"] = _header_address(sender)
        msg["To"] = _header_address(recipient)
        if not subject.strip() or not body.strip() or re.search(r"[\x00-\x1f\x7f]", subject):
            raise ValueError
        msg["Subject"] = subject
        msg["Date"] = formatdate(usegmt=True)
        mid = message_id.removeprefix("<").removesuffix(">")
        if not re.fullmatch(r"[\w.+=-]+@[A-Za-z0-9.-]+", mid, re.ASCII):
            raise ValueError
        msg["Message-ID"] = f"<{mid}>"
        msg.set_content(body, charset="utf-8", cte="base64")
        payload = msg.as_bytes()
    except Exception:  # noqa: BLE001 - 邮件字段解析异常不得泄漏原始内容。
        raise MailError("MAIL_CONFIG", "请检查发件地址、单个收件地址、主题和正文") from None

    with _connection(server, "smtp") as client:
        if client.mail(sender)[0] != 250 or client.rcpt(recipient)[0] not in (250, 251):
            raise MailError("MAIL_REJECTED", "SMTP 拒绝了发件或收件地址，请核对后重试")
        # DATA 前断线表示未提交。DATA 后若无法确认服务器结果，不得自动重发。
        try:
            status, _ = client.data(payload)
        except smtplib.SMTPDataError:
            raise MailError("MAIL_REJECTED", "SMTP 拒收了邮件，请检查内容及发送权限") from None
        except Exception:  # noqa: BLE001 - DATA 期间任何未确认结果都不可重发。
            status = None
        if status is not None and 400 <= status < 600:
            raise MailError("MAIL_REJECTED", "SMTP 拒收了邮件，请检查内容及发送权限")
        if status != 250:
            raise MailError("MAIL_UNCERTAIN", "提交结果未知，请先核对发件记录，避免重复发送", True)


async def send(
    server: Server, sender: str, recipient: str, subject: str, body: str, message_id: str
) -> None:
    await asyncio.to_thread(_send, server, sender, recipient, subject, body, message_id)


def _search(client, start: datetime | None) -> list[str]:
    if client.select("INBOX", readonly=True)[0] != "OK":
        raise MailError("MAIL_READ", "无法只读打开收件箱")
    query = ("ALL",)
    if start:
        # SINCE 只比较当地日历日。多取一天的元数据，再按 INTERNALDATE 时区精确过滤。
        day = (start.astimezone(UTC) - timedelta(days=1)).date()
        query = ("SINCE", f"{day.day:02}-{imaplib.Months[day.month]}-{day.year:04}")
    status, rows = client.uid("SEARCH", None, *query)
    if status != "OK" or not rows or rows[0] is None:
        raise MailError("MAIL_READ", "收件箱搜索失败")
    uids = rows[0].decode("ascii").split()
    if not all(re.fullmatch(r"[1-9][0-9]{0,9}", uid) for uid in uids):
        raise MailError("MAIL_READ", "收件箱返回了无效的邮件编号")
    return sorted(set(uids), key=int)


def _metadata(client, uids: list[str]) -> dict[str, tuple[int, datetime]]:
    result = {}
    for i in range(0, len(uids), 200):
        status, rows = client.uid(
            "FETCH", ",".join(uids[i : i + 200]), "(UID INTERNALDATE RFC822.SIZE)"
        )
        if status != "OK":
            raise MailError("MAIL_READ", "邮件大小和收件时间读取失败")
        for row in rows:
            if not isinstance(row, bytes):
                continue
            uid = re.search(rb"\bUID (\d+)", row, re.IGNORECASE)
            size = re.search(rb"\bRFC822\.SIZE (\d+)", row, re.IGNORECASE)
            stamp = re.search(rb'\bINTERNALDATE "([^"]+)"', row, re.IGNORECASE)
            if uid and size and stamp:
                try:
                    received = parsedate_to_datetime(stamp[1].decode("ascii"))
                    if received.tzinfo is not None:
                        result[uid[1].decode("ascii")] = int(size[1]), received
                except (ValueError, OverflowError):
                    # 异常日期只使当前邮件不可用，不影响同批的其他邮件。
                    continue
    return result


def _read(client, uid: str, size: int, remaining: int) -> Incoming:
    if size > MAX_MESSAGE:
        return Incoming(uid, b"", "单封邮件超过 25 MiB，未下载")
    if size > remaining:
        return Incoming(uid, b"", "本轮邮件总量超过 100 MiB，未下载")
    status, rows = client.uid("FETCH", uid, f"(BODY.PEEK[]<0.{MAX_MESSAGE + 1}>)")
    if status == "OK":
        for item in rows:
            if isinstance(item, tuple) and item[1] and len(item[1]) == size:
                return Incoming(uid, item[1])
    return Incoming(uid, b"", "邮件下载失败或内容不完整")


def _fetch(server: Server, limit: int, since: datetime | None, previous: datetime | None) -> Batch:
    if not 1 <= limit <= 50:
        raise MailError("MAIL_CONFIG", "每次扫描 1 至 50 封邮件")
    with _connection(server, "imap") as client:
        start = min(previous, since) if previous and since else since
        uids = _search(client, start)
        found, skipped = len(uids), 0
        if since is None:
            uids = uids[-limit:]
        info = _metadata(client, uids)
        if since is not None:
            # 停机窗口仅统计数量，绝不请求这些邮件的正文。
            if previous:
                skipped = sum(uid in info and previous <= info[uid][1] < since for uid in uids)
            # 搜索后可能已有单封邮件被删除。将缺失元数据的命中计作读取失败。
            uids = [uid for uid in uids if uid not in info or info[uid][1] >= since]
            found = len(uids)
        messages = []
        remaining = MAX_BATCH
        for uid in reversed(uids[-limit:]):
            if uid not in info:
                messages.append(Incoming(uid, b"", "未找到邮件元数据"))
                continue
            item = _read(client, uid, info[uid][0], remaining)
            remaining -= len(item.raw)
            messages.append(item)
        return Batch(found, len(messages), skipped, messages)


async def fetch(
    server: Server, *, limit: int, since: datetime | None = None, previous: datetime | None = None
) -> Batch:
    return await asyncio.to_thread(_fetch, server, limit, since, previous)
