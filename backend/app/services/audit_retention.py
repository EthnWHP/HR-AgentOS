"""仅清理现有知识库操作审计，业务资源由所有者显式删除。"""

import logging
from asyncio import sleep
from datetime import UTC, datetime, timedelta

from asyncpg import PostgresError
from sqlalchemy import delete
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models.knowledge import KnowledgeAudit

logger = logging.getLogger(__name__)


async def purge(engine: AsyncEngine, now: datetime) -> int:
    cutoff = now - timedelta(days=90)
    async with engine.begin() as conn:
        result = await conn.execute(
            delete(KnowledgeAudit).where(KnowledgeAudit.created_at < cutoff)
        )
        return result.rowcount


async def run(engine: AsyncEngine) -> None:
    """启动时执行一次，之后每 24 小时执行一次。失败时不记录 SQL 或业务参数。"""
    while True:
        try:
            count = await purge(engine, datetime.now(UTC))
            if count:
                logger.info("expired knowledge audits deleted=%s", count)
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            logger.warning("audit retention error=%s", type(exc).__name__)
        await sleep(24 * 60 * 60)
