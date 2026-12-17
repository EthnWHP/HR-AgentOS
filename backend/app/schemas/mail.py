"""仅写入请求能接收授权码；输出类型中不声明任何密钥字段。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator

TLS = Literal["ssl", "starttls"]
Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$"
    ),
]
Host = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=253, pattern=r"^[A-Za-z0-9.:-]*$")
]


class Account(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    email: EmailStr
    imap_host: Host = Field(min_length=1)
    imap_port: int = Field(993, ge=1, le=65535, strict=True)
    imap_security: TLS = "ssl"
    smtp_host: Host = ""
    smtp_port: int = Field(465, ge=1, le=65535, strict=True)
    smtp_security: TLS = "ssl"
    enabled: bool = True
    auto_fetch: bool = False
    interval_minutes: int = Field(5, ge=1, le=1440, strict=True)
    keywords: list[Label] = Field(default_factory=lambda: ["简历", "应聘", "求职"], max_length=10)
    job_titles: list[Label] = Field(min_length=1, max_length=10)
    use_default: bool = False

    @field_validator("keywords", "job_titles")
    @classmethod
    def distinct(cls, items):
        return list(dict.fromkeys(items))

    @field_validator("email")
    @classmethod
    def account(cls, value):
        if not value.isascii():
            raise ValueError("请使用 ASCII 邮箱地址")
        return value.lower()


class MailboxWrite(Account):
    password: str = Field(default="", max_length=512, pattern=r"^[ -~]*$", repr=False)


class MailboxRead(Account):
    id: UUID
    connection_status: Literal["untested", "connected", "error"]
    connection_message: str
    last_test_at: datetime | None
    last_fetch_at: datetime | None
    created_at: datetime
    updated_at: datetime


class FetchRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    trigger: Literal["manual", "scheduled"]
    status: Literal["running", "success", "partial", "failed"]
    found: int
    scanned: int
    skipped: int
    duplicates: int
    saved: int
    evaluated: int
    failed: int
    by_type: dict[str, int]
    message: str
    created_at: datetime


class AttachmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    config_id: UUID
    filename: str
    subject: str
    created_at: datetime
    status: Literal["pending", "failed", "evaluated"]
    evaluation_id: UUID | None
    job_title: str
    error: str


class AttachmentPage(BaseModel):
    items: list[AttachmentRead]
    total: int


class Preview(BaseModel):
    subject: str
    sender: str
    received_at: str
    filenames: list[str]
