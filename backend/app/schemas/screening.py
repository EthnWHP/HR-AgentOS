"""简历列表只返回摘要，详情附上本次评价的原文和依据。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.recruitment import Body

Status = Literal["pending", "rejected", "interview"]


class EvaluationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_description_id: UUID
    job_title: str
    criteria_id: UUID | None
    criteria_version: int | None
    filename: str
    candidate_name: str
    candidate_position: str
    work_years: float | None
    school: str
    education: str
    total_score: float
    model_score: float
    mode: Literal["demo", "live"]
    status: Status
    created_at: datetime
    updated_at: datetime


class Metric(BaseModel):
    name: str
    score: float
    max: float
    reason: str


class EvaluationRead(EvaluationSummary):
    metrics: list[Metric]
    resume_text: str
    jd_content: str
    criteria_content: str


class EvaluationPage(BaseModel):
    items: list[EvaluationSummary]
    page: int
    size: int
    total: int


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["rejected", "interview"]


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[UUID] = Field(min_length=1, max_length=50)


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_evaluation_id: UUID


class PlanSave(PlanRequest):
    content: Body


class PlanRead(PlanSave):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    question_count: int
    created_at: datetime
    updated_at: datetime
