"""工作台图。图只记住可恢复的业务字段，文件、登录信息和模型连接属于请求。"""

from dataclasses import dataclass, field
from typing import TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app.agent import cards, email_skill, jobs, resources, routing, training
from app.core.errors import AppError
from app.services import knowledge_qa

WRITES = {"jd", "edit_jd", "edit_criteria", "delete", "resume", "interview", "exam", "email"}


@dataclass
class Turn:
    owner: UUID
    thread: UUID
    message_id: UUID
    text: str
    history: list[dict]
    recent: list[dict]
    db: AsyncSession | None = None
    file: UploadFile | None = None
    values: dict = field(default_factory=dict)
    digest: str = ""
    intent: str = ""
    abandoned: bool = False
    new_card: bool = False
    prior_knowledge: bool = False
    pending: str | None = None


class State(TypedDict, total=False):
    card: dict | None
    abandoned: list[str]
    intent: str
    destination: str
    references: list[dict]


def service(intent):
    return training if intent in ("resume", "interview", "exam") else resources


async def validate(db, owner, card, values, file):
    if card["type"] == "email":
        return email_skill.validate(owner, values, card["_private"].get("sender"))
    if card["type"] == "jd":
        return jobs.validate(values)
    return await service(card["type"]).validate(db, owner, card, values, file)


async def classify(turn: Turn, send):
    pending = turn.pending
    send(("progress", {"node": "route", "step": "识别需求", "status": "running"}))
    intent, new = await routing.route(turn.text, turn.history, pending)
    if (
        turn.prior_knowledge
        and intent == "chat"
        and turn.text.startswith(("那", "还需", "如果", "需要", "还有"))
    ):
        intent = "knowledge"
    turn.intent = intent
    send(("progress", {"node": "route", "step": "识别需求", "status": "done"}))
    turn.abandoned = bool(pending and (new or intent in WRITES and intent != pending))


async def route(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    send = runtime.stream_writer
    if not turn.intent:
        await classify(turn, send)
    intent = turn.intent
    result = {"intent": intent, "destination": "answer"}
    if turn.abandoned:
        card = state["card"]
        result.update(card=None, abandoned=[*state.get("abandoned", []), card["digest"]][-50:])
        send(("delta", {"text": "上一份确认已失效，未执行原操作。\n\n"}))
    if intent in WRITES:
        result["destination"] = "prepare"
    return result


async def prepare(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    kind = state["intent"]
    send = runtime.stream_writer
    step = {"node": kind + "_prepare", "step": "核对信息，准备确认"}
    send(("progress", {**step, "status": "running"}))
    if kind == "jd":
        card = await jobs.prepare(turn.text)
    elif kind == "email":
        card = await email_skill.prepare(turn.owner, turn.text)
    else:
        card = await service(kind).prepare(turn.db, turn.owner, kind, turn.text, turn.recent)
    card = cards.identify(card, turn.message_id)
    turn.new_card = True
    send(("progress", {**step, "status": "done"}))
    return {"card": card}


def confirm(state: State, runtime: Runtime[Turn]):
    # 重新进入此节点不会重发解析请求。允许保存草稿或继续提问，但只有领取收据后才能执行。
    card = state["card"]
    action = interrupt(cards.public(card))
    turn = runtime.context
    if action == "chat":
        return {"destination": "route"}
    if turn.digest != card["digest"]:
        raise AppError(409, "CONFIRMATION_MISSING", "该确认已失效，请刷新")
    if action == "draft":
        return {"destination": "confirm", "card": cards.merge(card, turn.values)}
    expected = "send_email" if card["type"] == "email" else "execute"
    if action != expected:
        raise AppError(409, "CONFIRMATION_MISSING", "无有效确认")
    return {"destination": expected}


async def read_only(turn: Turn, send):
    kind = turn.intent
    if kind.startswith("list_"):
        text = await resources.query(turn.db, turn.owner, kind, turn.text)
        send(("delta", {"text": text}))
    elif kind == "knowledge":
        send(("progress", {"node": "knowledge", "step": "检索制度与核对依据", "status": "running"}))
        evidence = await knowledge_qa.prepare(
            turn.db.bind, turn.owner, None, turn.text, turn.history
        )
        send(
            (
                "sources",
                {
                    "sources": [c.source(turn.owner) for c in evidence.items],
                    "count": len(evidence.items),
                    "used_kb": bool(evidence.items),
                    "rerank_enabled": evidence.rerank_status == "applied",
                    "rerank_status": evidence.rerank_status,
                    "rerank_model": evidence.rerank_model,
                },
            )
        )
        async for text in knowledge_qa.checked_answer(turn.text, evidence, turn.owner):
            send(("delta", {"text": text}))
    elif turn.pending == "email":
        send(
            (
                "delta",
                {
                    "text": "仍保留原邮件草稿，尚未发送。请在卡片核对并修改后点击确认发送，或输入「重新起草邮件」另写一封。"
                },
            )
        )
    elif turn.pending and (kind in WRITES or turn.text in {"确认", "继续", "确定"}):
        send(("delta", {"text": "已保留这份确认卡，请在卡片中修改或补齐字段，再点击确认。"}))
    else:
        async for text in routing.chat(turn.text, turn.history):
            send(("delta", {"text": text}))


async def answer(state: State, runtime: Runtime[Turn]):
    await read_only(runtime.context, runtime.stream_writer)
    return {"destination": END}


async def execute(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    card = state["card"]
    turn.intent = kind = card["type"]
    if kind == "jd":
        stream = jobs.execute(turn.db, turn.owner, turn.values)
    else:
        stream = service(kind).execute(turn.db, turn.owner, card, turn.values, turn.file)
    references = turn.recent.copy()
    async for event, data in stream:
        if event == "artifact":
            references.append(data)
        runtime.stream_writer((event, data))
    return {"card": None, "references": references[-50:]}


async def send_email(state: State, runtime: Runtime[Turn]):
    # 仅独立发送命令可以进入。明确失败后用新摘要再次暂停，原收据保持已用。
    retry = await email_skill.execute(runtime.context, runtime.stream_writer)
    return {"card": retry, "destination": "confirm" if retry else END}


def destination(state: State):
    return state["destination"]


def build(saver):
    graph = StateGraph(State, context_schema=Turn)
    for node in (route, prepare, confirm, execute, send_email, answer):
        graph.add_node(node)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", destination, ["prepare", "answer"])
    graph.add_edge("prepare", "confirm")
    graph.add_conditional_edges(
        "confirm", destination, ["confirm", "route", "execute", "send_email"]
    )
    graph.add_conditional_edges("send_email", destination, ["confirm", END])
    graph.add_edge("answer", END)
    graph.add_edge("execute", END)
    return graph.compile(checkpointer=saver)
