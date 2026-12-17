"""本地面试排期、方案快照、逐字稿与分析记录。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "interviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "resume_evaluation_id",
            sa.Uuid(),
            sa.ForeignKey("resume_evaluations.id"),
            nullable=False,
        ),
        sa.Column("job_title", sa.String(200), nullable=False),
        sa.Column("job_source", sa.String(16), nullable=False),
        sa.Column("candidate_name", sa.String(200), nullable=False),
        sa.Column("plan_id", sa.Uuid()),
        sa.Column("plan_content", sa.Text()),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("filename", sa.Text()),
        sa.Column("transcript", sa.Text()),
        sa.Column("analysis_status", sa.String(24), nullable=False, server_default="not_started"),
        sa.Column("analysis_error", sa.Text()),
        sa.Column("run_id", sa.Uuid()),
        sa.Column("analysis_started_at", sa.DateTime(timezone=True)),
        sa.Column("evaluation", JSONB()),
        sa.Column("analysis_history", JSONB(), nullable=False, server_default="[]"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("start_at < end_at", name="ck_interview_period"),
        sa.CheckConstraint("job_source IN ('jd','resume')", name="ck_interview_job_source"),
        sa.CheckConstraint(
            "analysis_status IN ('not_started','transcript_ready','analyzing','completed','failed')",
            name="ck_interview_analysis_status",
        ),
    )
    op.create_index("ix_interview_owner_start", "interviews", ["owner_id", "start_at"])
    op.create_index(
        "ix_interview_candidate_start", "interviews", ["resume_evaluation_id", "start_at"]
    )


def downgrade():
    op.drop_table("interviews")
