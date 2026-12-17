"""知识库、文档、分块向量与库级审计。vector 和 pg_trgm 已由 0001 安装。"""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def owned_columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def upgrade():
    op.create_table(
        "knowledge_bases",
        *owned_columns(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("create_key", sa.Uuid()),
        sa.Column("is_public", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_searchable", sa.Boolean(), server_default="true", nullable=False),
        sa.UniqueConstraint("owner_id", "name", name="uq_kb_owner_name"),
        sa.UniqueConstraint("owner_id", "create_key", name="uq_kb_owner_create_key"),
        sa.UniqueConstraint("id", "owner_id", name="uq_kb_id_owner"),
    )
    op.create_index("ix_kb_public_searchable", "knowledge_bases", ["is_public", "is_searchable"])
    op.create_table(
        "documents",
        *owned_columns(),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_path", sa.Text()),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("extracted_content", sa.Text()),
        sa.Column("processing_status", sa.String(16), server_default="processing", nullable=False),
        sa.Column("processing_error", sa.Text()),
        sa.Column("chunk_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("embedding_model", sa.String(100), nullable=False),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id", "owner_id"],
            ["knowledge_bases.id", "knowledge_bases.owner_id"],
            name="fk_document_kb_owner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "owner_id", "knowledge_base_id", "content_hash", name="uq_document_hash"
        ),
        sa.UniqueConstraint("id", "owner_id", "knowledge_base_id", name="uq_document_id_owner_kb"),
        sa.CheckConstraint(
            "processing_status IN ('processing', 'completed', 'failed')", name="ck_document_status"
        ),
        sa.CheckConstraint("file_size BETWEEN 1 AND 52428800", name="ck_document_file_size"),
        sa.CheckConstraint("chunk_count BETWEEN 0 AND 5000", name="ck_document_chunk_count"),
    )
    op.create_index(
        "ix_document_owner_created", "documents", ["owner_id", sa.text("created_at DESC")]
    )
    op.create_index("ix_document_kb", "documents", ["knowledge_base_id"])
    op.create_table(
        "document_chunks",
        *owned_columns(),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id", "owner_id", "knowledge_base_id"],
            ["documents.id", "documents.owner_id", "documents.knowledge_base_id"],
            name="fk_chunk_document_owner_kb",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_chunk_document_index"),
        sa.CheckConstraint("chunk_index BETWEEN 0 AND 4999", name="ck_chunk_index"),
    )
    op.create_index("ix_chunk_kb", "document_chunks", ["knowledge_base_id"])
    op.create_index(
        "ix_chunk_embedding_cosine",
        "document_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_chunk_content_trgm",
        "document_chunks",
        ["content"],
        postgresql_using="gin",
        postgresql_ops={"content": "gin_trgm_ops"},
    )
    op.create_table(
        "knowledge_audits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("before", JSONB(none_as_null=True)),
        sa.Column("after", JSONB(none_as_null=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_kb_audit_kb_time", "knowledge_audits", ["knowledge_base_id", "created_at"])
    op.create_index("ix_kb_audit_actor_time", "knowledge_audits", ["actor_id", "created_at"])


def downgrade():
    op.drop_table("knowledge_audits")
    op.drop_table("document_chunks")
    op.drop_table("documents")
    op.drop_table("knowledge_bases")
