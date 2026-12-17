"""一次本地面试。排期和材料分析相互独立。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, case, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column

from app.core.db import Base
from app.models.recruitment import OwnedRecord


class Interview(OwnedRecord, Base):
    __tablename__ = "interviews"
    __table_args__ = (
        CheckConstraint("start_at < end_at", name="ck_interview_period"),
        CheckConstraint("job_source IN ('jd','resume')", name="ck_interview_job_source"),
        CheckConstraint(
            "analysis_status IN ('not_started','transcript_ready','analyzing','completed','failed')",
            name="ck_interview_analysis_status",
        ),
        Index("ix_interview_owner_start", "owner_id", "start_at"),
        Index("ix_interview_candidate_start", "resume_evaluation_id", "start_at"),
    )

    resume_evaluation_id: Mapped[UUID] = mapped_column(ForeignKey("resume_evaluations.id"))
    job_title: Mapped[str] = mapped_column(String(200))
    job_source: Mapped[str] = mapped_column(String(16))
    candidate_name: Mapped[str] = mapped_column(String(200))
    # 与评分时的 JD 一样保留当时引用的版本。删除或修改方案不影响历史面试。
    plan_id: Mapped[UUID | None]
    plan_content: Mapped[str | None] = mapped_column(Text)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancelled: Mapped[bool] = mapped_column(server_default="false")
    # 排期仅表示计划时段。按查询时间计算，无需定时写库，也不代表实际参会。
    schedule_status: Mapped[str] = column_property(
        case(
            (cancelled, "cancelled"),
            (end_at <= func.statement_timestamp(), "completed"),
            (start_at <= func.statement_timestamp(), "ongoing"),
            else_="scheduled",
        )
    )

    filename: Mapped[str | None] = mapped_column(Text)
    transcript: Mapped[str | None] = mapped_column(Text)
    analysis_status: Mapped[str] = mapped_column(String(24), server_default="not_started")
    analysis_error: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[UUID | None]
    analysis_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluation: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    analysis_history: Mapped[list[dict]] = mapped_column(JSONB, server_default="[]")
    # 腾讯侧预约与本地排期分别记录，转写草稿经用户确认后才进入分析。
    meeting: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    draft: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    reserved_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reserved_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
