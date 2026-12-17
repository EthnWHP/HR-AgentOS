"""知识文档摄取。先做格式和规模预检，再提交可轮询的任务，模型等待期间不占用数据库连接。"""

import logging
import os
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from uuid import UUID

from fastapi import BackgroundTasks, UploadFile
from sqlalchemy import case, delete, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.concurrency import run_in_threadpool

from app.adapters.embeddings import BATCH_SIZE, active_model, embed_texts
from app.core.config import settings
from app.core.errors import AppError
from app.models.knowledge import Document, DocumentChunk, KnowledgeBase
from app.schemas.knowledge import DocumentRead, Match, Matches, UploadRead
from app.services.knowledge_text import MAX_FILE_BYTES, parse_document, validate_document_file

logger = logging.getLogger(__name__)


def original(doc: Document) -> Path:
    # 只信任服务端 UUID，绝不使用上传文件名或数据库路径来决定写入/删除目标。
    parent = settings.knowledge_dir / str(doc.owner_id)
    if parent.is_symlink():
        raise OSError("invalid document directory")
    return parent / str(doc.id)


def store_original(doc: Document, data: bytes):
    path = original(doc)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 独占创建并禁止跟随已有链接。重建索引时只复用同摘要的完整原件。
    if path.is_symlink():
        raise OSError("invalid document path")
    if path.exists():
        if sha256(path.read_bytes()).hexdigest() == doc.content_hash:
            return
        path.unlink()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)


def remove_originals(docs: Sequence[Document]):
    try:
        for doc in docs:
            original(doc).unlink(missing_ok=True)
    except OSError:
        raise AppError(
            503, "DOCUMENT_DELETE_FAILED", "原件清理失败，请检查存储权限后重试删除"
        ) from None


def stage_originals(docs: Sequence[Document], backups: list[Path]):
    # 本地同一目录的硬链接不复制文件内容。先保留所有原件，再开始逐个删除。
    for doc in docs:
        path = original(doc)
        if path.is_symlink():
            raise OSError("invalid document path")
        if path.is_file():
            backup = path.with_suffix(".deleting")
            backup.hardlink_to(path)
            backups.append(backup)
    remove_originals(docs)


def finish_deletion(backup: Path, restore: bool):
    path = backup.with_suffix("")
    if restore and not path.exists():
        backup.replace(path)
    else:
        backup.unlink(missing_ok=True)


async def commit_deletion(db: AsyncSession, docs: Sequence[Document]):
    await db.flush()
    backups: list[Path] = []
    committed = False
    try:
        await run_in_threadpool(stage_originals, docs, backups)
        await db.commit()
        committed = True
    except OSError:
        raise AppError(
            503, "DOCUMENT_DELETE_FAILED", "原件清理失败，请检查存储权限后重试删除"
        ) from None
    finally:
        for backup in backups:
            try:
                finish_deletion(backup, restore=not committed)
            except OSError:
                # 下次启动依据数据库的实际提交状态恢复或清除临时链接。
                logger.error("knowledge delete cleanup pending doc=%s", backup.stem)
                raise AppError(
                    503, "DOCUMENT_CLEANUP_PENDING", "原件清理未完成，请检查磁盘并重启服务"
                ) from None


async def mark_failed(db: AsyncSession, doc: Document, message: str):
    # 失效块不能参与检索。重传同一份文件时复用失败记录。
    await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))
    # 换模型时重建失败，保留已有完整原件，不能将它误当作这次失败的临时文件。
    if not (doc.file_path and doc.extracted_content and original(doc).is_file()):
        try:
            await run_in_threadpool(remove_originals, [doc])
            doc.file_path = None
        except AppError:
            message += "。原件清理失败，请检查存储权限后删除"
            doc.file_path = f"{doc.owner_id}/{doc.id}"
        doc.extracted_content = None
    doc.processing_error = message
    doc.processing_status = "failed"
    doc.chunk_count = 0


async def recover_interrupted(engine: AsyncEngine):
    """单进程工作台启动时，没有仍然存活的后台索引任务。"""
    async with AsyncSession(engine) as db:
        for backup in settings.knowledge_dir.glob("*/*.deleting"):
            if backup.parent.is_symlink() or backup.is_symlink():
                continue
            try:
                doc_id, owner = UUID(backup.stem), UUID(backup.parent.name)
            except ValueError:
                continue
            if backup != settings.knowledge_dir / str(owner) / f"{doc_id}.deleting":
                continue
            exists = await db.scalar(select(Document.id).filter_by(id=doc_id, owner_id=owner))
            finish_deletion(backup, restore=bool(exists))
        pending = await db.scalars(
            select(Document).filter_by(processing_status="processing").with_for_update()
        )
        for doc in pending:
            await mark_failed(db, doc, "服务重启中断了处理，请重新上传原文件")
        await db.commit()


async def build_index(
    engine: AsyncEngine, doc_id: UUID, model: str, data: bytes, text: str, chunks: list[str]
):
    try:
        vectors = []
        for start in range(0, len(chunks), BATCH_SIZE):
            # 删除不能撤回在途请求。在下一批发出之前检查当前任务是否仍有效。
            async with AsyncSession(engine) as check:
                if not await check.scalar(
                    select(Document.id).filter_by(id=doc_id, processing_status="processing")
                ):
                    return
            vectors.extend(await embed_texts(chunks[start : start + BATCH_SIZE], model))
        async with AsyncSession(engine) as db, db.begin():
            doc = await db.get(Document, doc_id, with_for_update=True)
            if not doc or doc.processing_status != "processing":
                return  # 上传者可能在等待模型时已经删除文档或整个库。
            await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc_id))
            # 全量原子替换，不提交半套分块。批量写入避免长文档构造大量 ORM 实例。
            for start in range(0, len(chunks), 100):
                await db.execute(
                    insert(DocumentChunk),
                    [
                        {
                            "document_id": doc.id,
                            "owner_id": doc.owner_id,
                            "knowledge_base_id": doc.knowledge_base_id,
                            "chunk_index": i,
                            "content": chunks[i],
                            "embedding": vectors[i],
                        }
                        for i in range(start, min(start + 100, len(chunks)))
                    ],
                )
            await run_in_threadpool(store_original, doc, data)
            doc.file_path = f"{doc.owner_id}/{doc.id}"
            doc.extracted_content = text
            doc.chunk_count = len(chunks)
            doc.processing_status = "completed"
    except Exception as exc:  # noqa: BLE001 - 请求已返回 202，错误必须能在文档详情中看到。
        logger.error("knowledge indexing failed doc=%s error=%s", doc_id, type(exc).__name__)
        message = exc.message if isinstance(exc, AppError) else "写入向量或原件失败，请稍后重新上传"
        async with AsyncSession(engine) as db, db.begin():
            doc = await db.get(Document, doc_id, with_for_update=True)
            if doc and doc.processing_status == "processing":
                await mark_failed(db, doc, message)


async def upload(
    db: AsyncSession, user_id: UUID, kb_id: UUID, file: UploadFile, tasks: BackgroundTasks
) -> UploadRead:
    scope = select(KnowledgeBase.id).filter_by(id=kb_id, owner_id=user_id)
    if not await db.scalar(scope):
        raise AppError(404, "BASE_NOT_FOUND", "请选择本人的知识库")
    await db.commit()
    name = PureWindowsPath(file.filename or "").name.strip()
    if not name or len(name) > 255 or not name.isprintable():
        raise AppError(422, "INVALID_FILE_NAME", "请检查文件名，最长 255 个字符")
    if file.size is not None and file.size > MAX_FILE_BYTES:
        raise AppError(413, "DOCUMENT_TOO_LARGE", "单个知识文档不能超过 50 MiB")
    data = await file.read(MAX_FILE_BYTES + 1)
    validate_document_file(name, data)
    digest = (await run_in_threadpool(sha256, data)).hexdigest()
    model = active_model()
    lookup = select(Document).filter_by(
        owner_id=user_id, knowledge_base_id=kb_id, content_hash=digest
    )
    # 快速命中跳过解析。未命中时在预检后加库行锁再查一次，避免并发重复计费。
    parsed = None
    for locked in (False, True):
        if locked and not await db.scalar(scope.with_for_update()):
            raise AppError(404, "BASE_NOT_FOUND", "知识库已删除")
        doc = await db.scalar(
            lookup.with_for_update().execution_options(populate_existing=True) if locked else lookup
        )
        if doc and (
            doc.processing_status == "processing"
            or (
                doc.processing_status == "completed"
                and doc.embedding_model == model
                and doc.file_path
                and original(doc).is_file()
                and not original(doc).is_symlink()
            )
        ):
            return UploadRead(**DocumentRead.model_validate(doc).model_dump(), reused=True)
        if not locked:
            await db.commit()
            parsed = await run_in_threadpool(parse_document, name, data)

    if not doc:
        doc = Document(owner_id=user_id, knowledge_base_id=kb_id, content_hash=digest)
        db.add(doc)
    doc.file_name = name
    doc.file_size = len(data)
    doc.processing_status = "processing"
    doc.processing_error = None
    doc.chunk_count = 0
    doc.embedding_model = model
    await db.flush()
    await db.refresh(doc)
    result = UploadRead(**DocumentRead.model_validate(doc).model_dump(), reused=False)
    await db.commit()
    tasks.add_task(build_index, db.bind, doc.id, model, data, *parsed)
    return result


async def search(db: AsyncSession, user_id: UUID, kb_id: UUID, question: str) -> Matches:
    """单库向量检索测试。先鉴权再调用模型，查询时再次过滤，以当前可见性为准。"""
    visible = (
        KnowledgeBase.id == kb_id,
        KnowledgeBase.is_searchable,
        or_(KnowledgeBase.owner_id == user_id, KnowledgeBase.is_public),
    )
    if not await db.scalar(select(KnowledgeBase.id).where(*visible)):
        raise AppError(404, "NOT_SEARCHABLE", "知识库不存在或未开放检索")
    model = active_model()
    indexed = select(Document.id).filter_by(knowledge_base_id=kb_id, processing_status="completed")
    if not await db.scalar(indexed.filter_by(embedding_model=model).limit(1)):
        if await db.scalar(indexed.limit(1)):
            raise AppError(409, "MODEL_CHANGED", "该库的向量模型已变更，请由所有者重新上传原文件")
        return Matches(items=[])
    await db.commit()
    (vector,) = await embed_texts([question], model)
    score = 1 - DocumentChunk.embedding.cosine_distance(vector)
    # SQL 中即隐去跨账号正文，序列化时再排除空字段。检索测试显示原始余弦相似度。
    rows = await db.execute(
        select(
            DocumentChunk.document_id,
            Document.file_name,
            DocumentChunk.chunk_index,
            score.label("score"),
            case((DocumentChunk.owner_id == user_id, DocumentChunk.content)).label("content"),
        )
        .select_from(DocumentChunk)
        .join(Document)
        .join(KnowledgeBase, Document.knowledge_base_id == KnowledgeBase.id)
        .where(
            *visible,
            Document.processing_status == "completed",
            Document.embedding_model == model,
            score >= 0.2,
        )
        .order_by(score.desc(), Document.id, DocumentChunk.chunk_index)
        .limit(5)
    )
    return Matches(items=[Match.model_validate(row) for row in rows.mappings()])
