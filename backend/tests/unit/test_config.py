"""只使用隔离的配置与合成凭据，不加载开发者的私有文件。"""

import json
import shutil
import subprocess
import sys

import httpx
import pytest
from dotenv import dotenv_values
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from app.adapters import embeddings, knowledge_chat, knowledge_rerank
from app.core.config import ROOT, Settings
from app.core.errors import AppError
from app.services import speech


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in (*Settings.model_fields, "postgres_password", "dify_user_id"):
        monkeypatch.delenv(key.upper(), raising=False)
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JWT_SECRET", "synthetic" * 5)


def test_template_matches_settings_and_bootstraps(tmp_path):
    template = ROOT / ".env.example"
    example = dotenv_values(template)
    assert set(example) == {name.upper() for name in Settings.model_fields}
    for name, value in example.items():
        if name.endswith(("_KEY", "_SECRET", "_PASSWORD", "_TOKEN", "_OWNER_ID")):
            assert not value
    shutil.copy(template, tmp_path)
    (tmp_path / "scripts").mkdir()
    script = shutil.copy(ROOT / "scripts/init_env.py", tmp_path / "scripts")
    subprocess.run([sys.executable, script], check=True)
    env = tmp_path / ".env"
    first = env.read_bytes()
    subprocess.run([sys.executable, script], check=True)
    assert env.read_bytes() == first
    assert env.stat().st_mode & 0o077 == 0
    values = dotenv_values(env)
    assert list(values) == list(example)
    assert values["JWT_SECRET"] and values["DATABASE_PASSWORD"]
    settings = Settings(_env_file=env)
    assert settings.dify_mode == settings.knowledge_mode == settings.embedding_mode == "demo"
    assert settings.mail_dir == ROOT / "data/mail"
    assert settings.knowledge_dir == ROOT / "data/knowledge"


def test_database_fields_and_dsn_precedence(monkeypatch):
    monkeypatch.setenv("DATABASE_HOST", "db.example.test")
    monkeypatch.setenv("DATABASE_PORT", "5555")
    monkeypatch.setenv("DATABASE_USER", "hr@test")
    monkeypatch.setenv("DATABASE_NAME", "example")
    password = "fake:a@b/ #?%+"
    monkeypatch.setenv("DATABASE_PASSWORD", password)
    settings = Settings(_env_file=None)
    url = make_url(settings.database_url)
    assert (url.host, url.port, url.database) == ("db.example.test", 5555, "example")
    assert (url.username, url.password) == ("hr@test", password)
    assert password not in repr(settings)
    override = "postgresql+asyncpg://other:demo@localhost:55437/test_db"
    monkeypatch.setenv("DATABASE_URL", override)
    settings = Settings(_env_file=None)
    assert settings.database_url == override and override not in repr(settings)


def test_legacy_password_and_validation(monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "legacy")
    assert make_url(Settings(_env_file=None).database_url).password == "legacy"
    monkeypatch.setenv("DATABASE_PASSWORD", "updated")
    assert make_url(Settings(_env_file=None).database_url).password == "updated"
    monkeypatch.setenv("DATABASE_PORT", "65536")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.fixture
def separate_keys(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic-unused")
    config = Settings(
        _env_file=None,
        database_password="fake",
        knowledge_mode="live",
        embedding_mode="live",
        rerank_enabled=True,
        llm_base_url="https://agent.test/v1/",
        llm_model="agent-test",
        llm_api_key="  synthetic-agent  ",
        knowledge_base_url="https://qa.test/v1/",
        knowledge_model="qa-test",
        knowledge_api_key="synthetic-qa",
        embedding_base_url="https://vector.test/v1/",
        embedding_model="embedding-test",
        embedding_api_key="synthetic-vector",
        rerank_base_url="https://rerank.test/scores",
        rerank_model="rerank-test",
        rerank_api_key="synthetic-rerank",
        dashscope_asr_api_key="synthetic-asr",
        dify_api_key="synthetic-dify",
    )
    for module in (embeddings, knowledge_chat, knowledge_rerank, speech):
        monkeypatch.setattr(module, "settings", config)
    return config


async def test_independent_requests(monkeypatch, separate_keys):
    config = separate_keys
    assert "synthetic-" not in repr(config)
    assert "dashscope_api_key" not in Settings.model_fields
    assert speech.settings.dashscope_asr_api_key == "synthetic-asr"
    for agent, name in [(True, "agent"), (False, "qa")]:
        for stream in (True, False):
            opts = knowledge_chat.request_options("prompt", {}, stream=stream, agent=agent)
            assert opts["url"] == f"https://{name}.test/v1/chat/completions"
            assert opts["headers"]["Authorization"] == f"Bearer synthetic-{name}"
            assert opts["json"]["model"] == f"{name}-test"

    async def send(self, request):
        if str(request.url) == "https://vector.test/v1/embeddings":
            assert request.headers["authorization"] == "Bearer synthetic-vector"
            assert json.loads(request.content)["model"] == "embedding-test"
            return httpx.Response(200, json={"data": [{"index": 0, "embedding": [1] * 1024}]})
        assert str(request.url) == "https://rerank.test/scores"
        assert request.headers["authorization"] == "Bearer synthetic-rerank"
        assert json.loads(request.content)["model"] == "rerank-test"
        return httpx.Response(
            200, json={"output": {"results": [{"index": 0, "relevance_score": 0.8}]}}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    assert len(await embeddings.embed_texts(["text"], config.embedding_model)) == 1
    assert await knowledge_rerank.score_documents("query", ["text"]) == [0.8]


@pytest.mark.parametrize("feature", ["llm", "knowledge", "embedding", "rerank", "dashscope_asr"])
async def test_no_cross_service_fallback(feature, separate_keys, monkeypatch):
    name = feature + "_api_key"
    values = separate_keys.model_dump()
    values[name] = "  "
    config = Settings(_env_file=None, **values)
    assert getattr(config, name) == ""
    assert all(getattr(config, k) == v for k, v in values.items() if k != name)
    for module in (embeddings, knowledge_chat, knowledge_rerank, speech):
        monkeypatch.setattr(module, "settings", config)
    knowledge_chat.request_options("prompt", {}, stream=True, agent=feature != "llm")
    if feature == "dashscope_asr":
        assert not speech.available()
    elif feature == "rerank":
        with pytest.raises(ValueError, match=name.upper()):
            await knowledge_rerank.score_documents("query", ["text"])
    elif feature == "embedding":
        with pytest.raises(AppError, match=name.upper()):
            await embeddings.embed_texts(["text"], config.embedding_model)
    else:
        with pytest.raises(AppError, match=name.upper()):
            knowledge_chat.request_options("prompt", {}, stream=True, agent=feature == "llm")


@pytest.mark.parametrize(
    "url", ["http://public.test", "https://user@bad.test", "https://host.test?key=x"]
)
def test_model_url_checks(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_password="fake", llm_base_url=url)
