"""培训考试、题目和独立成绩快照。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "exams",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("subject", sa.String(100), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), server_default="60", nullable=False),
        sa.Column("total_score", sa.Numeric(), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("share_token", sa.String(64), unique=True, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("duration_minutes = 60", name="ck_exam_duration"),
        sa.CheckConstraint("total_score > 0", name="ck_exam_total"),
        sa.CheckConstraint("version > 0", name="ck_exam_version"),
    )
    op.create_index("ix_exam_author_created", "exams", ["author_id", sa.text("created_at DESC")])
    op.create_table(
        "questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "exam_id", sa.Uuid(), sa.ForeignKey("exams.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("order_index", sa.Integer(), nullable=False),
        sa.Column("question_type", sa.String(24), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("options", JSONB(), nullable=False),
        sa.Column("correct_answer", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("score", sa.Numeric(), nullable=False),
        sa.CheckConstraint(
            "question_type IN ('single_choice','multiple_choice','true_false','short_answer')",
            name="ck_question_type",
        ),
        sa.CheckConstraint("score > 0", name="ck_question_score"),
        sa.CheckConstraint("order_index > 0", name="ck_question_order"),
        sa.UniqueConstraint("exam_id", "order_index", name="uq_question_order"),
    )
    op.create_table(
        "exam_results",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("exam_id", sa.Uuid(), nullable=False),
        sa.Column("exam_name", sa.String(200), nullable=False),
        sa.Column("student_name", sa.String(100), nullable=False),
        sa.Column("department", sa.String(100), nullable=False),
        sa.Column("submit_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("full_score", sa.Numeric(), nullable=False),
        sa.Column("score", sa.Numeric(), nullable=False),
        sa.Column("status", sa.String(16), server_default="completed", nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.CheckConstraint("status = 'completed'", name="ck_exam_result_status"),
        sa.CheckConstraint("score >= 0 AND score <= full_score", name="ck_exam_result_score"),
        sa.UniqueConstraint("exam_id", "student_name", "department", name="uq_exam_student"),
    )
    op.create_index(
        "ix_result_author_time", "exam_results", ["author_id", sa.text("submit_time DESC")]
    )
    op.create_index("ix_result_exam_time", "exam_results", ["exam_id", sa.text("submit_time DESC")])
    op.create_index("ix_result_exam_department", "exam_results", ["exam_id", "department"])


def downgrade():
    op.drop_table("exam_results")
    op.drop_table("questions")
    op.drop_table("exams")
