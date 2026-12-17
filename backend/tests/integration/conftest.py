"""每次会话只迁移一个随机命名的临时数据库，测试间以合成用户隔离。"""

import asyncio
import os
import secrets
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent.checkpoint import setup_checkpoints
from app.core.config import settings
from app.core.db import get_db
from app.main import app

# 子进程仍会读根目录 .env，离线验收需显式覆盖所有模型凭据。
OFFLINE_API_KEYS = {
    key.upper(): "" for key in type(settings).model_fields if key.endswith("_api_key")
}


@pytest.fixture(scope="session")
def database_url():
    root = make_url(settings.database_url)
    name = "test_jd_" + uuid4().hex
    test_url = root.set(database=name).render_as_string(hide_password=False)

    async def admin(statement):
        conn = await asyncpg.connect(
            root.set(drivername="postgresql").render_as_string(hide_password=False)
        )
        try:
            await conn.execute(statement)
        finally:
            await conn.close()

    async def prepare_graph():
        # ASGITransport 不运行 FastAPI lifespan，显式初始化本次临时库。
        engine = create_async_engine(test_url, hide_parameters=True)
        try:
            await setup_checkpoints(engine)
        finally:
            await engine.dispose()

    asyncio.run(admin(f'CREATE DATABASE "{name}"'))
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=Path(__file__).resolve().parents[2],
            env={**os.environ, "DATABASE_URL": test_url},
            check=True,
        )
        asyncio.run(prepare_graph())
        yield test_url
    finally:
        asyncio.run(admin(f'DROP DATABASE "{name}"'))


@pytest.fixture
async def sessions(database_url, monkeypatch):
    engine = create_async_engine(database_url, hide_parameters=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def test_db():
        async with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, test_db)
    monkeypatch.setattr(settings, "dify_mode", "demo")
    yield factory
    await engine.dispose()


@pytest.fixture
async def db(sessions):
    async with sessions() as session:
        yield session


@pytest.fixture
async def anonymous(sessions):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as http:
        yield http


async def sign_up(http):
    name = "test_" + uuid4().hex
    login = {"username": name, "password": secrets.token_urlsafe(16)}
    created = await http.post(
        "/api/v1/auth/register", json={**login, "email": name + "@example.com"}
    )
    assert created.status_code == 201
    response = await http.post("/api/v1/auth/login", data=login)
    assert response.status_code == 200
    http.headers["Authorization"] = "Bearer " + response.json()["access_token"]


@pytest.fixture
async def client(anonymous):
    await sign_up(anonymous)
    return anonymous


@pytest.fixture
async def other_client(sessions):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as http:
        await sign_up(http)
        yield http
