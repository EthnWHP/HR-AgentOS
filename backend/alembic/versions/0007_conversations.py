"""会话和消息。存储有序消息与来源快照，删除会话不影响知识文档。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("create_key", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column("message_count", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint("source IN ('knowledge','workbench')", name="ck_conversation_source"),
        sa.CheckConstraint("status IN ('active','archived')", name="ck_conversation_status"),
        sa.CheckConstraint("message_count >= 0", name="ck_conversation_count"),
        sa.UniqueConstraint("owner_id", "create_key", name="uq_conversation_create_key"),
    )
    op.create_index(
        "ix_conversation_owner_updated", "conversations", ["owner_id", sa.text("updated_at DESC")]
    )
    op.create_index("ix_conversation_owner_source", "conversations", ["owner_id", "source"])
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("context", JSONB(), nullable=False),
        sa.Column("client_message_id", sa.Uuid()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("role IN ('user','assistant','system')", name="ck_message_role"),
        sa.CheckConstraint("seq > 0", name="ck_message_seq"),
        sa.UniqueConstraint("conversation_id", "seq", name="uq_message_seq"),
    )
    op.create_index(
        "uq_message_client_id",
        "messages",
        ["conversation_id", "client_message_id"],
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )


def downgrade():
    op.drop_table("messages")
    op.drop_table("conversations")
