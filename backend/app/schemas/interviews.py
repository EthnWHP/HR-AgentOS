"""面试接口只允许客户端填写排期和复核意见，归属、快照和计分均由服务端确定。"""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

from app.schemas.recruitment import Body, ShortText, nonblank

Name = Annotated[ShortText, AfterValidator(nonblank)]
ScheduleStatus = Literal["scheduled", "ongoing", "completed", "cancelled"]


class InterviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_evaluation_id: UUID
    candidate_name: Name | None = None
    start_at: AwareDatetime
    end_at: AwareDatetime


class InterviewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_name: Name | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    schedule_status: Literal["cancelled"] | None = None

    @model_validator(mode="after")
    def require_changes(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("请提供有效的修改内容")
        return self


class InterviewDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["local_only", "cancel_and_delete"] | None = None
    expected_updated_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def require_version(self) -> Self:
        if (self.mode is None) != (self.expected_updated_at is None):
            raise ValueError("请同时提供删除方式和确认时的面试版本")
        return self


class InterviewSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    resume_evaluation_id: UUID
    candidate_name: str
    job_title: str
    job_source: Literal["jd", "resume"]
    plan_id: UUID | None
    start_at: datetime
    end_at: datetime
    schedule_status: ScheduleStatus
    analysis_status: Literal["not_started", "transcript_ready", "analyzing", "completed", "failed"]
    analysis_error: str | None
    analysis_started_at: datetime | None
    filename: str | None
    created_at: datetime
    updated_at: datetime


class MeetingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record: StrictBool = False
    consent: StrictBool = False

    @model_validator(mode="after")
    def require_consent(self) -> Self:
        if self.record and not self.consent:
            raise ValueError("请先确认录制与转写授权")
        return self


class MeetingInfo(BaseModel):
    meeting_id: str | None
    meeting_code: str | None
    join_url: str | None
    subject: str
    status: Literal["scheduled", "ongoing", "completed", "cancelled", "unknown"]
    operation: Literal["create", "sync", "reschedule", "cancel"]
    state: Literal["pending", "succeeded", "failed", "unknown"]
    record: bool
    error: str | None
    updated_at: datetime


class TranscriptDraft(BaseModel):
    id: UUID
    source: Literal["media", "tencent"]
    provider: Literal["dashscope"] | None = None
    filename: str
    text: str
    created_at: datetime


class DraftConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: UUID
    text: Body


class InterviewRead(InterviewSummary):
    meeting: MeetingInfo | None
    draft: TranscriptDraft | None
    plan_content: str | None
    transcript: str | None
    evaluation: dict | None
    analysis_history: list[dict]


class InterviewPage(BaseModel):
    items: list[InterviewSummary]
    page: int
    size: int
    total: int


class DimensionReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    score: Annotated[StrictInt, Field(ge=0, le=4)]


class InterviewReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimensions: list[DimensionReview] = Field(default_factory=list, max_length=4)
    note: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$"
        ),
    ]
    recommendation: Literal["推荐", "待定", "不推荐"] | None = None
