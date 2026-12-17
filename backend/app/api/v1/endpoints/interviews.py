"""面试排期、腾讯会议、转写与评价。外部会议、待校对草稿、正式报告分别管理。"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.api.v1.endpoints.recruitment import HR
from app.core.auth import Db
from app.core.errors import AppError
from app.schemas.interviews import (
    DraftConfirm,
    InterviewCreate,
    InterviewDelete,
    InterviewPage,
    InterviewRead,
    InterviewReview,
    InterviewUpdate,
    MeetingCreate,
    ScheduleStatus,
)
from app.schemas.recruitment import ShortText
from app.services import interview_ai, interviews, meetings, resume_files, speech

router = APIRouter(prefix="/interviews", tags=["智能面试"])
logger = logging.getLogger(__name__)


@router.post("", status_code=201)
async def create(db: Db, user: HR, payload: InterviewCreate) -> InterviewRead:
    row = await interviews.create_interview(
        db,
        user.id,
        payload.resume_evaluation_id,
        payload.start_at,
        payload.end_at,
        payload.candidate_name,
    )
    return InterviewRead.model_validate(row)


@router.get("")
async def page_interviews(
    db: Db,
    user: HR,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    search: ShortText = "",
    schedule_status: ScheduleStatus | None = None,
    resume_evaluation_id: UUID | None = None,
) -> InterviewPage:
    rows, total = await interviews.list_interviews(
        db,
        user.id,
        page=page,
        size=size,
        search=search,
        schedule_status=schedule_status,
        resume_evaluation_id=resume_evaluation_id,
    )
    return InterviewPage(items=rows, total=total, page=page, size=size)


@router.get("/capabilities")
async def capabilities(user: HR) -> dict[str, bool]:
    return {"meeting_enabled": meetings.enabled(user.id), "asr_enabled": speech.enabled(user.id)}


@router.get("/{interview_id}")
async def detail(db: Db, user: HR, interview_id: UUID) -> InterviewRead:
    return InterviewRead.model_validate(await interviews.get_interview(db, user.id, interview_id))


@router.patch("/{interview_id}")
async def update(db: Db, user: HR, interview_id: UUID, payload: InterviewUpdate) -> InterviewRead:
    row = await meetings.update(db, user.id, interview_id, payload.model_dump(exclude_unset=True))
    return InterviewRead.model_validate(row)


@router.delete("/{interview_id}", status_code=204)
async def delete(
    db: Db, user: HR, interview_id: UUID, options: Annotated[InterviewDelete, Query()]
) -> None:
    if options.mode is None:
        await interviews.delete_interview(db, user.id, interview_id)
    else:
        await meetings.delete_bound(
            db, user.id, interview_id, options.mode, options.expected_updated_at
        )


async def _run_analysis(
    bind: AsyncEngine,
    owner: UUID,
    interview_id: UUID,
    run_id: UUID,
    transcript: str,
    name: str,
    title: str,
    plan: str | None,
):
    # 只携带已提交的输入快照。请求会话在响应返回时关闭，模型推理期间不占数据库连接。
    evaluation, error = None, None
    try:
        async with asyncio.timeout(interviews.ANALYSIS_TIMEOUT.total_seconds()):
            evaluation = await interview_ai.analyze_interview(transcript, name, title, plan)
    except AppError as exc:
        error = exc.message
    except TimeoutError:
        error = "分析超时，请重试"
    except Exception as exc:  # noqa: BLE001
        logger.error("面试分析出错 run_id=%s error=%s", run_id, type(exc).__name__)
        error = "面试分析失败，请稍后重试"
    async with AsyncSession(bind=bind, expire_on_commit=False) as session:
        await interviews.finish_analysis(
            session, owner, interview_id, run_id, evaluation=evaluation, error=error
        )


async def _enqueue(
    db: AsyncSession,
    owner: UUID,
    interview_id: UUID,
    tasks: BackgroundTasks,
    filename: str | None = None,
    transcript: str | None = None,
    draft_id: UUID | None = None,
) -> InterviewRead:
    row = await interviews.begin_analysis(
        db, owner, interview_id, filename=filename, transcript=transcript, draft_id=draft_id
    )
    tasks.add_task(
        _run_analysis,
        db.bind,
        owner,
        row.id,
        row.run_id,
        row.transcript,
        row.candidate_name,
        row.job_title,
        row.plan_content,
    )
    return InterviewRead.model_validate(row)


@router.post("/{interview_id}/materials", status_code=202)
async def upload(
    db: Db, user: HR, interview_id: UUID, file: UploadFile, tasks: BackgroundTasks
) -> InterviewRead:
    owner = user.id
    await interviews.get_interview(db, owner, interview_id)
    await db.rollback()
    filename, transcript = await resume_files.read_material(file)
    return await _enqueue(db, owner, interview_id, tasks, filename, transcript)


@router.post("/{interview_id}/meeting")
async def create_meeting(
    db: Db, user: HR, interview_id: UUID, payload: MeetingCreate
) -> InterviewRead:
    row = await meetings.create(db, user.id, interview_id, payload.record)
    return InterviewRead.model_validate(row)


@router.post("/{interview_id}/meeting/sync")
async def sync_meeting(db: Db, user: HR, interview_id: UUID) -> InterviewRead:
    return InterviewRead.model_validate(await meetings.sync(db, user.id, interview_id))


async def _transcribe(
    db: AsyncSession, owner: UUID, interview_id: UUID, file: UploadFile | None
) -> InterviewRead:
    row = await interviews.get_interview(db, owner, interview_id)
    if row.draft:
        raise AppError(409, "DRAFT_EXISTS", "请先校对或丢弃已有的转写草稿")
    meeting = row.meeting or {}
    meeting_id = meeting.get("meeting_id")
    version = row.updated_at
    await db.rollback()
    if file is not None:
        if not speech.authorized(owner):
            raise AppError(403, "ASR_FORBIDDEN", "当前账号未授权使用云端语音识别")
        source = "media"
        filename, text = await speech.transcribe(file)
    else:
        if not meeting_id:
            raise AppError(409, "MEETING_REQUIRED", "请先关联腾讯会议")
        if not meeting.get("record") or not meeting.get("consent_at"):
            raise AppError(409, "RECORDING_CONSENT_REQUIRED", "本场未确认云录制及转写授权")
        source, filename = "tencent", "腾讯会议逐字稿.txt"
        text = await meetings.client(owner).transcript(meeting_id)
    if not text.strip() or "\x00" in text or len(text) > resume_files.MAX_CHARS:
        raise AppError(422, "INVALID_TRANSCRIPT", "转写正文为空、格式无效或超过 50,000 字")
    row = await interviews.get_interview(db, owner, interview_id, lock=True)
    if row.draft or row.updated_at != version:
        raise AppError(409, "DRAFT_CHANGED", "转写期间面试信息已变更，请刷新并核对")
    row.draft = {
        "id": str(uuid4()),
        "source": source,
        "provider": "dashscope" if source == "media" else None,
        "filename": filename,
        "text": text.strip(),
        "created_at": datetime.now(UTC).isoformat(),
    }
    return InterviewRead.model_validate(await interviews._save(db, row))


@router.post("/{interview_id}/media")
async def transcribe_media(db: Db, user: HR, interview_id: UUID, file: UploadFile) -> InterviewRead:
    return await _transcribe(db, user.id, interview_id, file)


@router.post("/{interview_id}/transcript/tencent")
async def from_tencent(db: Db, user: HR, interview_id: UUID) -> InterviewRead:
    return await _transcribe(db, user.id, interview_id, None)


@router.post("/{interview_id}/draft/confirm", status_code=202)
async def confirm_draft(
    db: Db, user: HR, interview_id: UUID, payload: DraftConfirm, tasks: BackgroundTasks
) -> InterviewRead:
    return await _enqueue(
        db, user.id, interview_id, tasks, transcript=payload.text.strip(), draft_id=payload.draft_id
    )


@router.delete("/{interview_id}/draft/{draft_id}")
async def discard_draft(db: Db, user: HR, interview_id: UUID, draft_id: UUID) -> InterviewRead:
    row = await interviews.get_interview(db, user.id, interview_id, lock=True)
    if not row.draft or row.draft["id"] != str(draft_id):
        raise AppError(409, "DRAFT_CHANGED", "转写草稿已经变更，请刷新后重试")
    row.draft = None
    return InterviewRead.model_validate(await interviews._save(db, row))


@router.post("/{interview_id}/analyze", status_code=202)
async def analyze(db: Db, user: HR, interview_id: UUID, tasks: BackgroundTasks) -> InterviewRead:
    return await _enqueue(db, user.id, interview_id, tasks)


@router.get("/{interview_id}/evaluation")
async def evaluation(db: Db, user: HR, interview_id: UUID) -> dict:
    row = await interviews.get_interview(db, user.id, interview_id)
    if not row.evaluation:
        raise AppError(409, "EVALUATION_REQUIRED", "暂无面试评价")
    return row.evaluation


@router.patch("/{interview_id}/evaluation")
async def review(db: Db, user: HR, interview_id: UUID, payload: InterviewReview) -> dict:
    return await interviews.review(
        db,
        user.id,
        interview_id,
        [d.model_dump() for d in payload.dimensions],
        payload.note,
        user.username,
        payload.recommendation,
    )
