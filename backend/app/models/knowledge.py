"""目录、原件元数据、带向量的分块及库级操作审计。"""

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.recruitment import OwnedRecord


class KnowledgeBase(OwnedRecord, Base):
    __tablename__ = "knowledge_bases"
    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_kb_owner_name"),
        UniqueConstraint("owner_id", "create_key", name="uq_kb_owner_create_key"),
        UniqueConstraint("id", "owner_id", name="uq_kb_id_owner"),
        Index("ix_kb_public_searchable", "is_public", "is_searchable"),
    )

    name: Mapped[str] = mapped_column(String(100))
    create_key: Mapped[UUID | None]
    is_public: Mapped[bool] = mapped_column(server_default="false")
    is_searchable: Mapped[bool] = mapped_column(server_default="true")


class Document(OwnedRecord, Base):
    __tablename__ = "documents"
    __table_args__ = (
        # 复合外键保证文档、分块与库的所有者始终相同。
        ForeignKeyConstraint(
            ["knowledge_base_id", "owner_id"],
            ["knowledge_bases.id", "knowledge_bases.owner_id"],
            name="fk_document_kb_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint("owner_id", "knowledge_base_id", "content_hash", name="uq_document_hash"),
        UniqueConstraint("id", "owner_id", "knowledge_base_id", name="uq_document_id_owner_kb"),
        CheckConstraint(
            "processing_status IN ('processing', 'completed', 'failed')", name="ck_document_status"
        ),
        CheckConstraint("file_size BETWEEN 1 AND 52428800", name="ck_document_file_size"),
        CheckConstraint("chunk_count BETWEEN 0 AND 5000", name="ck_document_chunk_count"),
        Index("ix_document_owner_created", "owner_id", text("created_at DESC")),
        Index("ix_document_kb", "knowledge_base_id"),
    )

    knowledge_base_id: Mapped[UUID]
    file_name: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str | None] = mapped_column(Text)
    file_size: Mapped[int]
    content_hash: Mapped[str] = mapped_column(String(64))
    extracted_content: Mapped[str | None] = mapped_column(Text)
    processing_status: Mapped[str] = mapped_column(String(16), server_default="processing")
    processing_error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int] = mapped_column(server_default="0")
    embedding_model: Mapped[str] = mapped_column(String(100))


class DocumentChunk(OwnedRecord, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "owner_id", "knowledge_base_id"],
            ["documents.id", "documents.owner_id", "documents.knowledge_base_id"],
            name="fk_chunk_document_owner_kb",
            ondelete="CASCADE",
        ),
        UniqueConstraint("document_id", "chunk_index", name="uq_chunk_document_index"),
        CheckConstraint("chunk_index BETWEEN 0 AND 4999", name="ck_chunk_index"),
        Index("ix_chunk_kb", "knowledge_base_id"),
        Index(
            "ix_chunk_embedding_cosine",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_chunk_content_trgm",
            "content",
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        ),
    )

    document_id: Mapped[UUID]
    knowledge_base_id: Mapped[UUID]
    chunk_index: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(1024))


class KnowledgeAudit(Base):
    __tablename__ = "knowledge_audits"
    __table_args__ = (
        Index("ix_kb_audit_kb_time", "knowledge_base_id", "created_at"),
        Index("ix_kb_audit_actor_time", "actor_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    # 保留已删除目录的标识，审计记录不随库级联删除。
    knowledge_base_id: Mapped[UUID]
    action: Mapped[str] = mapped_column(String(32))
    before: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
