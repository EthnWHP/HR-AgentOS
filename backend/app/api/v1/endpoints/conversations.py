"""本人会话与问答历史。所有权来自登录凭据，客户端不能提交消息角色或来源快照。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import UUID4
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.agent.checkpoint import clear_thread
from app.agent.threads import idle
from app.core.auth import Db, current_user
from app.core.errors import AppError
from app.models.conversation import Conversation, Message
from app.models.identity import User
from app.schemas.conversation import ConversationCreate, ConversationRead, MessageRead, Source
from app.schemas.knowledge import Page
from app.services.conversations import DEFAULT_TITLE, owned

router = APIRouter(prefix="/conversations", tags=["会话与历史"])
HR = Annotated[User, Depends(current_user)]
PageNumber = Annotated[int, Query(ge=1, le=2_147_483_647)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.post("", status_code=201)
async def create_conversation(
    db: Db,
    user: HR,
    data: ConversationCreate,
    response: Response,
    key: Annotated[UUID4, Header(alias="Idempotency-Key")],
) -> ConversationRead:
    conversation = await db.scalar(
        insert(Conversation)
        .values(
            owner_id=user.id, source=data.source, title=data.title or DEFAULT_TITLE, create_key=key
        )
        .on_conflict_do_nothing(constraint="uq_conversation_create_key")
        .returning(Conversation)
    )
    if not conversation:
        conversation = await db.scalar(
            select(Conversation).filter_by(owner_id=user.id, create_key=key)
        )
        if not conversation:
            raise AppError(409, "CONVERSATION_CHANGED", "会话已删除，请重新创建")
        response.status_code = 200
    result = ConversationRead.model_validate(conversation)
    await db.commit()
    return result


@router.get("")
async def list_conversations(
    db: Db,
    user: HR,
    source: Source | None = None,
    kb_id: UUID | None = None,
    page: PageNumber = 1,
    size: PageSize = 20,
) -> Page[ConversationRead]:
    query = select(Conversation).filter_by(owner_id=user.id)
    if source:
        query = query.filter_by(source=source)
    if kb_id:
        # 指定库提问和全库检索命中该库都应可找到，EXISTS 不会重复同一会话。
        matches = select(Message.id).where(
            Message.conversation_id == Conversation.id,
            or_(
                Message.context["knowledge_base_id"].as_string() == str(kb_id),
                Message.context["source_kb_ids"].contains([str(kb_id)]),
            ),
        )
        query = query.where(Conversation.source == "knowledge", matches.exists())
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    rows = await db.scalars(
        query.order_by(Conversation.updated_at.desc(), Conversation.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return Page[ConversationRead](items=rows.all(), page=page, size=size, total=total)


@router.get("/{conversation_id}")
async def read_conversation(conversation_id: UUID, db: Db, user: HR) -> ConversationRead:
    return ConversationRead.model_validate(await owned(db, user.id, conversation_id))


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: UUID, db: Db, user: HR):
    row = await owned(db, user.id, conversation_id, lock=True)
    if row.source == "workbench":
        await idle(db, row)
        await clear_thread(db, row.id)
    await db.delete(row)
    await db.commit()


@router.get("/{conversation_id}/messages", response_model_exclude_unset=True)
async def list_messages(
    conversation_id: UUID,
    db: Db,
    user: HR,
    page: PageNumber = 1,
    size: PageSize = 20,
    after_seq: Annotated[int | None, Query(ge=0, le=2_147_483_647)] = None,
) -> Page[MessageRead]:
    conversation = await owned(db, user.id, conversation_id)
    total = conversation.message_count
    # 每轮固定两个连续序号。默认从最新一页开始，页内按对话顺序展示。
    if after_seq is None:
        end = max(0, total - (page - 1) * size)
        start = max(0, end - size)
    else:
        start = min(total, after_seq)
        end = min(total, start + size)
    rows = await db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.seq > start, Message.seq <= end)
        .order_by(Message.seq)
    )
    return Page[MessageRead](items=rows.all(), page=page, size=size, total=total)
