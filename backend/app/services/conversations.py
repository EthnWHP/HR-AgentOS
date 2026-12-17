"""知识问答的会话归属、上下文和持久化。数据库锁只在短事务内持有。"""

from uuid import UUID, uuid4

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError
from app.models.conversation import Conversation, Message
from app.models.knowledge import Document, KnowledgeBase
from app.schemas.conversation import MessageContext

DEFAULT_TITLE = "新对话"
HISTORY_LIMIT = 12 + 3
MESSAGE_CHARS = 900
HISTORY_CHARS = 6_000


async def owned(
    db: AsyncSession, owner_id: UUID, conversation_id: UUID, *, lock: bool = False
) -> Conversation:
    query = select(Conversation).filter_by(id=conversation_id, owner_id=owner_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    conversation = await db.scalar(query)
    if not conversation:
        raise AppError(404, "CONVERSATION_NOT_FOUND", "会话不存在或无权访问")
    return conversation


async def _history(
    db: AsyncSession, owner_id: UUID, conversation_id: UUID, kb_id: UUID | None
) -> list[dict[str, str]]:
    # 只取同一检索范围且有完整答复的问答对，失败、空回答和部分回答的提问也不进入模型。
    question = aliased(Message)
    turns = await db.execute(
        select(question.content, Message.content, Message.context["sources"])
        .select_from(Message)
        .join(
            question,
            and_(
                question.conversation_id == Message.conversation_id,
                question.seq == Message.seq - 1,
                question.role == "user",
            ),
        )
        .where(
            Message.conversation_id == conversation_id,
            Message.role == "assistant",
            Message.context["status"].as_string() == "complete",
            Message.context["knowledge_base_id"].as_string() == (str(kb_id) if kb_id else None),
        )
        .order_by(Message.seq.desc())
        .limit((HISTORY_LIMIT + 1) // 2)
    )
    # 历史来源快照可供本人复查。送入改写模型前再核验，剔除涉及已删除、停用或他人资料的答复。
    rows = turns.all()
    cited = {UUID(ref["document_id"]) for _, _, refs in rows for ref in refs or []}
    available = set()
    if cited:
        available = set(
            await db.scalars(
                select(Document.id)
                .join(KnowledgeBase)
                .where(
                    Document.id.in_(cited),
                    Document.owner_id == owner_id,
                    Document.processing_status == "completed",
                    KnowledgeBase.is_searchable,
                )
            )
        )
    recent = []
    remaining = HISTORY_CHARS
    for prompt, answer, sources in rows:
        if any(UUID(source["document_id"]) not in available for source in sources or []):
            answer = ""
        for role, content in (("assistant", answer), ("user", prompt)):
            if not content.strip():
                continue
            text = content[:MESSAGE_CHARS][-remaining:]
            recent.append({"role": role, "content": text})
            remaining -= len(text)
            if not remaining or len(recent) == HISTORY_LIMIT:
                return recent[::-1]
    return recent[::-1]


async def begin_turn(
    db: AsyncSession, owner_id: UUID, conversation_id: UUID, kb_id: UUID | None, question: str
) -> tuple[UUID, list[dict[str, str]]]:
    conversation = await owned(db, owner_id, conversation_id, lock=True)
    if conversation.source != "knowledge" or conversation.status != "active":
        raise AppError(409, "INVALID_CONVERSATION", "请选择有效的制度问答会话")
    count = conversation.message_count
    if count and await db.scalar(
        select(Message.id).where(
            Message.conversation_id == conversation_id,
            Message.seq == count,
            Message.context["status"].as_string() == "processing",
        )
    ):
        raise AppError(409, "TURN_IN_PROGRESS", "上一次回答仍在生成，请稍候再试")
    history = await _history(db, owner_id, conversation_id, kb_id) if count else []
    if not count and conversation.title == DEFAULT_TITLE:
        conversation.title = " ".join(question.split())[:40]
    base = str(kb_id) if kb_id else None
    message_id = uuid4()
    db.add_all(
        [
            Message(
                conversation_id=conversation_id,
                seq=count + 1,
                role="user",
                content=question,
                context={"knowledge_base_id": base, "status": "complete"},
            ),
            Message(
                id=message_id,
                conversation_id=conversation_id,
                seq=count + 2,
                role="assistant",
                content="",
                context={"knowledge_base_id": base, "status": "processing"},
            ),
        ]
    )
    conversation.message_count += 2
    await db.commit()
    return message_id, history


async def finish_turn(
    engine: AsyncEngine, owner_id: UUID, message_id: UUID, content: str, context: dict
) -> None:
    """流开始后使用独立短事务，只能把该用户的处理中消息更新为一次终态。"""
    terminal = MessageContext.model_validate(context)
    if terminal.status == "processing":
        raise AppError(409, "INVALID_TURN_STATUS", "回答尚未结束")
    # 选库值取自 begin_turn，命中库列表仅供历史筛选，不能混入对外来源字段。
    fields = terminal.model_dump(
        mode="json", exclude_unset=True, exclude_none=True, exclude={"knowledge_base_id"}
    )
    if ids := context.get("source_kb_ids"):
        fields["source_kb_ids"] = [str(UUID(str(k))) for k in ids]
    async with AsyncSession(engine) as db, db.begin():
        updated = await db.scalar(
            update(Message)
            .where(
                Message.id == message_id,
                Message.role == "assistant",
                Message.context["status"].as_string() == "processing",
                Message.conversation_id.in_(select(Conversation.id).filter_by(owner_id=owner_id)),
            )
            .values(content=content, context=Message.context.concat(fields))
            .returning(Message.id)
        )
        if not updated:
            raise AppError(409, "TURN_CLOSED", "会话已删除或本轮回答已结束")


async def recover_interrupted(engine: AsyncEngine) -> None:
    """单进程启动时将上次服务退出时未完成的占位标记为中断。"""
    async with AsyncSession(engine) as db, db.begin():
        await db.execute(
            update(Message)
            .where(
                Message.role == "assistant",
                Message.context["status"].as_string() == "processing",
            )
            .values(
                context=Message.context.concat(
                    {"status": "interrupted", "error": "服务重启导致回答中断，请重新提问"}
                )
            )
        )
