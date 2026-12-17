"""简历评价、原件与按评价关联的面试方案。"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def owned_columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def upgrade():
    op.create_table(
        "resume_evaluations",
        *owned_columns(),
        sa.Column("job_description_id", sa.Uuid(), nullable=False),
        sa.Column("job_title", sa.String(200), nullable=False),
        sa.Column("jd_content", sa.Text(), nullable=False),
        sa.Column("criteria_id", sa.Uuid()),
        sa.Column("criteria_version", sa.Integer()),
        sa.Column("criteria_content", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("file_bytes", sa.LargeBinary()),
        sa.Column("resume_text", sa.Text(), nullable=False),
        sa.Column("candidate_name", sa.Text(), nullable=False),
        sa.Column("candidate_position", sa.Text(), nullable=False),
        sa.Column("education", sa.Text(), nullable=False),
        sa.Column("school", sa.Text(), nullable=False),
        sa.Column("work_years", sa.Float()),
        sa.Column("metrics", postgresql.JSONB(), nullable=False),
        sa.Column("model_score", sa.Float(), nullable=False),
        sa.Column("total_score", sa.Float(), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.CheckConstraint(
            "status IN ('pending', 'interview', 'rejected')", name="ck_evaluation_status"
        ),
        sa.CheckConstraint("total_score BETWEEN 0 AND 100", name="ck_evaluation_score"),
        sa.CheckConstraint("mode IN ('demo', 'live')", name="ck_evaluation_mode"),
        sa.CheckConstraint(
            "octet_length(file_bytes) BETWEEN 1 AND 10485760", name="ck_evaluation_file_size"
        ),
    )
    op.create_index(
        "ix_evaluation_owner_status_date",
        "resume_evaluations",
        ["owner_id", "status", sa.text("created_at DESC")],
    )
    op.create_index("ix_evaluation_job", "resume_evaluations", ["job_description_id"])
    op.create_table(
        "interview_plans",
        *owned_columns(),
        sa.Column(
            "resume_evaluation_id",
            sa.Uuid(),
            sa.ForeignKey("resume_evaluations.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("question_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("question_count >= 15", name="ck_plan_question_count"),
    )


def downgrade():
    op.drop_table("interview_plans")
    op.drop_table("resume_evaluations")
