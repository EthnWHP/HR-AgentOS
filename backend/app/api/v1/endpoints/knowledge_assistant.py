"""制度问答流。校验在响应头之前，完整答案的保存结果在 final 之前。"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from anyio import CancelScope
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.auth import Db, current_user
from app.core.errors import AppError
from app.models.identity import User
from app.services import conversations, knowledge_qa
from app.services.knowledge_retrieval import check_scope

router = APIRouter(prefix="/knowledge-assistant", tags=["制度问答"])
logger = logging.getLogger(__name__)


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    conversation_id: UUID
    knowledge_base_id: UUID | None = None
    question: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")


async def events(
    engine: AsyncEngine,
    owner: UUID,
    body: Ask,
    message_id: UUID,
    history: list[dict[str, str]],
    request_id: str,
) -> AsyncIterator[str]:
    seq = 0
    thread = str(body.conversation_id)
    kb_id = body.knowledge_base_id
    stage = "retrieve"
    sources = {
        "sources": [],
        "count": 0,
        "used_kb": False,
        "rerank_enabled": False,
        "rerank_status": "off",
    }
    source_kb_ids = []
    parts: list[str] = []
    pending = None
    stream = None
    completed = False
    failure_code = None

    def frame(name: str, **data) -> str:
        nonlocal seq
        seq += 1
        payload = {"seq": seq, "thread_id": thread, **data}
        return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def finish(status: str, error: str | None = None):
        nonlocal completed
        context = {
            **sources,
            "knowledge_base_id": str(kb_id) if kb_id else None,
            "source_kb_ids": source_kb_ids,
            "status": status,
            "error": error,
            "failure_code": failure_code,
            "saved": status == "complete",
        }
        content = "".join(parts) if status in {"complete", "partial"} else ""
        await conversations.finish_turn(engine, owner, message_id, content, context)
        completed = True

    async def record_failure(status: str, message: str):
        try:
            await finish(status, message)
        except Exception as exc:  # noqa: BLE001 - 会话已删除或数据库离线时也不能泄漏错因
            logger.warning("request_id=%s turn_cleanup=%s", request_id, type(exc).__name__)

    try:
        yield frame("meta", stream="knowledge", conversation_id=thread, request_id=request_id)
        pending = asyncio.create_task(
            knowledge_qa.prepare(engine, owner, kb_id, body.question, history)
        )
        while not (await asyncio.wait([pending], timeout=15))[0]:
            yield ": ping\n\n"
        evidence = pending.result()
        source_kb_ids = sorted({str(c.knowledge_base_id) for c in evidence.items})
        sources.update(
            sources=[c.source(owner) for c in evidence.items],
            count=len(evidence.items),
            used_kb=bool(evidence.items),
            rerank_enabled=evidence.rerank_status == "applied",
            rerank_status=evidence.rerank_status,
            rerank_model=evidence.rerank_model,
        )
        yield frame("sources", **sources)
        stage = "generate"
        stream = knowledge_qa.checked_answer(body.question, evidence, owner)
        while True:
            pending = asyncio.create_task(anext(stream, None))
            while not (await asyncio.wait([pending], timeout=15))[0]:
                yield ": ping\n\n"
            delta = pending.result()
            if delta is None:
                break
            parts.append(delta)
            yield frame("delta", text=delta)
        answer = "".join(parts)
        stage = "persist"
        saved = bool(answer.strip())
        await finish("complete" if saved else "empty", None if saved else "未收到正文")
        yield frame(
            "final",
            response=answer,
            saved=saved,
            message_id=str(message_id),
            artifacts=[],
            requires_confirmation=False,
            **sources,
        )
    except Exception as exc:  # noqa: BLE001 - 响应头已经发送，错误只发 error + done
        if stage == "persist":
            error = AppError(503, "SAVE_FAILED", "本轮回答保存失败，请刷新核实后重试")
        elif isinstance(exc, AppError):
            error = exc
        else:
            error = AppError(502, "ANSWER_FAILED", "制度问答暂时不可用，请重试")
        failure_code = error.code
        status = "partial" if parts and stage == "generate" else "failed"
        if error.code in {"CHAT_INTERRUPTED", "CHAT_CONNECTION"} and not parts:
            status = "interrupted"
        with CancelScope(shield=True):
            await record_failure(status, error.message)
        yield frame("error", code=error.code, message=error.message, stage=stage, status=status)
    finally:
        # 客户端取消时仍须收尾。空占位不能被误认为成功，也不能永久阻塞下一轮。
        with CancelScope(shield=True):
            if pending:
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            if stream:
                await stream.aclose()
            if not completed:
                await record_failure(
                    "partial" if parts else "interrupted", "连接中断，未收到完整回答"
                )
        logger.info(
            "request_id=%s events=%s stage=%s finalized=%s", request_id, seq, stage, completed
        )
    yield frame("done")


@router.post("/ask", response_class=StreamingResponse)
async def ask(
    body: Ask, db: Db, user: Annotated[User, Depends(current_user)], request: Request
) -> StreamingResponse:
    await check_scope(db, user.id, body.knowledge_base_id)
    message_id, history = await conversations.begin_turn(
        db, user.id, body.conversation_id, body.knowledge_base_id, body.question
    )
    return StreamingResponse(
        events(db.bind, user.id, body, message_id, history, request.state.request_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
