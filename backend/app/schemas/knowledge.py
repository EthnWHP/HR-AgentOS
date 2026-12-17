"""知识库接口的白名单字段。原件路径、全文、摘要和向量都不随列表返回。"""

from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$"
    ),
]


class BaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    is_public: StrictBool = False
    is_searchable: StrictBool = True


class BaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    is_public: StrictBool | None = None
    is_searchable: StrictBool | None = None

    @model_validator(mode="after")
    def not_empty(self):
        if not self.model_fields_set or any(
            getattr(self, k) is None for k in self.model_fields_set
        ):
            raise ValueError("至少提供一项有效修改")
        return self


class BaseRead(BaseCreate):
    id: UUID
    is_owner: bool
    can_manage: bool
    document_count: int
    created_at: datetime
    updated_at: datetime


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    knowledge_base_id: UUID
    file_name: str
    file_size: int
    processing_status: Literal["processing", "completed", "failed"]
    processing_error: str | None
    chunk_count: int
    embedding_model: str
    created_at: datetime
    updated_at: datetime


class UploadRead(DocumentRead):
    reused: bool


class ChunkRead(BaseModel):
    chunk_index: int
    content: str


T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    page: int
    size: int
    total: int


class BasePage(Page[BaseRead]):
    is_admin: Literal[False] = False  # 兼容旧版客户端，统一使用个人视图。
    embedding_model: str
    chat_model: str


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00]+$")


class Match(BaseModel):
    document_id: UUID
    file_name: str
    chunk_index: int
    score: float
    content: str | None = None


class Matches(BaseModel):
    items: list[Match]
