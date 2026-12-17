import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.agent.checkpoint import setup_checkpoints
from app.api.v1.endpoints import (
    activity,
    agent,
    auth,
    conversations,
    exam_generation,
    exams,
    generation,
    intent,
    interviews,
    knowledge,
    knowledge_assistant,
    mailboxes,
    recruitment,
    screening,
    stats,
)
from app.core.auth import Db
from app.core.db import engine
from app.core.errors import AppError
from app.services import audit_retention, mail_poll
from app.services.conversations import recover_interrupted as recover_answers
from app.services.knowledge import recover_interrupted


@asynccontextmanager
async def lifespan(_: FastAPI):
    await setup_checkpoints(engine)
    await recover_interrupted(engine)
    await recover_answers(engine)
    await mail_poll.recover(engine)
    tasks = [
        asyncio.create_task(mail_poll.run(engine)),
        asyncio.create_task(audit_retention.run(engine)),
    ]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await engine.dispose()


app = FastAPI(title="HR 工作台 · 招聘、知识库与培训考试", lifespan=lifespan)
prefix = "/api/v1"
for module in (
    activity,
    intent,
    stats,
    agent,
    exam_generation,
    exams,
    auth,
    generation,
    recruitment,
    screening,
    interviews,
    knowledge,
    conversations,
    knowledge_assistant,
    mailboxes,
):
    app.include_router(module.router, prefix=prefix)


def failure(request: Request, error: AppError):
    return JSONResponse(
        status_code=error.status,
        content={
            "code": error.code,
            "message": error.message,
            "details": error.details,
            "request_id": request.state.request_id,
        },
    )


@app.middleware("http")
async def identify(request: Request, call_next):
    request.state.request_id = uuid4().hex
    try:
        response = await call_next(request)
    except (OSError, SQLAlchemyError):
        response = failure(request, AppError(503, "DATABASE_ERROR", "数据库暂时不可用，请稍后重试"))
    except Exception as exc:  # noqa: BLE001 - 最外层统一脱敏，不回显异常原文。
        logging.getLogger(__name__).error(
            "request_id=%s error=%s", request.state.request_id, type(exc).__name__
        )
        response = failure(request, AppError(500, "INTERNAL_ERROR", "服务异常，请稍后重试"))
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(AppError)
async def app_error(request: Request, exc: AppError):
    return failure(request, exc)


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError):
    # 不回显原始请求（可能含口令、令牌、JD 正文）。
    fields = [str(err["loc"][-1]) for err in exc.errors() if err.get("loc")]
    return failure(
        request, AppError(422, "INVALID_INPUT", "请检查输入内容及长度", {"fields": fields})
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return failure(request, AppError(exc.status_code, "HTTP_ERROR", "请求路径或方法无效"))


@app.get(prefix + "/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(prefix + "/readyz")
async def ready(db: Db) -> dict[str, str]:
    checks = await db.scalar(
        text("""
        SELECT (SELECT count(*) FROM pg_extension WHERE extname IN ('vector','pg_trgm'))=2
          AND (SELECT version_num FROM alembic_version)='0010'
          AND to_regclass('mailboxes') IS NOT NULL
          AND to_regclass('mail_fetch_logs') IS NOT NULL
          AND to_regclass('mail_attachments') IS NOT NULL
          AND to_regclass('mail_submissions') IS NOT NULL
          AND to_regclass('confirmation_receipts') IS NOT NULL
          AND to_regclass('agent_state.checkpoints') IS NOT NULL
          AND to_regclass('agent_state.checkpoint_blobs') IS NOT NULL
          AND to_regclass('agent_state.checkpoint_writes') IS NOT NULL
          AND to_regclass('exams') IS NOT NULL
          AND to_regclass('questions') IS NOT NULL
          AND to_regclass('exam_results') IS NOT NULL
          AND EXISTS (SELECT 1 FROM roles WHERE name = 'user')
          AND to_regclass('job_descriptions') IS NOT NULL
          AND to_regclass('scoring_criteria') IS NOT NULL
          AND to_regclass('resume_evaluations') IS NOT NULL
          AND to_regclass('interview_plans') IS NOT NULL
          AND to_regclass('interviews') IS NOT NULL
          AND to_regclass('knowledge_bases') IS NOT NULL
          AND to_regclass('documents') IS NOT NULL
          AND to_regclass('document_chunks') IS NOT NULL
          AND to_regclass('knowledge_audits') IS NOT NULL
          AND to_regclass('conversations') IS NOT NULL
          AND to_regclass('messages') IS NOT NULL
    """)
    )
    if not checks:
        raise AppError(503, "NOT_READY", "请检查数据库扩展和迁移版本")
    return {"database": "ok", "migration": "0010", "extensions": "ok", "checkpointer": "ok"}
