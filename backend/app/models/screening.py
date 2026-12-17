"""候选人评价与面试方案。原件、提取文本与评分结果一起提交。"""

from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, LargeBinary, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.recruitment import OwnedRecord


class ResumeEvaluation(OwnedRecord, Base):
    __tablename__ = "resume_evaluations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'interview', 'rejected')", name="ck_evaluation_status"
        ),
        CheckConstraint("total_score BETWEEN 0 AND 100", name="ck_evaluation_score"),
        CheckConstraint("mode IN ('demo', 'live')", name="ck_evaluation_mode"),
        CheckConstraint(
            "octet_length(file_bytes) BETWEEN 1 AND 10485760", name="ck_evaluation_file_size"
        ),
        Index("ix_evaluation_owner_status_date", "owner_id", "status", text("created_at DESC")),
        Index("ix_evaluation_job", "job_description_id"),
    )

    # 保存当次评分依据和来源标识，原岗位修改或删除后仍可复核。
    job_description_id: Mapped[UUID]
    job_title: Mapped[str] = mapped_column(String(200))
    jd_content: Mapped[str] = mapped_column(Text)
    criteria_id: Mapped[UUID | None]
    criteria_version: Mapped[int | None]
    criteria_content: Mapped[str] = mapped_column(Text)

    filename: Mapped[str] = mapped_column(Text)
    file_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    resume_text: Mapped[str] = mapped_column(Text)
    candidate_name: Mapped[str] = mapped_column(Text)
    candidate_position: Mapped[str] = mapped_column(Text)
    education: Mapped[str] = mapped_column(Text)
    school: Mapped[str] = mapped_column(Text)
    work_years: Mapped[float | None]
    metrics: Mapped[list[dict]] = mapped_column(JSONB)
    model_score: Mapped[float]
    total_score: Mapped[float]
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")


class InterviewPlan(OwnedRecord, Base):
    __tablename__ = "interview_plans"
    __table_args__ = (CheckConstraint("question_count >= 15", name="ck_plan_question_count"),)

    resume_evaluation_id: Mapped[UUID] = mapped_column(
        ForeignKey("resume_evaluations.id", ondelete="CASCADE"), unique=True
    )
    content: Mapped[str] = mapped_column(Text)
    question_count: Mapped[int]
