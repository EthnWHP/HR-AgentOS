import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.core.config import settings
from app.core.db import Base
from app.models import (  # noqa: F401 - 加载各模块的表到 Base.metadata，供 Alembic 比较。
    conversation,
    exam,
    identity,
    interview,
    knowledge,
    mail,
    recruitment,
    screening,
)


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run():
    engine = create_async_engine(settings.database_url, hide_parameters=True)
    async with engine.connect() as connection:
        await connection.run_sync(migrate)
    await engine.dispose()


asyncio.run(run())
