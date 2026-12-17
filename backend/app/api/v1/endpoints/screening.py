"""筛选和面试准备。评分依据、候选人和原件都由后端按登录身份取用。"""

from datetime import date
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Form, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.api.v1.endpoints.generation import generation_stream
from app.api.v1.endpoints.recruitment import HR, SaveKey
from app.core.auth import Db
from app.core.errors import AppError
from app.schemas.recruitment import CriteriaRead, ShortText
from app.schemas.screening import (
    Decision,
    EvaluationPage,
    EvaluationRead,
    ExportRequest,
    PlanRead,
    PlanRequest,
    PlanSave,
    Status,
)
from app.services import recruitment, resume_files, screening, screening_ai

router = APIRouter(tags=["简历筛选与面试方案"])


@router.post("/resume-evaluations", status_code=201)
async def evaluate(
    db: Db,
    user: HR,
    file: UploadFile,
    job_description_id: Annotated[UUID, Form()],
    use_default: Annotated[bool, Form()] = False,
) -> EvaluationRead:
    owner = user.id
    job = await recruitment.get_job(db, owner, job_description_id)
    criteria = await recruitment.latest_criteria(db, owner, job.id)
    if not isinstance(criteria, CriteriaRead) and not use_default:
        raise AppError(409, "CRITERIA_REQUIRED", "请先制定岗位评分标准，或明确选择通用标准")
    # 两个读取函数返回独立的 Pydantic 快照。在文件处理与模型推理时释放连接。
    await db.rollback()
    row = await screening.evaluate_document(
        db,
        owner,
        job,
        criteria if isinstance(criteria, CriteriaRead) else None,
        await resume_files.read_resume(file),
    )
    return EvaluationRead.model_validate(row)


@router.get("/resume-evaluations")
async def list_evaluations(
    db: Db,
    user: HR,
    page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: Status | None = None,
    search: ShortText = "",
    job_description_id: UUID | None = None,
    min_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> EvaluationPage:
    rows, total = await screening.list_evaluations(
        db,
        user.id,
        page=page,
        size=size,
        status=status,
        search=search,
        job_description_id=job_description_id,
        min_score=min_score,
        start_date=start_date,
        end_date=end_date,
    )
    return EvaluationPage(items=rows, total=total, page=page, size=size)


@router.post("/resume-evaluations/export-zip")
async def export_zip(payload: ExportRequest, db: Db, user: HR) -> Response:
    entries = await screening.get_files(db, user.id, payload.ids)
    await db.rollback()
    archive = await run_in_threadpool(resume_files.build_zip, entries)
    return Response(
        archive,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="resumes.zip"'},
    )


@router.get("/resume-evaluations/{evaluation_id}/file")
async def download(evaluation_id: UUID, db: Db, user: HR) -> Response:
    ((_, filename, raw),) = await screening.get_files(db, user.id, [evaluation_id])
    if not raw:
        raise AppError(404, "FILE_MISSING", "简历原件缺失，仍可查看评价与提取的正文")
    return Response(
        raw,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/resume-evaluations/{evaluation_id}")
async def detail(evaluation_id: UUID, db: Db, user: HR) -> EvaluationRead:
    return EvaluationRead.model_validate(await screening.get_evaluation(db, user.id, evaluation_id))


@router.patch("/resume-evaluations/{evaluation_id}/status")
async def decide(evaluation_id: UUID, payload: Decision, db: Db, user: HR) -> EvaluationRead:
    row = await screening.set_status(db, user.id, evaluation_id, payload.status)
    return EvaluationRead.model_validate(row)


@router.delete("/resume-evaluations/{evaluation_id}", status_code=204)
async def delete_evaluation(evaluation_id: UUID, db: Db, user: HR):
    await screening.delete_evaluation(db, user.id, evaluation_id)


@router.post("/recruitment/interview-plans/generate", response_class=StreamingResponse)
async def generate_plan(payload: PlanRequest, db: Db, user: HR, request: Request):
    row = await screening.get_evaluation(db, user.id, payload.resume_evaluation_id)
    if row.status != "interview":
        raise AppError(409, "INTERVIEW_REQUIRED", "请先将候选人标为面试")
    chunks = screening_ai.generate_plan(row.resume_text, row.jd_content)
    return generation_stream(request, chunks, branch=4)


@router.post("/interview-plans", status_code=201)
async def save_plan(payload: PlanSave, key: SaveKey, db: Db, user: HR) -> PlanRead:
    stats = screening_ai.check_plan(payload.content)
    plan = await screening.save_plan(
        db, user.id, payload.resume_evaluation_id, payload.content, stats["question_count"], key
    )
    return PlanRead.model_validate(plan)


@router.get("/interview-plans")
async def plans_for(resume_evaluation_id: UUID, db: Db, user: HR) -> list[PlanRead]:
    plan = await screening.plan_for(db, user.id, resume_evaluation_id)
    return [PlanRead.model_validate(plan)] if plan else []


@router.get("/interview-plans/{plan_id}")
async def plan_detail(plan_id: UUID, db: Db, user: HR) -> PlanRead:
    return PlanRead.model_validate(await screening.get_plan(db, user.id, plan_id))


@router.delete("/interview-plans/{plan_id}", status_code=204)
async def delete_plan(plan_id: UUID, db: Db, user: HR):
    await screening.delete_plan(db, user.id, plan_id)
