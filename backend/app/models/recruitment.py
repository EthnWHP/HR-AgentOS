"""岗位、版本化评分标准及保存请求的幂等映射。"""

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
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class OwnedRecord:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class JobDescription(OwnedRecord, Base):
    __tablename__ = "job_descriptions"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_jd_status"),
        Index("ix_jd_owner_status_updated", "owner_id", "status", text("updated_at DESC")),
    )

    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(200))
    salary: Mapped[str | None] = mapped_column(String(200))
    experience: Mapped[str | None] = mapped_column(String(200))
    education: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), server_default="draft")


class ScoringCriteria(OwnedRecord, Base):
    __tablename__ = "scoring_criteria"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'active', 'archived')", name="ck_criteria_status"),
        UniqueConstraint("job_description_id", "version", name="uq_criteria_job_version"),
        Index(
            "uq_criteria_active",
            "job_description_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    job_description_id: Mapped[UUID] = mapped_column(ForeignKey("job_descriptions.id"))
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    version: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), server_default="active")


class IdempotencyKey(OwnedRecord, Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("owner_id", "scope", "key", name="uq_save_key"),)

    scope: Mapped[str] = mapped_column(String(32))
    key: Mapped[UUID]
    resource_id: Mapped[UUID]
