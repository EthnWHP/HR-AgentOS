import asyncio
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.auth import current_user
from app.core.config import settings
from app.core.errors import AppError
from app.schemas.recruitment import Body
from app.services import generation
from app.services.criteria import check_criteria
from app.services.screening_ai import check_plan

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/recruitment", tags=["生成"], dependencies=[Depends(current_user)])


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_text: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=10_000, pattern=r"^[^\x00]*$"
        ),
    ]


class CriteriaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    jd_content: Body
    extra_requirements: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, max_length=2_000, pattern=r"^[^\x00]*$")
        ]
        | None
    ) = None


class GeneratorInfo(BaseModel):
    mode: Literal["demo", "live"]


@router.get("/generator")
async def generator_info() -> GeneratorInfo:
    return GeneratorInfo(mode=settings.dify_mode)


@router.post("/requirements/parse")
async def parse(body: Requirement) -> generation.ParsedRequirements:
    return await generation.parse_requirements(body.requirement_text)


async def _events(
    request_id: str,
    chunks: AsyncGenerator[str, None],
    *,
    branch: Literal[1, 2, 4, 5],
    content_check: Callable[[str], dict] | None = None,
) -> AsyncIterator[str]:
    seq = 0

    def frame(event: str, **data) -> str:
        nonlocal seq
        seq += 1
        payload = {"seq": seq, "thread_id": None, **data}
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    start = monotonic()
    first_ms = None
    result = "interrupted"
    parts = []
    length = 0
    pending = None
    try:
        yield frame("meta", stream="generate", conversation_id=None, request_id=request_id)
        while True:
            # 等待同一次上游读取，空闲时发送心跳，不取消、重发生成请求。
            pending = asyncio.create_task(anext(chunks, None))
            while not (await asyncio.wait([pending], timeout=15))[0]:
                yield ": ping\n\n"
            part = pending.result()
            if part is None:
                break
            if not part:
                continue
            length += len(part)
            if length > generation.MAX_CONTENT:
                raise AppError(502, "GENERATION_FAILED", "生成内容超过长度限制，请精简要求")
            if first_ms is None:
                first_ms = round((monotonic() - start) * 1000)
            parts.append(part)
            yield frame("delta", text=part)

        content = "".join(parts)
        if not content.strip():
            raise AppError(502, "EMPTY_CONTENT", "未收到正文，请重新生成")
        check = content_check or {2: check_criteria, 4: check_plan}.get(branch)
        stats = check(content) if check else {}
        if check:
            yield frame("artifact", kind="content_check", stats=stats)
        result = "success"
        yield frame("final", response=content, stats=stats, saved=False, artifacts=[])
    except AppError as exc:
        result = exc.code
        yield frame(
            "error", code=exc.code, message=exc.message, stage="generate", details=exc.details
        )
    except Exception:  # noqa: BLE001
        # HTTP 头已发出，意外异常也要用流内终态表达，且不能暴露上游响应。
        result = "GENERATION_FAILED"
        yield frame("error", code=result, message="生成失败，请重试", stage="generate", details={})
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await chunks.aclose()
        logger.info(
            "request_id=%s type=%s first_ms=%s elapsed_ms=%s chars=%d result=%s",
            request_id,
            branch,
            first_ms,
            round((monotonic() - start) * 1000),
            length,
            result,
        )
    yield frame("done")


def generation_stream(
    request: Request,
    chunks: AsyncGenerator[str, None],
    *,
    branch: Literal[1, 2, 4, 5],
    content_check: Callable[[str], dict] | None = None,
):
    return StreamingResponse(
        _events(request.state.request_id, chunks, branch=branch, content_check=content_check),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/jd/generate", response_class=StreamingResponse)
async def jd(body: Requirement, request: Request) -> StreamingResponse:
    return generation_stream(request, generation.generate_jd(body.requirement_text), branch=1)


@router.post("/scoring-criteria/generate", response_class=StreamingResponse)
async def scoring_criteria(body: CriteriaRequest, request: Request) -> StreamingResponse:
    chunks = generation.generate_criteria(body.jd_content, body.extra_requirements or "")
    return generation_stream(request, chunks, branch=2)
