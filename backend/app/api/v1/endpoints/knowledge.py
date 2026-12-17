"""M07。本人管理知识库和文档，公开标记只影响检索范围。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Header, Query, Response, UploadFile
from pydantic import UUID4
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer, load_only

from app.adapters.embeddings import active_model
from app.core.auth import Db, current_user
from app.core.config import settings
from app.core.errors import AppError
from app.models.identity import User
from app.models.knowledge import Document, DocumentChunk, KnowledgeAudit, KnowledgeBase
from app.schemas.knowledge import (
    BaseCreate,
    BasePage,
    BaseRead,
    BaseUpdate,
    ChunkRead,
    DocumentRead,
    Matches,
    Page,
    Search,
    UploadRead,
)
from app.services import knowledge

router = APIRouter(tags=["文档与知识库"])
HR = Annotated[User, Depends(current_user)]
PageNumber = Annotated[int, Query(ge=1, le=2_147_483_647)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def flags(kb: KnowledgeBase):
    return {"name": kb.name, "is_public": kb.is_public, "is_searchable": kb.is_searchable}


def summary(kb: KnowledgeBase, user: User, count: int):
    owner = kb.owner_id == user.id
    return BaseRead(
        id=kb.id,
        **flags(kb),
        is_owner=owner,
        can_manage=owner,
        document_count=count,
        created_at=kb.created_at,
        updated_at=kb.updated_at,
    )


def document_count(kb_id):
    return select(func.count(Document.id)).where(Document.knowledge_base_id == kb_id)


@router.get("/knowledge-bases")
async def list_bases(
    db: Db,
    user: HR,
    page: PageNumber = 1,
    size: PageSize = 20,
    search: Annotated[str, Query(max_length=100, pattern=r"^[^\x00]*$")] = "",
) -> BasePage:
    query = select(KnowledgeBase).where(
        or_(
            KnowledgeBase.owner_id == user.id,
            and_(KnowledgeBase.is_public, KnowledgeBase.is_searchable),
        )
    )
    if search.strip():
        query = query.where(KnowledgeBase.name.icontains(search.strip(), autoescape=True))
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.execute(
        query.add_columns(document_count(KnowledgeBase.id).scalar_subquery())
        .order_by(KnowledgeBase.created_at.desc(), KnowledgeBase.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return BasePage(
        items=[summary(kb, user, n) for kb, n in rows],
        total=total,
        page=page,
        size=size,
        embedding_model=active_model(),
        chat_model=settings.knowledge_model if settings.knowledge_mode == "live" else "demo",
    )


def name_taken():
    return AppError(409, "BASE_NAME_EXISTS", "该账号已存在同名知识库，请更换名称")


@router.post("/knowledge-bases", status_code=201)
async def create_base(
    db: Db,
    user: HR,
    data: BaseCreate,
    response: Response,
    key: Annotated[UUID4, Header(alias="Idempotency-Key")],
) -> BaseRead:
    owner_id = user.id
    kb = KnowledgeBase(owner_id=owner_id, create_key=key, **data.model_dump())
    db.add(kb)
    try:
        await db.flush()
        db.add(
            KnowledgeAudit(
                actor_id=owner_id, knowledge_base_id=kb.id, action="create", after=flags(kb)
            )
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        kb = await db.scalar(select(KnowledgeBase).filter_by(owner_id=owner_id, create_key=key))
        if not kb:
            raise name_taken() from None
        await db.refresh(user)
        response.status_code = 200
        return summary(kb, user, await db.scalar(document_count(kb.id)))
    return summary(kb, user, 0)


async def managed(db: Db, user: User, kb_id: UUID):
    target = select(KnowledgeBase).filter_by(id=kb_id, owner_id=user.id)
    kb = await db.scalar(target.with_for_update())
    if not kb:
        raise AppError(404, "BASE_NOT_FOUND", "知识库不存在或无权操作")
    return kb


@router.put("/knowledge-bases/{kb_id}")
async def update_base(kb_id: UUID, data: BaseUpdate, db: Db, user: HR) -> BaseRead:
    kb = await managed(db, user, kb_id)
    before = flags(kb)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(kb, field, value)
    if before != flags(kb):
        db.add(
            KnowledgeAudit(
                actor_id=user.id,
                knowledge_base_id=kb.id,
                action="update",
                before=before,
                after=flags(kb),
            )
        )
    try:
        await db.flush()
        await db.refresh(kb)
        result = summary(kb, user, await db.scalar(document_count(kb.id)))
        await db.commit()
    except IntegrityError:
        raise name_taken() from None
    return result


@router.delete("/knowledge-bases/{kb_id}", status_code=204)
async def delete_base(kb_id: UUID, db: Db, user: HR):
    kb = await managed(db, user, kb_id)
    # 删除原件只需文档和所有者的 UUID。
    docs = (
        await db.scalars(
            select(Document)
            .filter_by(knowledge_base_id=kb.id)
            .options(load_only(Document.id, Document.owner_id))
            .with_for_update()
        )
    ).all()
    db.add(
        KnowledgeAudit(actor_id=user.id, knowledge_base_id=kb.id, action="delete", before=flags(kb))
    )
    await db.delete(kb)
    await knowledge.commit_deletion(db, docs)


@router.post("/documents/upload", status_code=202)
async def upload_document(
    db: Db,
    user: HR,
    tasks: BackgroundTasks,
    response: Response,
    knowledge_base_id: Annotated[UUID, Form()],
    file: UploadFile,
) -> UploadRead:
    row = await knowledge.upload(db, user.id, knowledge_base_id, file, tasks)
    if row.reused:
        response.status_code = 200
    return row


@router.get("/documents")
async def list_documents(
    db: Db,
    user: HR,
    knowledge_base_id: UUID | None = None,
    page: PageNumber = 1,
    size: PageSize = 20,
) -> Page[DocumentRead]:
    query = select(Document).filter_by(owner_id=user.id)
    if knowledge_base_id:
        query = query.filter_by(knowledge_base_id=knowledge_base_id)
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    docs = await db.scalars(
        query.options(defer(Document.extracted_content))
        .order_by(Document.created_at.desc(), Document.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return Page[DocumentRead](page=page, size=size, total=total, items=docs.all())


async def owned_document(db: Db, uid: UUID, doc_id: UUID, lock: bool = False):
    query = (
        select(Document)
        .filter_by(id=doc_id, owner_id=uid)
        .options(defer(Document.extracted_content))
    )
    doc = await db.scalar(query.with_for_update() if lock else query)
    if not doc:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "文档不存在或无权访问")
    return doc


@router.get("/documents/{doc_id}")
async def get_document(doc_id: UUID, db: Db, user: HR) -> DocumentRead:
    return DocumentRead.model_validate(await owned_document(db, user.id, doc_id))


@router.get("/documents/{doc_id}/chunks")
async def chunks(
    doc_id: UUID, db: Db, user: HR, page: PageNumber = 1, size: PageSize = 20
) -> Page[ChunkRead]:
    doc = await owned_document(db, user.id, doc_id)
    if doc.processing_status != "completed":
        raise AppError(409, "DOCUMENT_NOT_READY", "请在文档处理完成后预览")
    rows = await db.execute(
        select(DocumentChunk.chunk_index, DocumentChunk.content)
        .join(Document)
        .where(
            Document.id == doc.id,
            Document.owner_id == user.id,
            Document.processing_status == "completed",
        )
        .order_by(DocumentChunk.chunk_index)
        .offset((page - 1) * size)
        .limit(size)
    )
    return Page[ChunkRead](page=page, size=size, total=doc.chunk_count, items=rows.mappings().all())


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(doc_id: UUID, db: Db, user: HR):
    doc = await owned_document(db, user.id, doc_id, lock=True)
    await db.delete(doc)
    await knowledge.commit_deletion(db, [doc])


@router.post("/knowledge-bases/{kb_id}/search", response_model_exclude_none=True)
async def search(kb_id: UUID, data: Search, db: Db, user: HR) -> Matches:
    return await knowledge.search(db, user.id, kb_id, data.question)
