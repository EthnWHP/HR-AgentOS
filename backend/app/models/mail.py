"""邮箱配置和抓取产物归配置创建者，SMTP 提交记录归发信人。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.recruitment import OwnedRecord


class Mailbox(OwnedRecord, Base):
    __tablename__ = "mailboxes"
    __table_args__ = (
        Index(
            "uq_mail_owner_email",
            "owner_id",
            "email",
            unique=True,
            postgresql_where=text("NOT removed"),
        ),
        CheckConstraint("interval_minutes BETWEEN 1 AND 1440", name="ck_mail_interval"),
        CheckConstraint(
            "imap_security IN ('ssl','starttls') AND smtp_security IN ('ssl','starttls')",
            name="ck_mail_tls",
        ),
    )

    email: Mapped[str] = mapped_column(String(254))
    encrypted_password: Mapped[str] = mapped_column(Text)
    imap_host: Mapped[str] = mapped_column(String(253))
    imap_port: Mapped[int]
    imap_security: Mapped[str] = mapped_column(String(8))
    smtp_host: Mapped[str] = mapped_column(String(253))
    smtp_port: Mapped[int]
    smtp_security: Mapped[str] = mapped_column(String(8))
    enabled: Mapped[bool]
    auto_fetch: Mapped[bool]
    interval_minutes: Mapped[int]
    keywords: Mapped[list[str]] = mapped_column(JSONB)
    job_titles: Mapped[list[str]] = mapped_column(JSONB)
    use_default: Mapped[bool]
    removed: Mapped[bool] = mapped_column(default=False)
    connection_status: Mapped[str] = mapped_column(String(16), default="untested")
    connection_message: Mapped[str] = mapped_column(Text, default="")
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FetchLog(OwnedRecord, Base):
    __tablename__ = "mail_fetch_logs"
    __table_args__ = (Index("ix_mail_log_config", "config_id", "created_at"),)

    config_id: Mapped[UUID] = mapped_column(ForeignKey("mailboxes.id"))
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="running")
    found: Mapped[int] = mapped_column(default=0)
    scanned: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[int] = mapped_column(default=0)
    duplicates: Mapped[int] = mapped_column(default=0)
    saved: Mapped[int] = mapped_column(default=0)
    evaluated: Mapped[int] = mapped_column(default=0)
    failed: Mapped[int] = mapped_column(default=0)
    by_type: Mapped[dict] = mapped_column(JSONB, default=dict)
    message: Mapped[str] = mapped_column(Text, default="")


class MailAttachment(OwnedRecord, Base):
    __tablename__ = "mail_attachments"
    __table_args__ = (
        UniqueConstraint("config_id", "message_key", "part", name="uq_mail_part"),
        Index("ix_mail_attachment_owner", "owner_id", "created_at"),
    )

    config_id: Mapped[UUID] = mapped_column(ForeignKey("mailboxes.id"))
    message_key: Mapped[str] = mapped_column(String(64))
    attachment_set: Mapped[str] = mapped_column(String(64))
    part: Mapped[int]
    filename: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    job_title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    error: Mapped[str] = mapped_column(Text, default="")
    evaluation_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("resume_evaluations.id"), unique=True
    )


class MailSubmission(OwnedRecord, Base):
    __tablename__ = "mail_submissions"
    __table_args__ = (
        UniqueConstraint("owner_id", "conversation_id", "digest", name="uq_mail_submission"),
        CheckConstraint("status IN ('unknown','failed','submitted')", name="ck_mail_submission"),
    )

    # 会话删除后仍保留最少的投递凭据。不复制邮件正文、主题或收件人。
    conversation_id: Mapped[UUID]
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    message: Mapped[str] = mapped_column(Text)
