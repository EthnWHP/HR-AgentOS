from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

COMPATIBLE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        extra="ignore",
        hide_input_in_errors=True,
    )
    jwt_secret: str = Field(min_length=32, repr=False)
    database_host: str = Field(default="127.0.0.1", min_length=1, pattern=r"^[a-zA-Z0-9_.:-]+$")
    database_port: int = Field(default=55436, ge=1, le=65535)
    database_name: str = Field(default="hr_workbench", min_length=1, pattern=r"^[^/?#\s]+$")
    database_user: str = Field(default="workbench", min_length=1, pattern=r"^\S+$")
    database_password: str = Field(
        default="",
        repr=False,
        validation_alias=AliasChoices("database_password", "POSTGRES_PASSWORD"),
    )
    database_url: str = Field(default="", repr=False)
    cookie_secure: bool = True
    dify_mode: Literal["demo", "live"] = "demo"
    dify_base_url: str = "http://127.0.0.1/v1"
    dify_api_key: str = Field(default="", repr=False)
    dify_user: str = Field(
        default="hr-workbench", validation_alias=AliasChoices("DIFY_USER", "DIFY_USER_ID")
    )
    dify_timeout_stream: float = Field(default=60, gt=0)
    dify_timeout_block: float = Field(default=120, gt=0)
    llm_api_key: str = Field(default="", repr=False)
    llm_base_url: str = COMPATIBLE_URL
    llm_model: str = Field(default="qwen4-max", max_length=100, pattern=r"^[a-zA-Z0-9._-]+$")
    embedding_api_key: str = Field(default="", repr=False)
    embedding_base_url: str = COMPATIBLE_URL
    embedding_mode: Literal["demo", "live"] = "demo"
    embedding_model: str = Field(
        default="qwen3.7-text-embedding", max_length=100, pattern=r"^[a-zA-Z0-9._-]+$"
    )
    embedding_dim: int = Field(default=1024, ge=1024, le=1024)
    knowledge_dir: Path = ROOT / "data" / "knowledge"
    knowledge_mode: Literal["demo", "live"] = "demo"
    knowledge_model: str = Field(default="qwen4-max", max_length=100, pattern=r"^[a-zA-Z0-9._-]+$")
    knowledge_api_key: str = Field(default="", repr=False)
    knowledge_base_url: str = COMPATIBLE_URL
    rerank_api_key: str = Field(default="", repr=False)
    rerank_base_url: str = (
        "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    )
    rerank_enabled: bool = False
    rerank_model: str = Field(
        default="qwen3.7-text-rerank", max_length=100, pattern=r"^[a-zA-Z0-9._-]+$"
    )
    mail_dir: Path = ROOT / "data" / "mail"
    mail_smtp_host: str = ""
    mail_smtp_port: int = Field(default=465, ge=1, le=65535)
    mail_smtp_security: Literal["ssl", "starttls"] = "ssl"
    mail_sender: str = ""
    mail_sender_password: str = Field(default="", repr=False)
    mail_sender_users: str = ""
    dashscope_asr_api_key: str = Field(default="", repr=False)
    dashscope_asr_model: str = "paraformer-realtime-v2"
    dashscope_asr_owner_id: str = ""
    tencent_meeting_token: str = Field(default="", repr=False)
    tencent_meeting_owner_id: str = ""

    @field_validator("llm_base_url", "knowledge_base_url", "embedding_base_url", "rerank_base_url")
    @classmethod
    def validate_model_url(cls, value: str) -> str:
        url = urlsplit(value.strip())
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or any(c.isspace() for c in url.netloc)
        ):
            raise ValueError("模型地址需使用 HTTPS，不能带认证信息、查询参数或锚点")
        return value.strip().rstrip("/")

    @field_validator(
        "llm_api_key",
        "knowledge_api_key",
        "embedding_api_key",
        "rerank_api_key",
        "dashscope_asr_api_key",
        "dify_api_key",
    )
    @classmethod
    def strip_api_key(cls, value: str) -> str:
        return value.strip()

    @field_validator("knowledge_dir", "mail_dir")
    @classmethod
    def resolve_data_dir(cls, value: Path) -> Path:
        return ROOT / value

    @field_validator("dify_mode", mode="before")
    @classmethod
    def alias_mock(cls, value):
        return "demo" if value == "mock" else value

    @model_validator(mode="after")
    def validate_connections(self):
        if self.knowledge_mode == "live" and self.knowledge_model == "demo":
            raise ValueError("真实问答需要有效的 KNOWLEDGE_MODEL")
        if self.embedding_mode == "live" and self.embedding_model == "demo":
            raise ValueError("真实向量需要有效的 EMBEDDING_MODEL")
        if not self.database_url:
            if not self.database_password:
                raise ValueError(
                    "请配置 DATABASE_PASSWORD，首次使用执行 python3 scripts/init_env.py"
                )
            self.database_url = URL.create(
                "postgresql+asyncpg",
                username=self.database_user,
                password=self.database_password,
                host=self.database_host,
                port=self.database_port,
                database=self.database_name,
            ).render_as_string(hide_password=False)
        if not self.database_url.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL 需使用 postgresql+asyncpg")
        return self


settings = Settings()
