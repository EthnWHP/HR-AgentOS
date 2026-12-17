"""SSE 桥接。图在同一任务内运行，心跳和断连处理不重启任何业务操作。"""

import asyncio
import json
import logging

from anyio import CancelScope
from langgraph.types import Command
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import cards, graph, jobs, threads
from app.agent.checkpoint import checkpoint
from app.core.errors import AppError
from app.schemas.conversation import Artifact
from app.services import conversations

logger = logging.getLogger(__name__)


async def run(engine, turn, start, queue):
    cfg = threads.config(turn.thread)
    async with AsyncSession(engine, expire_on_commit=False) as db, checkpoint(engine) as saver:
        turn.db = db
        # 追问只读，不向暂停中的图提交 resume。即使模型失败或浏览器断开，卡片仍可恢复。
        if turn.pending:
            await graph.classify(turn, queue.put_nowait)
            if not turn.abandoned:
                if turn.values and turn.intent in ("jd", "chat"):
                    await graph.build(saver).ainvoke(
                        Command(resume="draft"), cfg, context=turn, durability="sync"
                    )
                    labels = "、".join(jobs.LABELS[key] for key in turn.values)
                    await queue.put(
                        ("delta", {"text": f"已补填{labels}。请核对确认卡，提交后再生成。"})
                    )
                else:
                    await graph.read_only(turn, queue.put_nowait)
                return True
        workflow = graph.build(saver)
        async for event in workflow.astream(
            start, cfg, context=turn, stream_mode="custom", durability="sync"
        ):
            await queue.put(event)
        pending = threads.active(await workflow.aget_state(cfg))
        if turn.new_card and pending:
            await queue.put(("interrupt", {"payload": {"card": cards.public(pending)}}))
        return bool(pending)


async def events(engine, turn, start, request_id):
    queue = asyncio.Queue()
    seq = 0
    body = []
    artifacts = []
    citations = {}
    closed = False
    stage = "graph"
    task = None
    thread = str(turn.thread)

    def frame(event, **data):
        nonlocal seq
        seq += 1
        payload = {"seq": seq, "thread_id": thread, **data}
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def finish(status, error=None, code=None):
        nonlocal closed
        await conversations.finish_turn(
            engine,
            turn.owner,
            turn.message_id,
            "".join(body),
            {
                "intent": turn.intent,
                "artifacts": artifacts,
                "saved": bool(artifacts) and status == "complete",
                "status": status,
                "error": error,
                "failure_code": code,
                **citations,
            },
        )
        closed = True

    async def producer():
        try:
            return await run(engine, turn, start, queue)
        finally:
            queue.put_nowait(None)

    async def fail(status, message, code):
        try:
            await finish(status, message, code)
        except Exception as exc:  # noqa: BLE001
            logger.warning("request_id=%s agent_cleanup=%s", request_id, type(exc).__name__)

    try:
        yield frame("meta", stream="agent", conversation_id=thread, request_id=request_id)
        task = asyncio.create_task(producer())
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            if item is None:
                break
            event, data = item
            if event == "delta":
                body.append(data["text"])
            elif event == "sources":
                citations = data
            elif event == "artifact":
                data = Artifact.model_validate(data).model_dump(mode="json")
                artifacts.append(data)
            elif event == "interrupt":
                card = data["payload"]["card"]
                body.append("请核对并提交「" + card["title"] + "」。")
            yield frame(event, **data)
        pending = task.result()
        if not body and not artifacts:
            raise AppError(502, "EMPTY_CONTENT", "没有收到有效回复，请重试")
        stage = "persist"
        await finish("complete")
        yield frame(
            "final",
            response="".join(body),
            artifacts=artifacts,
            requires_confirmation=pending,
            saved=bool(artifacts),
            message_id=str(turn.message_id),
            abandoned=turn.abandoned,
            **citations,
        )
    except Exception as exc:  # noqa: BLE001 - 上游与数据库异常不能把正文或参数带回客户端。
        logger.warning(
            "request_id=%s agent_stage=%s error=%s", request_id, stage, type(exc).__name__
        )
        if stage == "persist":
            error = AppError(503, "SAVE_FAILED", "本轮消息保存失败，请刷新并在业务列表核对结果")
        elif artifacts and artifacts[0]["kind"] == "jd" and turn.intent == "jd":
            error = AppError(
                502,
                "PARTIAL_SAVE",
                "岗位已保存，评分标准未完成。请打开已保存的岗位单独制定评分标准。",
            )
        elif isinstance(exc, AppError):
            error = exc
        else:
            error = AppError(502, "AGENT_FAILED", "智能助手处理失败，请刷新核实后重新发起")
        status = "partial" if body or artifacts else "failed"
        with CancelScope(shield=True):
            await fail(status, error.message, error.code)
        yield frame(
            "error",
            code=error.code,
            message=error.message,
            stage=stage,
            status=status,
            abandoned=turn.abandoned,
        )
    finally:
        with CancelScope(shield=True):
            if task:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if turn.file:
                await turn.file.close()
            if not closed:
                if turn.intent == "email" and turn.digest and not artifacts:
                    await fail(
                        "interrupted",
                        "邮件提交流中断，请先核对发件记录，切勿重复发送",
                        "MAIL_SUBMISSION_UNKNOWN",
                    )
                else:
                    await fail(
                        "interrupted", "连接中断，请刷新并核对业务列表", "STREAM_INTERRUPTED"
                    )
    yield frame("done")
