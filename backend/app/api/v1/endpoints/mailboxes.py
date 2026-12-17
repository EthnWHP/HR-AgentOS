"""登录账号仅可管理本人的收件配置与抓取产物。"""

from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.core.auth import Db, current_user
from app.core.errors import AppError
from app.models.identity import User
from app.models.mail import FetchLog, MailAttachment, Mailbox
from app.models.screening import ResumeEvaluation
from app.schemas.mail import (
    AttachmentPage,
    AttachmentRead,
    FetchRead,
    MailboxRead,
    MailboxWrite,
    Preview,
)
from app.schemas.screening import EvaluationRead
from app.services import mail_ingest, mail_poll, mailboxes

router = APIRouter(prefix="/email-configs", tags=["招聘邮箱"])


async def mailbox_owner(user: Annotated[User, Depends(current_user)]) -> UUID:
    return user.id


Owner = Annotated[UUID, Depends(mailbox_owner)]


@router.get("")
async def accounts(db: Db, owner: Owner) -> list[MailboxRead]:
    rows = await db.scalars(
        select(Mailbox)
        .where(Mailbox.owner_id == owner, ~Mailbox.removed)
        .order_by(Mailbox.created_at.desc())
    )
    return [MailboxRead.model_validate(r) for r in rows]


@router.post("", status_code=201)
async def create(body: MailboxWrite, db: Db, owner: Owner) -> MailboxRead:
    return MailboxRead.model_validate(await mailboxes.save(db, owner, body))


@router.get("/attachments")
async def attachments(
    db: Db,
    owner: Owner,
    config_id: UUID | None = None,
    page: Annotated[int, Query(ge=1, le=2147483647)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> AttachmentPage:
    filters = [MailAttachment.owner_id == owner]
    if config_id:
        filters.append(MailAttachment.config_id == config_id)
    count = await db.scalar(select(func.count()).select_from(MailAttachment).where(*filters))
    rows = await db.scalars(
        select(MailAttachment)
        .where(*filters)
        .order_by(MailAttachment.created_at.desc(), MailAttachment.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return AttachmentPage(items=[AttachmentRead.model_validate(r) for r in rows], total=count)


async def _attachment(db, owner, key):
    row = await db.scalar(
        select(MailAttachment).where(MailAttachment.id == key, MailAttachment.owner_id == owner)
    )
    if not row:
        raise AppError(404, "NOT_FOUND", "未找到邮件附件")
    return row


@router.get("/attachments/{attachment_id}/file")
async def download(attachment_id: UUID, db: Db, owner: Owner) -> Response:
    row = await _attachment(db, owner, attachment_id)
    try:
        data = await run_in_threadpool(mail_ingest.path_for(row).read_bytes)
    except OSError:
        raise AppError(404, "FILE_MISSING", "未找到邮件附件原件") from None
    return Response(
        data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row.filename, safe=""),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/attachments/{attachment_id}/retry")
async def retry(attachment_id: UUID, db: Db, owner: Owner) -> AttachmentRead:
    row = await _attachment(db, owner, attachment_id)
    with mailboxes.working(owner, row.config_id):
        box = await mailboxes.get(db, owner, row.config_id, enabled=True)
        await db.refresh(row)
        if row.status != "failed":
            raise AppError(409, "ALREADY_EVALUATED", "只能重试评分失败的附件")
        return AttachmentRead.model_validate(await mail_ingest.score(db, box, row))


@router.get("/evaluations/{evaluation_id}")
async def evaluation(evaluation_id: UUID, db: Db, owner: Owner) -> EvaluationRead:
    # 邮箱入口只返回本人邮件附件关联的评价，网页上传的评价从简历筛选读取。
    item = await db.scalar(
        select(ResumeEvaluation)
        .join(MailAttachment, MailAttachment.evaluation_id == ResumeEvaluation.id)
        .where(
            ResumeEvaluation.id == evaluation_id,
            ResumeEvaluation.owner_id == owner,
            MailAttachment.owner_id == owner,
        )
    )
    if not item:
        raise AppError(404, "NOT_FOUND", "未找到邮箱简历评价")
    return EvaluationRead.model_validate(item)


@router.get("/{config_id}")
async def read(config_id: UUID, db: Db, owner: Owner) -> MailboxRead:
    return MailboxRead.model_validate(await mailboxes.get(db, owner, config_id))


@router.put("/{config_id}")
async def edit(config_id: UUID, body: MailboxWrite, db: Db, owner: Owner) -> MailboxRead:
    with mailboxes.working(owner, config_id):
        box = await mailboxes.get(db, owner, config_id)
        return MailboxRead.model_validate(await mailboxes.save(db, owner, body, box))


@router.delete("/{config_id}", status_code=204)
async def remove(config_id: UUID, db: Db, owner: Owner):
    with mailboxes.working(owner, config_id):
        box = await mailboxes.get(db, owner, config_id)
        box.enabled = box.auto_fetch = False
        box.removed = True
        box.encrypted_password = ""
        box.email = box.imap_host = box.smtp_host = ""
        box.job_titles = box.keywords = []
        await db.commit()


@router.post("/{config_id}/test")
async def test(config_id: UUID, db: Db, owner: Owner) -> MailboxRead:
    with mailboxes.working(owner, config_id):
        box = await mailboxes.get(db, owner, config_id)
        return MailboxRead.model_validate(await mailboxes.check(db, box))


@router.get("/{config_id}/latest-email")
async def latest(config_id: UUID, db: Db, owner: Owner) -> Preview | None:
    with mailboxes.working(owner, config_id):
        return await mailboxes.latest(db, await mailboxes.get(db, owner, config_id, enabled=True))


@router.post("/{config_id}/fetch")
async def fetch(config_id: UUID, db: Db, owner: Owner) -> FetchRead:
    with mailboxes.working(owner, config_id):
        box = await mailboxes.get(db, owner, config_id, enabled=True)
        return FetchRead.model_validate(await mail_poll.fetch(db, box))


@router.get("/{config_id}/logs")
async def logs(config_id: UUID, db: Db, owner: Owner) -> list[FetchRead]:
    await mailboxes.get(db, owner, config_id)
    rows = await db.scalars(
        select(FetchLog)
        .where(FetchLog.owner_id == owner, FetchLog.config_id == config_id)
        .order_by(FetchLog.created_at.desc())
        .limit(50)
    )
    return [FetchRead.model_validate(row) for row in rows]
