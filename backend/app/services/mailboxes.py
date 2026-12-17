"""个人收件账号。口令只在本机加解密，API 使用独立的只读响应模型。"""

import os
from contextlib import contextmanager
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters import mail
from app.core.config import settings
from app.core.errors import AppError
from app.models.mail import Mailbox
from app.schemas.mail import MailboxWrite, Preview
from app.services.resume_files import _safe_name

_busy: set[tuple[UUID, UUID]] = set()


@contextmanager
def working(owner: UUID, config_id: UUID):
    """单实例内手动、轮询和配置变更互斥，网络请求期间无需占用数据库锁。"""
    key = (owner, config_id)
    if key in _busy:
        raise AppError(409, "MAILBOX_BUSY", "该邮箱正在操作中，请稍后刷新")
    _busy.add(key)
    try:
        yield
    finally:
        _busy.remove(key)


def _cipher(create=False):
    folder = settings.mail_dir
    key = folder / ".inbox.key"
    if create and not key.exists():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(Fernet.generate_key())
        except FileExistsError:
            pass
    return Fernet(key.read_bytes())


def server(box: Mailbox, protocol="imap") -> mail.Server:
    try:
        password = _cipher().decrypt(box.encrypted_password.encode()).decode()
    except (OSError, ValueError, InvalidToken):
        raise mail.MailError(
            "MAIL_CONFIG", "无法解密授权码，请恢复本机密钥或重新填写授权码"
        ) from None
    if protocol == "imap":
        return mail.Server(box.imap_host, box.imap_port, box.imap_security, box.email, password)
    return mail.Server(box.smtp_host, box.smtp_port, box.smtp_security, box.email, password)


async def get(db: AsyncSession, owner: UUID, config_id: UUID, *, enabled=False) -> Mailbox:
    row = await db.scalar(
        select(Mailbox).where(Mailbox.id == config_id, Mailbox.owner_id == owner, ~Mailbox.removed)
    )
    if not row:
        raise AppError(404, "MAILBOX_NOT_FOUND", "未找到该邮箱配置")
    if enabled and not row.enabled:
        raise AppError(409, "MAILBOX_DISABLED", "请先启用邮箱")
    return row


async def save(db: AsyncSession, owner: UUID, body: MailboxWrite, box: Mailbox | None = None):
    values = body.model_dump(exclude={"password"})
    if box and box.email != body.email:
        raise AppError(422, "MAILBOX_ADDRESS", "更换邮箱地址请新建配置")
    changed = not box or any(
        k.startswith(("imap_", "smtp_")) and getattr(box, k) != v for k, v in values.items()
    )
    if changed and not body.password.strip():
        raise AppError(422, "MAIL_PASSWORD_REQUIRED", "新建或更改连接参数时请填写邮箱授权码")
    if body.auto_fetch and not body.enabled:
        raise AppError(422, "INVALID_INPUT", "请先启用邮箱再开启定时抓取")
    if not box:
        box = Mailbox(owner_id=owner)
        db.add(box)
    if body.password:
        try:
            box.encrypted_password = _cipher(create=True).encrypt(body.password.encode()).decode()
        except (OSError, ValueError):
            raise AppError(503, "MAIL_KEY_ERROR", "本机邮箱密钥不可用，请核对存储目录") from None
        box.connection_status = "untested"
        box.connection_message = ""
        box.last_test_at = None
    if box.auto_fetch != body.auto_fetch or box.interval_minutes != body.interval_minutes:
        box.last_poll_at = datetime.now(UTC) if body.auto_fetch else None
    for k, v in values.items():
        setattr(box, k, v)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise AppError(409, "MAILBOX_EXISTS", "该邮箱已配置，请编辑已有记录") from None
    await db.refresh(box)
    return box


async def check(db: AsyncSession, box: Mailbox):
    await db.commit()
    try:
        await mail.test_connection(server(box), "imap")
        if box.smtp_host:
            await mail.test_connection(server(box, "smtp"), "smtp")
        box.connection_status = "connected"
        box.connection_message = "IMAP 与 SMTP 连接成功" if box.smtp_host else "IMAP 连接成功"
    except mail.MailError as exc:
        box.connection_status = "error"
        box.connection_message = exc.message
    box.last_test_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(box)
    return box


def clean(value) -> str:
    return " ".join(str(value or "").replace("\x00", "").split())[:500]


def parse(raw: bytes):
    return BytesParser(policy=policy.default).parsebytes(raw)


async def latest(db: AsyncSession, box: Mailbox):
    await db.commit()
    try:
        batch = await mail.fetch(server(box), limit=1)
        if not batch.messages:
            return None
        first = batch.messages[0]
        if first.error:
            raise AppError(502, "MAIL_READ", first.error)
        msg = parse(first.raw)
        date = ""
        try:
            date = parsedate_to_datetime(str(msg.get("Date", ""))).isoformat()
        except (ValueError, TypeError, OverflowError):
            pass
        return Preview(
            subject=clean(msg.get("Subject")),
            sender=clean(msg.get("From")),
            received_at=date,
            filenames=[_safe_name(p.get_filename()) for p in msg.walk() if p.get_filename()][:50],
        )
    except mail.MailError as exc:
        raise AppError(502, exc.code, exc.message) from None
    except AppError:
        raise
    except Exception:  # noqa: BLE001
        raise AppError(502, "MAIL_READ", "邮件格式无法解析") from None
