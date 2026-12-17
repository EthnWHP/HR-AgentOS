"""培训试卷与成绩。题目随试卷删除，历史成绩按作者独立保留。"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Exam(Base):
    __tablename__ = "exams"
    __table_args__ = (
        CheckConstraint("duration_minutes = 60", name="ck_exam_duration"),
        CheckConstraint("total_score > 0", name="ck_exam_total"),
        CheckConstraint("version > 0", name="ck_exam_version"),
        Index("ix_exam_author_created", "author_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(100))
    duration_minutes: Mapped[int] = mapped_column(server_default="60")
    total_score: Mapped[Decimal] = mapped_column(Numeric())
    config: Mapped[dict] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(server_default="1")
    share_token: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        CheckConstraint(
            "question_type IN ('single_choice','multiple_choice','true_false','short_answer')",
            name="ck_question_type",
        ),
        CheckConstraint("score > 0", name="ck_question_score"),
        CheckConstraint("order_index > 0", name="ck_question_order"),
        UniqueConstraint("exam_id", "order_index", name="uq_question_order"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    exam_id: Mapped[UUID] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"))
    order_index: Mapped[int]
    question_type: Mapped[str] = mapped_column(String(24))
    question_text: Mapped[str] = mapped_column(Text)
    options: Mapped[list[str]] = mapped_column(JSONB)
    correct_answer: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    score: Mapped[Decimal] = mapped_column(Numeric())


class ExamResult(Base):
    __tablename__ = "exam_results"
    __table_args__ = (
        CheckConstraint("status = 'completed'", name="ck_exam_result_status"),
        CheckConstraint("score >= 0 AND score <= full_score", name="ck_exam_result_score"),
        UniqueConstraint("exam_id", "student_name", "department", name="uq_exam_student"),
        Index("ix_result_author_time", "author_id", text("submit_time DESC")),
        Index("ix_result_exam_time", "exam_id", text("submit_time DESC")),
        Index("ix_result_exam_department", "exam_id", "department"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # 改卷和删卷不影响成绩。这里的试卷 ID 用于筛选，不依赖现存卷头。
    exam_id: Mapped[UUID]
    exam_name: Mapped[str] = mapped_column(String(200))
    student_name: Mapped[str] = mapped_column(String(100))
    department: Mapped[str] = mapped_column(String(100))
    submit_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    full_score: Mapped[Decimal] = mapped_column(Numeric())
    score: Mapped[Decimal] = mapped_column(Numeric())
    status: Mapped[str] = mapped_column(String(16), server_default="completed")
    snapshot: Mapped[dict] = mapped_column(JSONB)
