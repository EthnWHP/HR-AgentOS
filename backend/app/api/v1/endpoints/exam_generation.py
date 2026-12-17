"""试卷生成走工作台通用 SSE，授权和材料读取在开始流前完成。"""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.v1.endpoints.generation import Requirement, generation_stream
from app.core.auth import Db, current_user
from app.models.identity import User
from app.schemas.exam import ExamConfig
from app.services import exam_ai

router = APIRouter(prefix="/exam-management/papers", tags=["培训考试"])
Author = Annotated[User, Depends(current_user)]


@router.post("/parse-intent")
async def parse(body: Requirement, request: Request, user: Author):
    if "text/event-stream" not in request.headers.get("accept", ""):
        return await exam_ai.intent(body.requirement_text)

    async def parsed():
        # 只把校验后的结构发给浏览器，不将非 JSON 片段作为成功响应。
        yield json.dumps(await exam_ai.intent(body.requirement_text), ensure_ascii=False)

    return generation_stream(request, parsed(), branch=5)


@router.post("/generate", response_class=StreamingResponse)
async def generate(config: ExamConfig, request: Request, db: Db, user: Author):
    text = await exam_ai.material(db, user.id, config.document_ids)
    return generation_stream(
        request,
        exam_ai.generate(config, text),
        branch=5,
        content_check=lambda raw: exam_ai.preview(raw, not text),
    )
