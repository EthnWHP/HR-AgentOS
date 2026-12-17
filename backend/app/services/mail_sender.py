"""发件身份由运维配置，与个人收件授权独立。发出前提交幂等记录。"""

from dataclasses import dataclass
from uuid import UUID, uuid4

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters import mail
from app.core.config import settings
from app.core.errors import AppError
from app.models.mail import MailSubmission


@dataclass(frozen=True)
class Submission:
    id: UUID
    status: str
    message: str
    sender: str


def sender_for(owner: UUID) -> str:
    try:
        address = validate_email(
            settings.mail_sender, check_deliverability=False, allow_smtputf8=False
        ).ascii_email
    except EmailNotValidError:
        address = None
    if not address or not settings.mail_smtp_host or not settings.mail_sender_password:
        raise AppError(
            409, "MAIL_NOT_CONFIGURED", "未配置助手的 SMTP 发件账号。草稿已保留，请联系运维人员。"
        )
    if str(owner) not in {u.strip() for u in settings.mail_sender_users.split(",")}:
        raise AppError(403, "MAIL_FORBIDDEN", "当前账号未获发信授权，草稿已保留。请联系运维人员。")
    return address


async def submit(
    db: AsyncSession,
    owner: UUID,
    thread: UUID,
    digest: str,
    recipient_email: str,
    subject: str,
    body: str,
) -> Submission:
    sender = sender_for(owner)
    server = mail.Server(
        settings.mail_smtp_host,
        settings.mail_smtp_port,
        settings.mail_smtp_security,
        sender,
        settings.mail_sender_password,
    )
    key = uuid4()
    # 进程在 DATA 或回写期间退出也不得把不确定的提交当成失败重试。
    unknown = "提交结果未知，请先在发件服务器核对记录，切勿重复发送。"
    claimed = await db.scalar(
        insert(MailSubmission)
        .values(
            id=key,
            owner_id=owner,
            conversation_id=thread,
            digest=digest,
            status="unknown",
            message=unknown,
        )
        .on_conflict_do_nothing()
        .returning(MailSubmission.id)
    )
    if not claimed:
        raise AppError(409, "CONFIRMATION_DUPLICATE", "这封邮件已处理，请刷新核对提交结果")
    await db.commit()
    try:
        await mail.send(
            server, sender, recipient_email, subject, body, f"<{key}@{sender.rsplit('@', 1)[1]}>"
        )
        status, message = "submitted", "已提交给 SMTP 服务器，未确认送达。"
    except mail.MailError as exc:
        if exc.uncertain:
            return Submission(key, "unknown", unknown, sender)
        status, message = "failed", exc.message
    except Exception:  # noqa: BLE001 - 未知的通信问题不推断为可重试。
        return Submission(key, "unknown", unknown, sender)
    try:
        await db.execute(
            update(MailSubmission)
            .where(MailSubmission.id == key)
            .values(status=status, message=message)
        )
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        return Submission(key, "unknown", unknown, sender)
    return Submission(key, status, message, sender)
