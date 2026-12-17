"""每份附件独立留档和评价。只查配置创建者的岗位，绝不借用其他账号的招聘资源。"""

import os
from contextlib import suppress
from hashlib import sha256
from io import BytesIO
from pathlib import PureWindowsPath
from uuid import UUID, uuid4, uuid5

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.adapters.mail import Incoming
from app.core.config import settings
from app.core.errors import AppError
from app.models.identity import User
from app.models.mail import FetchLog, MailAttachment, Mailbox
from app.models.recruitment import JobDescription, ScoringCriteria
from app.models.screening import ResumeEvaluation
from app.services import mailboxes, resume_files, screening_ai


def path_for(row: MailAttachment):
    # 原始文件名只用作元数据，目录和文件名全部由本机 UUID 构成。
    return settings.mail_dir / str(row.owner_id) / str(row.config_id) / str(row.id)


def _write(row: MailAttachment, data: bytes):
    dest = path_for(row)
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)


def _job(titles: list[str], subject: str, text: str) -> str:
    if len(titles) == 1:
        return titles[0]
    for source in (subject, text):
        matches = [title for title in titles if title.casefold() in source.casefold()]
        if len(matches) == 1:
            return matches[0]
        if matches:
            break
    raise AppError(422, "MAIL_JOB_AMBIGUOUS", "无法唯一匹配岗位，请核对邮箱配置里的岗位名称后重试")


async def owner_active(db: AsyncSession, owner: UUID) -> bool:
    return bool(await db.scalar(select(User.is_active).where(User.id == owner)))


async def _basis(db, box, title):
    jobs = (
        await db.scalars(
            select(JobDescription)
            .where(
                JobDescription.owner_id == box.owner_id,
                JobDescription.status != "archived",
                JobDescription.title == title,
            )
            .limit(2)
        )
    ).all()
    if len(jobs) > 1:
        raise AppError(422, "MAIL_JOB_AMBIGUOUS", "本人有多个同名岗位，请先处理重名岗位")
    job = jobs[0] if jobs else None
    criteria = (
        await db.scalar(
            select(ScoringCriteria).where(
                ScoringCriteria.owner_id == box.owner_id,
                ScoringCriteria.job_description_id == job.id,
                ScoringCriteria.status == "active",
            )
        )
        if job
        else None
    )
    if not criteria and not box.use_default:
        raise AppError(
            422,
            "CRITERIA_REQUIRED",
            "未找到本人岗位的启用标准，请在邮箱配置中明确允许通用评分标准后重试",
        )
    # 无独立 JD 时以配置+岗位名标识此次评分依据，不创建虚构的招聘岗位。
    return {
        "job_description_id": job.id if job else uuid5(box.id, title),
        "job_title": title,
        "jd_content": job.content if job else "",
        "criteria_id": criteria.id if criteria else None,
        "criteria_version": criteria.version if criteria else None,
        "criteria_content": criteria.content if criteria else screening_ai.DEFAULT_CRITERIA,
    }


async def score(db: AsyncSession, box: Mailbox, row: MailAttachment):
    if row.status == "evaluated" or row.evaluation_id:
        raise AppError(409, "ALREADY_EVALUATED", "此附件已完成评价")
    try:
        raw = await run_in_threadpool(path_for(row).read_bytes)
        _, _, text = await resume_files.read_resume(UploadFile(BytesIO(raw), filename=row.filename))
        row.job_title = _job(box.job_titles, row.subject, text)
        if not await owner_active(db, row.owner_id):
            raise AppError(403, "FORBIDDEN", "邮箱配置所有者已停用")
        basis = await _basis(db, box, row.job_title)
        await db.commit()
        result = await screening_ai.evaluate_resume(text, row.job_title, basis["criteria_content"])
        # 写回时将简历评价与附件关联放在同一事务，防止回读时出现孤立评价。
        item = ResumeEvaluation(
            id=uuid4(),
            owner_id=row.owner_id,
            filename=row.filename,
            file_bytes=raw,
            resume_text=text,
            mode=settings.dify_mode,
            **basis,
            **result,
        )
        db.add(item)
        await db.flush()
        row.evaluation_id = item.id
        row.status = "evaluated"
        row.error = ""
    except AppError as exc:
        row.status = "failed"
        row.error = (
            exc.message if exc.status < 500 else "评分服务暂时不可用或结果不完整，请稍后重试"
        )
    except OSError:
        row.status = "failed"
        row.error = "无法读取附件原件，请检查本机文件"
    await db.commit()
    return row


async def _store(db, box, key, index, subject, filename, data, attachment_set):
    row = MailAttachment(
        id=uuid4(),
        owner_id=box.owner_id,
        config_id=box.id,
        message_key=key,
        attachment_set=attachment_set,
        part=index,
        subject=subject,
        filename=resume_files._safe_name(filename),
    )
    db.add(row)
    try:
        await db.flush()
        await run_in_threadpool(_write, row, data)
        await db.commit()
    except Exception:
        await db.rollback()
        with suppress(OSError):
            path_for(row).unlink(missing_ok=True)
        raise
    return row


async def consume(db: AsyncSession, box: Mailbox, log: FetchLog, item: Incoming):
    if item.error:
        log.failed += 1
        log.message = item.error
        return
    msg = mailboxes.parse(item.raw)
    subject = mailboxes.clean(msg.get("Subject"))
    if box.keywords and not any(w.casefold() in subject.casefold() for w in box.keywords):
        return
    mid = str(msg.get("Message-ID", "")).strip()
    identity = "mid:" + mid if mid else f"uid:{box.email}:{item.uid}"
    key = sha256(identity.encode()).hexdigest()
    parts = dict(
        (
            await db.execute(
                select(MailAttachment.part, MailAttachment.attachment_set).where(
                    MailAttachment.config_id == box.id, MailAttachment.message_key == key
                )
            )
        ).all()
    )
    await db.commit()
    if parts:
        log.duplicates += 1
    attachments = []
    signature = sha256()
    for part in msg.walk():
        name = part.get_filename()
        if not name or part.is_multipart():
            continue
        ext = PureWindowsPath(name).suffix.lower()
        if ext not in resume_files._EXTENSIONS:
            continue
        kind = ext[1:]
        log.by_type = {**log.by_type, kind: log.by_type.get(kind, 0) + 1}
        raw = part.get_payload(decode=True) or b""
        attachments.append((name, raw))
        signature.update(sha256(name.encode() + b"\x00" + raw).digest())
    # 同一封信只能补齐首次落盘失败的分件。相同 Message-ID 但附件集合改变，不能当成新简历再评。
    fingerprint = signature.hexdigest()
    if parts and fingerprint not in parts.values():
        return
    for index, (name, raw) in enumerate(attachments):
        if index in parts:
            continue
        if not raw or len(raw) > resume_files.MAX_BYTES:
            log.failed += 1
            log.message = "附件为空或超过 10 MiB"
            continue
        # 文件与评分失败相互隔离，不让某一份坏附件影响同一封信的其余附件。
        async with AsyncSession(db.bind, expire_on_commit=False) as session:
            row = None
            try:
                row = await _store(session, box, key, index, subject, name, raw, fingerprint)
                log.saved += 1
                await score(session, box, row)
                if row.evaluation_id:
                    log.evaluated += 1
                else:
                    log.failed += 1
                    log.message = row.error
            except Exception:  # noqa: BLE001 - 不记录解析器、数据库或模型携带的敏感信息。
                log.failed += 1
                log.message = (
                    "附件保存失败，请检查存储后重新抓取"
                    if row is None
                    else "评分失败，请在附件列表重试"
                )
                if row is not None:
                    await session.rollback()
                    await session.refresh(row)
                    if not row.evaluation_id:
                        row.status = "failed"
                        row.error = log.message
                        await session.commit()
