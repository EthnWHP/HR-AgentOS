"""使用当前请求所绑定的数据库。检查点连接独立，流关闭即释放。"""

from contextlib import asynccontextmanager
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


@asynccontextmanager
async def checkpoint(engine: AsyncEngine):
    url = engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    async with AsyncPostgresSaver.from_conn_string(url) as saver:
        await saver.conn.execute("SET search_path TO agent_state")
        yield saver


async def setup_checkpoints(engine: AsyncEngine):
    # 检查点的表结构和升级版本由 LangGraph 管理，不在 Alembic 中复制其内部 SQL。
    async with checkpoint(engine) as saver:
        await saver.setup()


async def clear_thread(db: AsyncSession, thread_id: UUID):
    # 与业务消息、确认收据的删除同事务，任一步失败均可回滚。
    for name in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
        await db.execute(
            text(f"DELETE FROM agent_state.{name} WHERE thread_id=:id"), {"id": str(thread_id)}
        )
