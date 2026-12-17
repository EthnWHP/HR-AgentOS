"""会话行锁保护确认与消息序号。模型推理期间只保留 processing 占位，不持有行锁。"""

from uuid import UUID, uuid4

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import cards, graph, jobs
from app.agent.checkpoint import checkpoint
from app.core.errors import AppError
from app.models.conversation import ConfirmationReceipt, Conversation, Message
from app.services.conversations import (
    DEFAULT_TITLE,
    HISTORY_CHARS,
    HISTORY_LIMIT,
    MESSAGE_CHARS,
    owned,
)


def config(thread):
    return {"configurable": {"thread_id": str(thread)}}


async def snapshot(db, thread):
    async with checkpoint(db.bind) as saver:
        return await graph.build(saver).aget_state(config(thread))


def active(state):
    return state.values.get("card") if "confirm" in state.next and state.interrupts else None


def workbench(row):
    if row.source != "workbench" or row.status != "active":
        raise AppError(409, "INVALID_CONVERSATION", "请选择智能助手会话")


async def idle(db, row):
    if row.message_count and await db.scalar(
        select(Message.id).where(
            Message.conversation_id == row.id,
            Message.seq == row.message_count,
            Message.context["status"].as_string() == "processing",
        )
    ):
        raise AppError(409, "TURN_IN_PROGRESS", "上一轮仍在处理中，请稍后刷新")


async def received(db, owner, thread, digest):
    return await db.get(ConfirmationReceipt, (owner, thread, digest)) is not None


def duplicate():
    return AppError(409, "CONFIRMATION_DUPLICATE", "该确认已处理，请刷新查看结果")


async def current(db, row, digest):
    if await received(db, row.owner_id, row.id, digest):
        raise duplicate()
    await idle(db, row)
    state = await snapshot(db, row.id)
    card = active(state)
    if card and card["digest"] == digest:
        return card
    if digest in state.values.get("abandoned", []):
        raise AppError(409, "CONFIRMATION_ABANDONED", "该确认已失效，请刷新后重新发起")
    raise AppError(409, "CONFIRMATION_MISSING", "该确认已失效，请刷新")


def response(thread, card):
    if not card:
        return {"thread_id": str(thread), "card": None, "values": {}, "missing_fields": []}
    return {
        "thread_id": str(thread),
        "card": cards.public(card),
        "values": card["values"],
        "missing_fields": card["missing_fields"],
    }


async def pending(db: AsyncSession, owner: UUID, thread: UUID):
    row = await db.get(Conversation, thread)
    if not row:
        return response(thread, None)
    if row.owner_id != owner:
        raise AppError(404, "CONVERSATION_NOT_FOUND", "会话不存在或无权访问")
    if row.source != "workbench":
        return response(thread, None)
    card = active(await snapshot(db, thread))
    if card and await received(db, owner, thread, card["digest"]):
        card = None
    return response(thread, card)


async def draft(db, owner, thread, digest, changes):
    row = await owned(db, owner, thread, lock=True)
    workbench(row)
    card = await current(db, row, digest)
    revised = cards.merge(card, changes)
    if revised != card:
        turn = graph.Turn(owner, thread, uuid4(), "", [], [], digest=digest, values=changes)
        async with checkpoint(db.bind) as saver:
            await graph.build(saver).ainvoke(
                Command(resume="draft"), config(thread), context=turn, durability="sync"
            )
    await db.commit()
    return response(thread, revised)


async def memory(db, thread):
    # 仅保留最近 15 条内可用的文本。带引用的历史回答不再向通用模型转发。
    rows = (
        await db.execute(
            select(Message.role, Message.content, Message.context)
            .where(Message.conversation_id == thread)
            .order_by(Message.seq.desc())
            .limit(HISTORY_LIMIT)
        )
    ).all()
    history = []
    remaining = HISTORY_CHARS
    for role, content, context in rows:
        if not remaining:
            break
        if (
            not content.strip()
            or context.get("status") != "complete"
            or context.get("sources")
            or context.get("intent") == "email"
            or "@" in content
        ):
            continue
        text = content[:MESSAGE_CHARS][-remaining:]
        history.append({"role": role, "content": text})
        remaining -= len(text)
    prior_knowledge = bool(rows and rows[0].context.get("intent") == "knowledge")
    return history[::-1], prior_knowledge


async def begin(
    db, owner, thread, message, *, digest=None, changes=None, file=None, send_email=False
):
    if thread is None:
        row = Conversation(
            id=uuid4(),
            owner_id=owner,
            source="workbench",
            create_key=uuid4(),
            title=DEFAULT_TITLE,
            message_count=0,
        )
        db.add(row)
        await db.flush()
        thread = row.id
    else:
        row = await owned(db, owner, thread, lock=True)
        workbench(row)
    mid = uuid4()
    turn = graph.Turn(owner, thread, mid, message, [], [], file=file)
    if digest is not None:
        card = await current(db, row, digest)
        if send_email != (card["type"] == "email"):
            raise AppError(422, "WRONG_CONFIRMATION_ACTION", "请使用这张确认卡对应的提交操作")
        merged = cards.merge(card, changes, submit=True, file=file)
        turn.values = await graph.validate(db, owner, card, merged["values"], file)
        turn.digest = digest
        turn.intent = card["type"]
        message = "确认并发送邮件" if send_email else "确认：" + card["title"]
        claim = await db.scalar(
            insert(ConfirmationReceipt)
            .values(user_id=owner, conversation_id=thread, card_digest=digest)
            .on_conflict_do_nothing()
            .returning(ConfirmationReceipt.card_digest)
        )
        if not claim:
            raise duplicate()
        start = Command(resume="send_email" if send_email else "execute")
    else:
        await idle(db, row)
        state = await snapshot(db, thread)
        card = active(state)
        if card and not await received(db, owner, thread, card["digest"]):
            turn.pending = card["type"]
            if turn.pending == "jd":
                turn.values = jobs.supplement(message, card)
                turn.digest = card["digest"]
            start = Command(resume="chat")
        else:
            start = {"card": None}
    turn.history, turn.prior_knowledge = await memory(db, thread)
    # 部分成功的保存也可以在下轮被准确定位。
    groups = await db.scalars(
        select(Message.context["artifacts"])
        .where(
            Message.conversation_id == thread,
            Message.role == "assistant",
            Message.context.has_key("artifacts"),
        )
        .order_by(Message.seq.desc())
        .limit(50)
    )
    turn.recent = [a for group in reversed(groups.all()) for a in group][-50:]
    count = row.message_count
    if not count and row.title == DEFAULT_TITLE:
        row.title = " ".join(message.split())[:40]
    db.add_all(
        [
            Message(
                conversation_id=thread,
                seq=count + 1,
                role="user",
                content=message,
                context={"status": "complete"},
            ),
            Message(
                id=mid,
                conversation_id=thread,
                seq=count + 2,
                role="assistant",
                content="",
                context={"status": "processing"},
            ),
        ]
    )
    row.message_count += 2
    await db.commit()
    return turn, start
