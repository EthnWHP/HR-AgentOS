"""单进程定时任务。时间水位只推进定时抓取，手动检查独立扫描最近 50 封。"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters import mail
from app.core.errors import AppError
from app.models.mail import FetchLog, MailAttachment, Mailbox
from app.services import mail_ingest, mailboxes

logger = logging.getLogger(__name__)


async def fetch(db: AsyncSession, box: Mailbox, scheduled_at: datetime | None = None) -> FetchLog:
    now = scheduled_at or datetime.now(UTC)
    scheduled = scheduled_at is not None
    log = FetchLog(
        config_id=box.id, owner_id=box.owner_id, trigger="scheduled" if scheduled else "manual"
    )
    db.add(log)
    previous, since = None, None
    if scheduled:
        previous = box.last_poll_at
        window = timedelta(minutes=box.interval_minutes)
        # 正常轮询容忍事件循环几秒的调度抖动，停机后只抓当前时间窗。
        since = now - window
        if previous and previous >= since - timedelta(seconds=5):
            since = previous
        box.last_poll_at = now
    await db.commit()
    try:
        batch = await mail.fetch(
            mailboxes.server(box), limit=10 if scheduled else 50, since=since, previous=previous
        )
    except mail.MailError as exc:
        log.status = "failed"
        log.message = exc.message
    except Exception as exc:  # noqa: BLE001 - 失败日志与上次显式连接测试状态分别展示。
        logger.warning("mail fetch error=%s", type(exc).__name__)
        log.status = "failed"
        log.message = "邮箱读取失败，请重新测试连接并查看收件权限"
    else:
        log.found, log.scanned, log.skipped = batch.found, batch.scanned, batch.skipped
        for letter in batch.messages:
            try:
                await mail_ingest.consume(db, box, log, letter)
            except Exception as exc:  # noqa: BLE001
                logger.warning("mail parse error=%s", type(exc).__name__)
                log.failed += 1
                log.message = "邮件解析失败，已继续处理其他邮件"
        log.status = ("partial" if log.evaluated else "failed") if log.failed else "success"
        if not log.message:
            log.message = "抓取完成" if log.saved else "没有新增的匹配简历"
        if log.skipped:
            log.message += f"。停机窗口跳过 {log.skipped} 封"
        if log.found > log.scanned:
            log.message += f"。仅扫描最近 {log.scanned} 封"
    box.last_fetch_at = now
    await db.commit()
    await db.refresh(log)
    return log


async def _poll(engine, owner, config_id, now):
    try:
        with mailboxes.working(owner, config_id):
            async with AsyncSession(engine, expire_on_commit=False) as db:
                box = await db.get(Mailbox, config_id)
                if (
                    not box
                    or box.owner_id != owner
                    or box.removed
                    or not box.enabled
                    or not box.auto_fetch
                ):
                    return
                if box.last_poll_at and now - box.last_poll_at < timedelta(
                    minutes=box.interval_minutes
                ):
                    return
                if not await mail_ingest.owner_active(db, box.owner_id):
                    return
                await fetch(db, box, now)
    except AppError as exc:
        if exc.code != "MAILBOX_BUSY":
            logger.warning("mail poll error=%s", exc.code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("mail poll error=%s", type(exc).__name__)


async def poll_once(engine: AsyncEngine, now: datetime):
    async with AsyncSession(engine) as db:
        configs = await db.execute(
            select(Mailbox.owner_id, Mailbox.id).where(
                Mailbox.auto_fetch, Mailbox.enabled, ~Mailbox.removed
            )
        )
    await asyncio.gather(*(_poll(engine, owner, key, now) for owner, key in configs))


async def recover(engine: AsyncEngine):
    async with AsyncSession(engine) as db:
        await db.execute(
            update(FetchLog)
            .where(FetchLog.status == "running")
            .values(status="failed", message="服务中断，请核对已保存附件和评价后手动抓取")
        )
        await db.execute(
            update(MailAttachment)
            .where(MailAttachment.status == "pending")
            .values(status="failed", error="评分期间服务中断，请重试")
        )
        await db.commit()


async def run(engine: AsyncEngine):
    while True:
        try:
            await poll_once(engine, datetime.now(UTC))
        except Exception as exc:  # noqa: BLE001
            logger.warning("mail scheduler error=%s", type(exc).__name__)
        await asyncio.sleep(5)
