"""只操作当前用户的数据。生成不经过这里，正式记录只在确认保存后创建。"""

from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.recruitment import IdempotencyKey
from app.models.recruitment import JobDescription as Job
from app.models.recruitment import ScoringCriteria as Criteria
from app.schemas.recruitment import (
    CriteriaCreate,
    CriteriaRead,
    DeletedResource,
    DeleteFailure,
    DeleteReport,
    JobCreate,
    JobPage,
    JobRead,
    JobStatus,
    JobUpdate,
    NoCriteria,
)
from app.services.criteria import check_criteria, inspect_criteria


async def _claim_key(
    db: AsyncSession, owner: UUID, scope: str, key: UUID, resource_id: UUID | None = None
) -> tuple[UUID, bool]:
    """同一事务内占用请求键和写资源。并发重放会等首个事务提交或回滚。"""
    claimed = await db.scalar(
        insert(IdempotencyKey)
        .values(owner_id=owner, scope=scope, key=key, resource_id=resource_id or uuid4())
        .on_conflict_do_nothing(constraint="uq_save_key")
        .returning(IdempotencyKey.resource_id)
    )
    if claimed:
        return claimed, True
    existing = await db.scalar(
        select(IdempotencyKey.resource_id).where(
            IdempotencyKey.owner_id == owner,
            IdempotencyKey.scope == scope,
            IdempotencyKey.key == key,
        )
    )
    if not existing:
        raise AppError(409, "SAVE_CONFLICT", "保存记录已变更，请刷新后重试")
    return existing, False


def _active_criteria(owner: UUID):
    return and_(
        Criteria.owner_id == owner,
        Criteria.job_description_id == Job.id,
        Criteria.status == "active",
    )


def _jobs(owner: UUID):
    has_criteria = select(Criteria.id).where(_active_criteria(owner)).exists()
    return select(Job.__table__, has_criteria.label("has_criteria")).where(Job.owner_id == owner)


async def get_job(db: AsyncSession, owner: UUID, job_id: UUID) -> JobRead:
    row = (await db.execute(_jobs(owner).where(Job.id == job_id))).mappings().one_or_none()
    if not row:
        raise AppError(404, "NOT_FOUND", "未找到岗位")
    return JobRead.model_validate(row)


async def _lock_job(db: AsyncSession, owner: UUID, job_id: UUID) -> str:
    stmt = select(Job.status).where(Job.owner_id == owner, Job.id == job_id)
    status = await db.scalar(stmt.with_for_update())
    if status is None:
        raise AppError(404, "NOT_FOUND", "未找到岗位")
    return status


async def list_jobs(
    db: AsyncSession, owner: UUID, page: int, size: int, status: JobStatus | None, search: str
) -> JobPage:
    stmt = _jobs(owner)
    if status:
        stmt = stmt.where(Job.status == status)
    if search:
        stmt = stmt.where(
            or_(
                Job.title.icontains(search, autoescape=True),
                Job.location.icontains(search, autoescape=True),
            )
        )
    total = await db.scalar(stmt.with_only_columns(func.count()).select_from(Job))
    rows = await db.execute(
        stmt.order_by(Job.updated_at.desc(), Job.id.desc()).offset((page - 1) * size).limit(size)
    )
    return JobPage(items=rows.mappings().all(), page=page, size=size, total=total)


async def create_job(
    db: AsyncSession, owner: UUID, payload: JobCreate, key: UUID
) -> tuple[JobRead, bool]:
    job_id, created = await _claim_key(db, owner, "job_description", key)
    if created:
        await db.execute(insert(Job).values(id=job_id, owner_id=owner, **payload.model_dump()))
    job = await get_job(db, owner, job_id)
    await db.commit()
    return job, created


async def update_job(db: AsyncSession, owner: UUID, job_id: UUID, payload: JobUpdate) -> JobRead:
    status = await _lock_job(db, owner, job_id)
    if status == "archived" and payload.status not in (None, status):
        raise AppError(409, "JOB_ARCHIVED", "已归档岗位不能恢复为草稿或重新发布")
    fields = payload.model_dump(exclude_unset=True)
    fields["status"] = payload.status or status
    await db.execute(update(Job).where(Job.owner_id == owner, Job.id == job_id).values(**fields))
    job = await get_job(db, owner, job_id)
    await db.commit()
    return job


def _criteria_for(owner: UUID, job_id: UUID):
    return (Criteria.owner_id == owner, Criteria.job_description_id == job_id)


async def get_criteria(db: AsyncSession, owner: UUID, criteria_id: UUID) -> CriteriaRead:
    stmt = select(Criteria.__table__).where(Criteria.owner_id == owner, Criteria.id == criteria_id)
    row = (await db.execute(stmt)).mappings().one_or_none()
    if not row:
        raise AppError(404, "NOT_FOUND", "未找到评分标准")
    return CriteriaRead(**row, stats=inspect_criteria(row.content))


async def latest_criteria(db: AsyncSession, owner: UUID, job_id: UUID) -> CriteriaRead | NoCriteria:
    # 单条查询保证岗位、启用状态和正文来自同一数据库快照。
    stmt = (
        select(Job.id.label("job"), Criteria.__table__)
        .outerjoin_from(Job, Criteria, _active_criteria(owner))
        .where(Job.owner_id == owner, Job.id == job_id)
    )
    row = (await db.execute(stmt)).mappings().one_or_none()
    if not row:
        raise AppError(404, "NOT_FOUND", "未找到岗位")
    if row.id is None:
        return NoCriteria()
    return CriteriaRead(**row, stats=inspect_criteria(row.content))


async def save_criteria(
    db: AsyncSession, owner: UUID, payload: CriteriaCreate, key: UUID
) -> tuple[CriteriaRead, bool]:
    # 同一岗位串行分配版本号。失败时旧版、幂等键与新版一并回滚，已保存的 JD 不受影响。
    job_id = payload.job_description_id
    await _lock_job(db, owner, job_id)
    try:
        criteria_id, created = await _claim_key(db, owner, "scoring_criteria", key)
        if created:
            check_criteria(payload.content)
            filters = _criteria_for(owner, job_id)
            previous = await db.scalar(select(func.max(Criteria.version)).where(*filters))
            await db.execute(
                update(Criteria)
                .where(*filters, Criteria.status == "active")
                .values(status="archived")
            )
            await db.execute(
                insert(Criteria).values(
                    id=criteria_id,
                    owner_id=owner,
                    job_description_id=job_id,
                    content=payload.content,
                    content_hash=sha256(payload.content.encode()).hexdigest(),
                    version=(previous or 0) + 1,
                )
            )
        criteria = await get_criteria(db, owner, criteria_id)
        if criteria.job_description_id != job_id:
            raise AppError(409, "SAVE_CONFLICT", "此保存请求已用于其他岗位")
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        raise AppError(
            503,
            "SAVE_FAILED",
            "岗位已保存，评分标准保存失败，请重试",
            {"saved_jd": True, "criteria_saved": False},
        ) from None
    return criteria, created


async def delete_job(db: AsyncSession, owner: UUID, job_id: UUID) -> DeleteReport:
    await _lock_job(db, owner, job_id)
    filters = _criteria_for(owner, job_id)
    ids = (await db.scalars(select(Criteria.id).where(*filters).order_by(Criteria.version))).all()
    resources = [DeletedResource(kind="scoring_criteria", id=id_) for id_ in ids]
    resources.append(DeletedResource(kind="job_description", id=job_id))
    try:
        # 本地库按事务删除全部版本，没有远程接口分页截断或部分提交的问题。
        await db.execute(delete(Criteria).where(*filters))
        await db.execute(delete(Job).where(Job.owner_id == owner, Job.id == job_id))
        # 仅保留无正文的幂等映射，避免迟到的创建重试重新生成已删除岗位。
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        report = DeleteReport(
            deleted=[],
            failed=[
                DeleteFailure(kind=item.kind, id=item.id, reason="事务已回滚，记录保留")
                for item in resources
            ],
        )
        raise AppError(
            409, "DELETE_FAILED", "删除失败，岗位与评分标准已保留", report.model_dump(mode="json")
        ) from None
    return DeleteReport(deleted=resources, failed=[])
