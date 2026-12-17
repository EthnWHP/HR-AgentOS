"""面试排期、材料与评价的本地持久化。数据库事务不跨越模型调用。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.errors import AppError
from app.models.interview import Interview
from app.models.recruitment import JobDescription
from app.models.screening import InterviewPlan, ResumeEvaluation
from app.services.interview_rules import apply_manual_scores

ANALYSIS_TIMEOUT = timedelta(minutes=10)


def _owned(owner: UUID, interview_id: UUID):
    return Interview.owner_id == owner, Interview.id == interview_id


async def get_interview(
    db: AsyncSession, owner: UUID, interview_id: UUID, *, lock: bool = False
) -> Interview:
    stmt = (
        select(Interview)
        .where(*_owned(owner, interview_id))
        .execution_options(populate_existing=True)
    )
    row = await db.scalar(stmt.with_for_update() if lock else stmt)
    if row is None:
        raise AppError(404, "NOT_FOUND", "未找到面试记录")
    return row


async def list_interviews(
    db: AsyncSession,
    owner: UUID,
    *,
    page: int = 1,
    size: int = 20,
    search: str = "",
    schedule_status: str | None = None,
    resume_evaluation_id: UUID | None = None,
) -> tuple[list[Interview], int]:
    if page < 1 or not 1 <= size <= 100:
        raise AppError(422, "INVALID_INPUT", "页码须大于零，每页限 1 至 100 条")
    filters = [Interview.owner_id == owner]
    if search:
        filters.append(
            or_(
                Interview.candidate_name.icontains(search, autoescape=True),
                Interview.job_title.icontains(search, autoescape=True),
            )
        )
    if schedule_status:
        filters.append(Interview.schedule_status == schedule_status)
    if resume_evaluation_id:
        filters.append(Interview.resume_evaluation_id == resume_evaluation_id)
    total = await db.scalar(select(func.count()).select_from(Interview).where(*filters))
    stmt = (
        select(Interview)
        .where(*filters)
        .options(
            defer(Interview.plan_content),
            defer(Interview.transcript),
            defer(Interview.evaluation),
            defer(Interview.analysis_history),
            defer(Interview.draft),
            defer(Interview.meeting),
        )
        .order_by(Interview.start_at.desc(), Interview.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .execution_options(populate_existing=True)
    )
    return list(await db.scalars(stmt)), total


async def _check_slot(
    db: AsyncSession,
    owner: UUID,
    evaluation_id: UUID,
    start: datetime,
    end: datetime,
    exclude: UUID | None = None,
):
    if not start or not end or not start.tzinfo or not end.tzinfo or end <= start:
        raise AppError(422, "INVALID_INPUT", "请指定时区，结束时间必须晚于开始时间")
    # 同一候选人共用一把行锁。首场面试还没有面试行，创建与改期都先锁简历评价再查区间。
    candidate = (
        await db.execute(
            select(
                ResumeEvaluation.status,
                ResumeEvaluation.candidate_name,
                ResumeEvaluation.candidate_position,
                ResumeEvaluation.job_description_id,
            )
            .where(ResumeEvaluation.id == evaluation_id, ResumeEvaluation.owner_id == owner)
            .with_for_update()
        )
    ).one_or_none()
    if candidate is None:
        raise AppError(404, "NOT_FOUND", "未找到简历评价")
    if candidate.status != "interview":
        raise AppError(409, "INTERVIEW_REQUIRED", "请先将候选人标为面试")
    # 半开区间 [start, end)，上一场结束时允许下一场开始。
    overlap = select(Interview.id).where(
        Interview.owner_id == owner,
        Interview.resume_evaluation_id == evaluation_id,
        ~Interview.cancelled,
        or_(
            and_(Interview.start_at < end, Interview.end_at > start),
            and_(Interview.reserved_start < end, Interview.reserved_end > start),
        ),
    )
    if exclude:
        overlap = overlap.where(Interview.id != exclude)
    if await db.scalar(overlap.exists().select()):
        raise AppError(409, "INTERVIEW_TIME_CONFLICT", "该候选人在所选时段已有面试")
    return candidate


async def _save(db: AsyncSession, row: Interview) -> Interview:
    # 回读数据库时间、更新戳和派生排期状态，避免异步序列化触发隐式查询。
    await db.flush()
    await db.refresh(row)
    await db.commit()
    return row


async def create_interview(
    db: AsyncSession,
    owner: UUID,
    evaluation_id: UUID,
    start_at: datetime,
    end_at: datetime,
    candidate_name: str | None = None,
) -> Interview:
    candidate = await _check_slot(db, owner, evaluation_id, start_at, end_at)
    title = await db.scalar(
        select(JobDescription.title).where(
            JobDescription.id == candidate.job_description_id,
            JobDescription.owner_id == owner,
        )
    )
    plan = (
        await db.execute(
            select(InterviewPlan.id, InterviewPlan.content).where(
                InterviewPlan.resume_evaluation_id == evaluation_id,
                InterviewPlan.owner_id == owner,
            )
        )
    ).one_or_none()
    row = Interview(
        owner_id=owner,
        resume_evaluation_id=evaluation_id,
        start_at=start_at,
        end_at=end_at,
        candidate_name=(candidate_name or "").strip() or candidate.candidate_name,
        job_title=title or candidate.candidate_position,
        job_source="jd" if title else "resume",
        plan_id=plan.id if plan else None,
        plan_content=plan.content if plan else None,
    )
    db.add(row)
    return await _save(db, row)


def _invalidate(row: Interview, reason: str):
    # 旧任务即使稍后才返回，也无法再使用自己的 run_id 写回。
    previous = {
        "at": datetime.now(UTC).isoformat(),
        "reason": reason,
        "candidate_name": row.candidate_name,
        "filename": row.filename,
        "transcript": row.transcript,
        "analysis_status": row.analysis_status,
        "analysis_error": row.analysis_error,
        "evaluation": row.evaluation,
    }
    row.analysis_history = [*row.analysis_history, previous]
    row.run_id = None
    row.analysis_started_at = None
    row.analysis_error = None
    row.evaluation = None
    row.analysis_status = "transcript_ready" if row.transcript else "not_started"


async def update_interview(
    db: AsyncSession, owner: UUID, interview_id: UUID, changes: dict
) -> Interview:
    row = await get_interview(db, owner, interview_id, lock=True)
    if "schedule_status" in changes:
        if changes["schedule_status"] != "cancelled" or len(changes) != 1:
            raise AppError(422, "INVALID_INPUT", "取消排期请单独提交")
        if row.schedule_status == "completed":
            raise AppError(409, "INTERVIEW_ENDED", "已结束的面试不能取消")
        row.cancelled = True
        return await _save(db, row)
    if "start_at" in changes or "end_at" in changes:
        if row.schedule_status in ("cancelled", "completed"):
            raise AppError(409, "INTERVIEW_CLOSED", "已取消或已结束的面试不能改期")
        start = changes.get("start_at", row.start_at)
        end = changes.get("end_at", row.end_at)
        await _check_slot(db, owner, row.resume_evaluation_id, start, end, row.id)
        row.start_at, row.end_at = start, end
    if "candidate_name" in changes:
        name = (changes["candidate_name"] or "").strip()
        if name != row.candidate_name:
            _invalidate(row, "修改候选人姓名")
            row.candidate_name = name
    return await _save(db, row)


async def delete_interview(db: AsyncSession, owner: UUID, interview_id: UUID):
    row = await get_interview(db, owner, interview_id, lock=True)
    meeting = row.meeting or {}
    if meeting.get("state") in {"pending", "unknown"} or (
        meeting.get("meeting_id") and meeting.get("status") not in {"cancelled", "completed"}
    ):
        raise AppError(409, "MEETING_ACTIVE", "腾讯会议状态尚未确认，请刷新后选择删除方式")
    await db.delete(row)
    await db.commit()


async def begin_analysis(
    db: AsyncSession,
    owner: UUID,
    interview_id: UUID,
    *,
    filename: str | None = None,
    transcript: str | None = None,
    draft_id: UUID | None = None,
) -> Interview:
    row = await get_interview(db, owner, interview_id, lock=True)
    now = datetime.now(UTC)
    if draft_id:
        if not row.draft or row.draft["id"] != str(draft_id):
            raise AppError(409, "DRAFT_CHANGED", "转写草稿已经变更，请刷新后重试")
        filename = row.draft["filename"]
        row.draft = None
    elif row.draft and transcript is not None:
        raise AppError(409, "DRAFT_EXISTS", "请先校对或丢弃已有的转写草稿")
    if transcript is not None:
        if not transcript.strip():
            raise AppError(422, "INVALID_INPUT", "面试逐字稿不能为空")
        if row.transcript:
            _invalidate(row, "重新上传材料")
        row.filename, row.transcript = filename, transcript
    elif not row.transcript:
        raise AppError(409, "MATERIAL_REQUIRED", "请先上传面试逐字稿")
    elif row.analysis_status == "analyzing":
        if row.analysis_started_at and now - row.analysis_started_at < ANALYSIS_TIMEOUT:
            raise AppError(409, "ANALYSIS_RUNNING", "分析正在进行，请勿重复提交")
        _invalidate(row, "分析超时后重试")
    elif row.analysis_status in ("completed", "failed"):
        _invalidate(row, "重新分析")
    row.run_id = uuid4()
    row.analysis_started_at = now
    row.analysis_status = "analyzing"
    return await _save(db, row)


async def finish_analysis(
    db: AsyncSession,
    owner: UUID,
    interview_id: UUID,
    run_id: UUID,
    *,
    evaluation: dict | None = None,
    error: str | None = None,
) -> bool:
    # 仅允许当前运行完成一次。报告、状态和运行标识通过同一条 SQL 更新。
    if not run_id or bool(evaluation) == bool(error):
        raise ValueError("分析完成时必须指定运行标识，并且只能提交报告或错误之一")
    result = await db.execute(
        update(Interview)
        .where(
            *_owned(owner, interview_id),
            Interview.run_id == run_id,
            Interview.analysis_status == "analyzing",
        )
        .values(
            run_id=None,
            evaluation=evaluation,
            analysis_error=error,
            analysis_status="failed" if error else "completed",
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return bool(result.rowcount)


async def review(
    db: AsyncSession,
    owner: UUID,
    interview_id: UUID,
    dimensions: list[dict],
    note: str,
    operator: str,
    recommendation: str | None = None,
) -> dict:
    row = await get_interview(db, owner, interview_id, lock=True)
    if row.analysis_status != "completed" or not row.evaluation:
        raise AppError(409, "EVALUATION_REQUIRED", "暂无可复核的面试评价")
    row.evaluation = apply_manual_scores(row.evaluation, dimensions, note, operator, recommendation)
    await db.commit()
    return row.evaluation
