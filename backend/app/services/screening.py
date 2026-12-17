"""简历筛选与面试方案。所有读写都限定到登录用户。"""

from datetime import date, datetime, time
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.config import settings
from app.core.errors import AppError
from app.models.interview import Interview
from app.models.mail import MailAttachment
from app.models.screening import InterviewPlan as Plan
from app.models.screening import ResumeEvaluation as Evaluation
from app.schemas.recruitment import CriteriaRead, JobRead
from app.services import screening_ai
from app.services.recruitment import _claim_key

SHANGHAI = ZoneInfo("Asia/Shanghai")


def _evaluation(owner: UUID, evaluation_id: UUID):
    return Evaluation.owner_id == owner, Evaluation.id == evaluation_id


def _not_found():
    return AppError(404, "NOT_FOUND", "未找到简历评价")


async def evaluate_document(
    db: AsyncSession,
    owner: UUID,
    job: JobRead,
    criteria: CriteriaRead | None,
    document: tuple[str, bytes, str],
) -> Evaluation:
    """专页和工作台共用评分与快照写入。仅专页显式选择通用量表时传 None。"""
    filename, raw, text = document
    rules = criteria.content if criteria else screening_ai.DEFAULT_CRITERIA
    result = await screening_ai.evaluate_resume(text, job.title, rules)
    return await create_evaluation(
        db,
        owner,
        job_description_id=job.id,
        job_title=job.title,
        jd_content=job.content,
        criteria_id=criteria.id if criteria else None,
        criteria_version=criteria.version if criteria else None,
        criteria_content=rules,
        filename=filename,
        file_bytes=raw,
        resume_text=text,
        mode=settings.dify_mode,
        **result,
    )


async def create_evaluation(db: AsyncSession, owner: UUID, **values) -> Evaluation:
    # 解析和评分通过后才调用。原件与评价写入同一行，失败时不留下孤立文件。
    evaluation = Evaluation(owner_id=owner, **values)
    db.add(evaluation)
    try:
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        raise AppError(503, "SAVE_FAILED", "评分结果保存失败，请重试") from None
    return evaluation


async def get_evaluation(db: AsyncSession, owner: UUID, evaluation_id: UUID) -> Evaluation:
    row = await db.scalar(select(Evaluation).where(*_evaluation(owner, evaluation_id)))
    if row is None:
        raise _not_found()
    return row


async def list_evaluations(
    db: AsyncSession,
    owner: UUID,
    *,
    page: int,
    size: int,
    status: str | None = None,
    search: str | None = None,
    job_description_id: UUID | None = None,
    min_score: float | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[list[Evaluation], int]:
    if page < 1 or not 1 <= size <= 100:
        raise AppError(422, "INVALID_INPUT", "页码须大于零，每页限 1 至 100 条")
    if start_date and end_date and start_date > end_date:
        raise AppError(422, "INVALID_INPUT", "开始日期不能晚于结束日期")
    filters = [Evaluation.owner_id == owner]
    if status:
        filters.append(Evaluation.status == status)
    if job_description_id:
        filters.append(Evaluation.job_description_id == job_description_id)
    if min_score is not None:
        filters.append(Evaluation.total_score >= min_score)
    if start_date:
        filters.append(Evaluation.created_at >= datetime.combine(start_date, time.min, SHANGHAI))
    if end_date:
        filters.append(Evaluation.created_at <= datetime.combine(end_date, time.max, SHANGHAI))
    if search:
        fields = (
            Evaluation.candidate_name,
            Evaluation.candidate_position,
            Evaluation.job_title,
            Evaluation.filename,
            Evaluation.school,
        )
        filters.append(or_(*(field.icontains(search, autoescape=True) for field in fields)))
    total = await db.scalar(select(func.count()).select_from(Evaluation).where(*filters))
    stmt = (
        select(Evaluation)
        .options(
            defer(Evaluation.jd_content),
            defer(Evaluation.criteria_content),
            defer(Evaluation.resume_text),
            defer(Evaluation.metrics),
        )
        .where(*filters)
        .order_by(Evaluation.created_at.desc(), Evaluation.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return list(await db.scalars(stmt)), total


async def set_status(db: AsyncSession, owner: UUID, evaluation_id: UUID, status: str) -> Evaluation:
    if status not in {"interview", "rejected"}:
        raise AppError(422, "INVALID_INPUT", "请选择面试或拒绝")
    stmt = (
        update(Evaluation)
        .where(*_evaluation(owner, evaluation_id))
        .values(status=status)
        .returning(Evaluation)
        .execution_options(populate_existing=True)
    )
    row = await db.scalar(stmt)
    if row is None:
        raise _not_found()
    await db.commit()
    return row


async def delete_evaluation(db: AsyncSession, owner: UUID, evaluation_id: UUID) -> None:
    # 与创建排期共用同一行锁，避免检查后又建面试。关联方案仍随简历删除。
    key = _evaluation(owner, evaluation_id)
    if not await db.scalar(select(Evaluation.id).where(*key).with_for_update()):
        raise _not_found()
    linked = select(Interview.id).where(
        Interview.owner_id == owner, Interview.resume_evaluation_id == evaluation_id
    )
    if await db.scalar(linked.exists().select()):
        raise AppError(409, "INTERVIEW_EXISTS", "该简历已有面试记录，请先处理关联面试")
    # 邮箱原件另行留存，保留已评分状态及去重键，避免下次抓取时再次自动评分。
    await db.execute(
        update(MailAttachment)
        .where(MailAttachment.owner_id == owner, MailAttachment.evaluation_id == evaluation_id)
        .values(evaluation_id=None)
    )
    await db.execute(delete(Evaluation).where(*key))
    await db.commit()


async def get_files(
    db: AsyncSession, owner: UUID, ids: list[UUID]
) -> list[tuple[UUID, str, bytes | None]]:
    if not 1 <= len(ids) <= 50:
        raise AppError(422, "INVALID_INPUT", "每次请选择 1 至 50 份简历")
    stmt = select(Evaluation.id, Evaluation.filename, Evaluation.file_bytes).where(
        Evaluation.owner_id == owner, Evaluation.id.in_(ids)
    )
    rows = {row.id: tuple(row) for row in await db.execute(stmt)}
    if len(rows) != len(set(ids)):
        raise _not_found()
    return [rows[item] for item in dict.fromkeys(ids)]


async def get_plan(db: AsyncSession, owner: UUID, plan_id: UUID) -> Plan:
    plan = await db.scalar(select(Plan).where(Plan.owner_id == owner, Plan.id == plan_id))
    if plan is None:
        raise AppError(404, "NOT_FOUND", "未找到面试方案")
    return plan


async def plan_for(db: AsyncSession, owner: UUID, evaluation_id: UUID) -> Plan | None:
    stmt = (
        select(Evaluation.id, Plan)
        .select_from(Evaluation)
        .outerjoin(Plan, (Plan.resume_evaluation_id == Evaluation.id) & (Plan.owner_id == owner))
        .where(*_evaluation(owner, evaluation_id))
    )
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise _not_found()
    return row[1]


async def save_plan(
    db: AsyncSession,
    owner: UUID,
    evaluation_id: UUID,
    content: str,
    question_count: int,
    key: UUID,
    *,
    confirm_interview: bool = False,
    expected_plan_at: datetime | None = None,
) -> Plan:
    try:
        # 首次保存还没有可锁定的方案行。先锁评价，防止并发新建、分流或删除。
        status = await db.scalar(
            select(Evaluation.status).where(*_evaluation(owner, evaluation_id)).with_for_update()
        )
        if status is None:
            raise _not_found()
        promote = confirm_interview and status == "pending"
        if status != "interview" and not promote:
            raise AppError(409, "INTERVIEW_REQUIRED", "请先将候选人标为面试")
        plan = await db.scalar(
            select(Plan)
            .where(Plan.owner_id == owner, Plan.resume_evaluation_id == evaluation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if confirm_interview and (plan.updated_at if plan else None) != expected_plan_at:
            raise AppError(409, "PLAN_CHANGED", "面试方案已变更，请重新发起确认")
        plan_id, fresh = await _claim_key(
            db, owner, "interview_plan", key, plan.id if plan else None
        )
        if fresh:
            # 对话确认同时授权分流与生成。只在模型结果合规后和方案一起提交。
            if promote:
                await db.execute(
                    update(Evaluation)
                    .where(*_evaluation(owner, evaluation_id))
                    .values(status="interview")
                )
            if plan is None:
                plan = Plan(id=plan_id, owner_id=owner, resume_evaluation_id=evaluation_id)
                db.add(plan)
            plan.content = content
            plan.question_count = question_count
            await db.flush()
            await db.refresh(plan)
        elif plan is None or plan.id != plan_id:
            raise AppError(409, "SAVE_CONFLICT", "此保存请求已用于其他方案或该方案已删除")
        # 迟到的旧请求只读取当前版本，不覆盖后续编辑。
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        raise AppError(503, "SAVE_FAILED", "面试方案保存失败，请重试") from None
    return plan


async def delete_plan(db: AsyncSession, owner: UUID, plan_id: UUID) -> None:
    result = await db.execute(delete(Plan).where(Plan.owner_id == owner, Plan.id == plan_id))
    if not result.rowcount:
        raise AppError(404, "NOT_FOUND", "未找到面试方案")
    await db.commit()
