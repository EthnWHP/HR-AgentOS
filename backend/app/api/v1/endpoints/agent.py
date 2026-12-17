"""智能助手。归属、卡片版本和参数在发送 HTTP 流式响应头之前校验。"""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.datastructures import UploadFile

from app.agent import threads
from app.agent.stream import events
from app.core.auth import Db, current_user
from app.core.errors import AppError
from app.models.identity import User

router = APIRouter(tags=["智能助手"])
HR = Annotated[User, Depends(current_user)]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
    size: int = Field(ge=0, le=10 * 1024 * 1024)


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    conversation_id: UUID | None = None
    message: str = Field(min_length=1, max_length=10000, pattern=r"^[^\x00]+$")
    attachments: list[Attachment] = Field(default_factory=list, max_length=1)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: Digest
    values: dict


class Resume(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: UUID
    value: dict


class SendEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: UUID
    digest: Digest
    recipient_email: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")
    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f\x7f]+$")
    body: str = Field(min_length=1, max_length=10000, pattern=r"^[^\x00]+$")


def respond(db, turn, start, request):
    return StreamingResponse(
        events(db.bind, turn, start, request.state.request_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations/{conversation_id}/pending-confirmation")
async def pending(conversation_id: UUID, db: Db, user: HR):
    return await threads.pending(db, user.id, conversation_id)


@router.patch("/conversations/{conversation_id}/pending-confirmation")
async def draft(conversation_id: UUID, body: Draft, db: Db, user: HR):
    return await threads.draft(db, user.id, conversation_id, body.digest, body.values)


@router.post("/agent/chat", response_class=StreamingResponse)
async def chat(body: Chat, db: Db, user: HR, request: Request):
    turn, start = await threads.begin(db, user.id, body.conversation_id, body.message)
    return respond(db, turn, start, request)


@router.post("/agent/send-email", response_class=StreamingResponse)
async def send_email(body: SendEmail, db: Db, user: HR, request: Request):
    """人工确认整封邮件。普通确认、对话文字或模型输出均不能代替此操作。"""
    turn, start = await threads.begin(
        db,
        user.id,
        body.thread_id,
        "",
        digest=body.digest,
        send_email=True,
        changes=body.model_dump(exclude={"thread_id", "digest"}),
    )
    return respond(db, turn, start, request)


@router.post(
    "/agent/resume",
    response_class=StreamingResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": Resume.model_json_schema()},
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["thread_id", "value", "file"],
                        "properties": {
                            "thread_id": {"type": "string", "format": "uuid"},
                            "value": {"type": "string", "description": "含 digest 的确认字段 JSON"},
                            "file": {"type": "string", "format": "binary"},
                        },
                    }
                },
            },
        }
    },
)
async def resume(request: Request, db: Db, user: HR):
    """value 包含卡片的 digest 和要提交的字段。简历评分使用 multipart，其他确认使用 JSON。"""
    file = None
    form = None
    try:
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            form = await request.form(max_files=1, max_fields=2)
            file = form.get("file")
            if not isinstance(file, UploadFile) or set(form) != {"thread_id", "value", "file"}:
                raise ValueError
            data = {"thread_id": form["thread_id"], "value": json.loads(form["value"])}
        else:
            data = await request.json()
        body = Resume.model_validate(data)
        update = Draft(digest=body.value.pop("digest", None), values=body.value)
    except (ValueError, ValidationError, TypeError, RecursionError):
        if form:
            await form.close()
        raise AppError(422, "INVALID_INPUT", "请检查会话标识、确认摘要和提交字段") from None
    try:
        turn, start = await threads.begin(
            db, user.id, body.thread_id, "", digest=update.digest, changes=update.values, file=file
        )
    finally:
        # 评分仅使用验证时已提取并保存在本请求内的简历对象。
        if form:
            await form.close()
    return respond(db, turn, start, request)
