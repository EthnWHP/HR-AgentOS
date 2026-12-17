"""会话所有者与有序消息。来源保留提问时的权限受限快照。"""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.recruitment import OwnedRecord


class Conversation(OwnedRecord, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("source IN ('knowledge','workbench')", name="ck_conversation_source"),
        CheckConstraint("status IN ('active','archived')", name="ck_conversation_status"),
        CheckConstraint("message_count >= 0", name="ck_conversation_count"),
        UniqueConstraint("owner_id", "create_key", name="uq_conversation_create_key"),
        Index("ix_conversation_owner_updated", "owner_id", text("updated_at DESC")),
        Index("ix_conversation_owner_source", "owner_id", "source"),
    )

    source: Mapped[str] = mapped_column(String(16))
    create_key: Mapped[UUID]
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    message_count: Mapped[int] = mapped_column(server_default="0")


class ConfirmationReceipt(Base):
    """只记录被领取的确认摘要。执行结果和业务状态分别以消息、产物为准。"""

    __tablename__ = "confirmation_receipts"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    card_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user','assistant','system')", name="ck_message_role"),
        CheckConstraint("seq > 0", name="ck_message_seq"),
        UniqueConstraint("conversation_id", "seq", name="uq_message_seq"),
        Index(
            "uq_message_client_id",
            "conversation_id",
            "client_message_id",
            unique=True,
            postgresql_where=text("client_message_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    seq: Mapped[int]
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    context: Mapped[dict] = mapped_column(JSONB)
    client_message_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
