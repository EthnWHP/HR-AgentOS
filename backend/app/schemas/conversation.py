"""会话和问答历史的 HTTP 字段。内部检索范围不回传给页面。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["knowledge", "workbench"]


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: Source
    title: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"^[^\x00]*$")


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    source: Source
    message_count: int
    created_at: datetime
    updated_at: datetime


class Citation(BaseModel):
    file_name: str
    document_id: UUID
    chunk_index: int
    score: float


class OwnCitation(Citation):
    text: str


class Artifact(BaseModel):
    kind: Literal[
        "jd",
        "scoring_criteria",
        "resume_evaluation",
        "interview_plan",
        "exam",
        "deleted",
        "email_submission",
    ]
    id: UUID
    title: str
    stats: dict = Field(default_factory=dict)


class MessageContext(BaseModel):
    knowledge_base_id: UUID | None = None
    status: Literal["processing", "complete", "empty", "partial", "failed", "interrupted"]
    used_kb: bool = False
    count: int = 0
    sources: list[OwnCitation | Citation] = Field(default_factory=list)
    rerank_enabled: bool = False
    rerank_model: str | None = None
    rerank_status: Literal["off", "skipped", "applied", "fallback"] = "off"
    error: str | None = None
    saved: bool | None = None
    failure_code: str | None = None
    not_using_kb: bool | None = None
    artifacts: list[Artifact] = Field(default_factory=list)
    intent: str | None = None


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    seq: int
    conversation_id: UUID
    role: Literal["user", "assistant", "system"]
    content: str
    context: MessageContext
    created_at: datetime
