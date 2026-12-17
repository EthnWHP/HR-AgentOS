"""制度问答的语义与词法检索。内部使用完整片段，输出来源必须经过 Candidate.source。"""

import logging
import re
from dataclasses import dataclass, replace
from math import isclose, isfinite
from uuid import UUID

from sqlalchemy import case, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.embeddings import active_model, embed_texts
from app.core.errors import AppError
from app.models.knowledge import Document, DocumentChunk, KnowledgeBase

logger = logging.getLogger(__name__)
MIN_SCORE = 0.2
PER_ROUTE = 10
MAX_RESULTS = 8


@dataclass
class Candidate:
    document_id: UUID
    knowledge_base_id: UUID
    owner_id: UUID
    file_name: str
    chunk_index: int
    text: str
    score: float

    @property
    def key(self) -> tuple[UUID, int]:
        return self.document_id, self.chunk_index

    def source(self, viewer_id: UUID) -> dict:
        result = {
            "file_name": self.file_name,
            "document_id": str(self.document_id),
            "chunk_index": self.chunk_index,
            "score": self.score,
        }
        if self.owner_id == viewer_id:
            result["text"] = self.text
        return result


def _visible(owner_id: UUID, kb_id: UUID | None):
    filters = [
        KnowledgeBase.is_searchable,
        or_(KnowledgeBase.owner_id == owner_id, KnowledgeBase.is_public),
    ]
    if kb_id is not None:
        filters.append(KnowledgeBase.id == kb_id)
    return filters


async def check_scope(db: AsyncSession, owner_id: UUID, kb_id: UUID | None) -> None:
    if kb_id is not None and not await db.scalar(
        select(KnowledgeBase.id).where(*_visible(owner_id, kb_id))
    ):
        raise AppError(404, "NOT_SEARCHABLE", "知识库不存在或未开放检索，请重新选择")


def _chunks(owner_id: UUID, kb_id: UUID | None):
    # 两路和最终复核共用同一范围。复合外键保证分块、文档、知识库的归属一致。
    return (
        select(
            DocumentChunk.document_id,
            DocumentChunk.knowledge_base_id,
            DocumentChunk.owner_id,
            Document.file_name,
            DocumentChunk.chunk_index,
            DocumentChunk.content.label("text"),
        )
        .select_from(DocumentChunk)
        .join(Document)
        .join(KnowledgeBase, Document.knowledge_base_id == KnowledgeBase.id)
        .where(
            *_visible(owner_id, kb_id),
            Document.processing_status == "completed",
            Document.embedding_model == active_model(),
        )
    )


async def _hits(engine: AsyncEngine, owner_id: UUID, kb_id: UUID | None, score) -> list[Candidate]:
    statement = (
        _chunks(owner_id, kb_id)
        .add_columns(score.label("score"))
        .order_by(score.desc(), Document.id, DocumentChunk.chunk_index)
        .limit(PER_ROUTE)
    )
    async with AsyncSession(engine) as db:
        rows = await db.execute(statement)
        return [Candidate(**row) for row in rows.mappings()]


async def _semantic(engine: AsyncEngine, owner_id: UUID, kb_id: UUID | None, query: str):
    # 等待向量模型期间不占用数据库连接。
    (vector,) = await embed_texts([query], active_model())
    return await _hits(engine, owner_id, kb_id, 1 - DocumentChunk.embedding.cosine_distance(vector))


def _terms(question: str, keywords: list[str]) -> list[str]:
    # 短中文术语在长分块中容易被全文相似度稀释，另算命中比例。
    combined = " ".join([question, *keywords[:6]]).casefold()
    clean = re.sub(
        r"为什么|是什么|有哪些|怎么样|怎么办|请问|需要|什么|哪些|多少|多久|如何|怎么|"
        r"是否|能否|可以|麻烦|告诉我|帮我|一下|由谁|[谁的和与及或吗呢]",
        " ",
        combined,
    )
    tokens = re.findall(r"[a-z0-9]{2,}|[\u3400-\u9fff]{2,}", clean)
    return list(dict.fromkeys(t for t in tokens if len(t) <= 64))[:12]


async def _lexical(
    engine: AsyncEngine, owner_id: UUID, kb_id: UUID | None, question: str, keywords: list[str]
):
    content = DocumentChunk.content
    score = func.similarity(content, question)
    terms = _terms(question, keywords)
    if terms:
        hits = sum(case((content.icontains(term, autoescape=True), 1), else_=0) for term in terms)
        score = func.greatest(score, hits / float(len(terms)))
    return await _hits(engine, owner_id, kb_id, score)


def _fuse(semantic: list[Candidate], lexical: list[Candidate]) -> list[Candidate]:
    merged: dict[tuple[UUID, int], Candidate] = {}
    for route, weight in ((semantic, 0.7), (lexical, 0.3)):
        route = [c for c in route if isfinite(c.score)]
        if not route:
            continue
        low, high = min(c.score for c in route), max(c.score for c in route)
        for candidate in route:
            # 单条或同分时保留原值。不能将噪声放大为满分，也不能把唯一依据归零。
            raw = candidate.score
            norm = raw if isclose(low, high) else round((raw - low) / (high - low), 10)
            if raw < MIN_SCORE or norm < MIN_SCORE:
                continue
            prior = merged.get(candidate.key)
            score = weight * norm + (prior.score if prior else 0)
            merged[candidate.key] = replace(candidate, score=score)
    return sorted(merged.values(), key=lambda c: (-c.score, c.key))[:MAX_RESULTS]


async def recheck(
    engine: AsyncEngine, owner_id: UUID, kb_id: UUID | None, candidates: list[Candidate]
) -> list[Candidate]:
    """剔除模型等待过程中删除、重建内容变化或撤销权限的块，保留原排序与分数。"""
    if not candidates:
        return []
    keys = tuple_(DocumentChunk.document_id, DocumentChunk.chunk_index)
    statement = _chunks(owner_id, kb_id).where(keys.in_([c.key for c in candidates]))
    async with AsyncSession(engine) as db:
        rows = await db.execute(statement)
        current = {(row.document_id, row.chunk_index): row for row in rows}
    return [
        c
        for c in candidates
        if (row := current.get(c.key)) is not None
        and row.owner_id == c.owner_id
        and row.knowledge_base_id == c.knowledge_base_id
        and row.file_name == c.file_name
        and row.text == c.text
    ]


async def retrieve(
    engine: AsyncEngine,
    owner_id: UUID,
    kb_id: UUID | None,
    question: str,
    query: str,
    keywords: list[str],
) -> list[Candidate]:
    async with AsyncSession(engine) as db:
        await check_scope(db, owner_id, kb_id)
        if not await db.scalar(_chunks(owner_id, kb_id).limit(1)):
            return []

    # 各路独立会话，SQL 失败不会污染另一路事务。仅记录异常类型或配置项名称。
    semantic = lexical = None
    try:
        semantic = await _semantic(engine, owner_id, kb_id, query.strip() or question)
    except Exception as exc:  # noqa: BLE001 - 允许词法单路降级。
        reason = type(exc).__name__
        if isinstance(exc, AppError) and exc.code in {"EMBEDDING_NOT_CONFIGURED", "EMBEDDING_AUTH"}:
            reason = f"{exc.code} 请检查 EMBEDDING_API_KEY"
        logger.warning("knowledge semantic search failed error=%s", reason)
    try:
        lexical = await _lexical(engine, owner_id, kb_id, question, keywords)
    except Exception as exc:  # noqa: BLE001 - 允许向量单路降级。
        logger.warning("knowledge lexical search failed error=%s", type(exc).__name__)
    if semantic is None and lexical is None:
        raise AppError(503, "RETRIEVAL_FAILED", "知识库检索暂时不可用，请稍后重试")
    return await recheck(engine, owner_id, kb_id, _fuse(semantic or [], lexical or []))
