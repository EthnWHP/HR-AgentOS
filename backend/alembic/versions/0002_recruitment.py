"""招聘专页的岗位、标准和幂等记录。"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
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
        "job_descriptions",
        *owned_columns(),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("location", sa.String(200)),
        sa.Column("salary", sa.String(200)),
        sa.Column("experience", sa.String(200)),
        sa.Column("education", sa.String(200)),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_jd_status"),
    )
    op.create_index(
        "ix_jd_owner_status_updated",
        "job_descriptions",
        ["owner_id", "status", sa.text("updated_at DESC")],
    )
    op.create_table(
        "scoring_criteria",
        *owned_columns(),
        sa.Column(
            "job_description_id", sa.Uuid(), sa.ForeignKey("job_descriptions.id"), nullable=False
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.CheckConstraint("status IN ('draft', 'active', 'archived')", name="ck_criteria_status"),
        # PostgreSQL 可反向扫描此唯一索引以取最新版本。
        sa.UniqueConstraint("job_description_id", "version", name="uq_criteria_job_version"),
    )
    op.create_index(
        "uq_criteria_active",
        "scoring_criteria",
        ["job_description_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "idempotency_keys",
        *owned_columns(),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("key", sa.Uuid(), nullable=False),
        sa.Column("resource_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("owner_id", "scope", "key", name="uq_save_key"),
    )


def downgrade():
    op.drop_table("idempotency_keys")
    op.drop_table("scoring_criteria")
    op.drop_table("job_descriptions")
