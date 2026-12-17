"""保存入口只接收用户能编辑的字段。归属、版本、校验结果由服务端确定。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints


def nonblank(value: str) -> str:
    # 只检查空白，不改变 Markdown 缩进或末尾换行。
    if not value.strip():
        raise ValueError("不能为空")
    return value


ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^\x00]*$")
]
Body = Annotated[str, Field(max_length=50_000, pattern=r"^[^\x00]*$"), AfterValidator(nonblank)]
JobStatus = Literal["draft", "published", "archived"]


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[ShortText, AfterValidator(nonblank)]
    content: Body
    location: ShortText | None = None
    salary: ShortText | None = None
    experience: ShortText | None = None
    education: ShortText | None = None


class JobUpdate(JobCreate):
    status: JobStatus | None = None


class JobRead(JobCreate):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    status: JobStatus
    has_criteria: bool
    created_at: datetime
    updated_at: datetime


class JobPage(BaseModel):
    items: list[JobRead]
    page: int
    size: int
    total: int


class CriteriaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_description_id: UUID
    content: Body


class CriteriaStats(BaseModel):
    detected_total: float | None
    detected_dimensions: int
    method: Literal["structured", "heuristic"]


class CriteriaRead(CriteriaCreate):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    status: Literal["draft", "active", "archived"]
    version: int
    content_hash: str
    stats: CriteriaStats
    created_at: datetime
    updated_at: datetime


class NoCriteria(BaseModel):
    criteria: None = None


class DeletedResource(BaseModel):
    kind: Literal["job_description", "scoring_criteria"]
    id: UUID


class DeleteFailure(DeletedResource):
    reason: str


class DeleteReport(BaseModel):
    deleted: list[DeletedResource]
    failed: list[DeleteFailure]
