"""招聘专页的正式资源接口。岗位及标准的所有者取自登录身份。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import UUID4

from app.core.auth import Db as DB
from app.core.auth import current_user
from app.models.identity import User
from app.schemas.recruitment import (
    CriteriaCreate,
    CriteriaRead,
    DeleteReport,
    JobCreate,
    JobPage,
    JobRead,
    JobStatus,
    JobUpdate,
    NoCriteria,
)
from app.services import recruitment as service

router = APIRouter(tags=["岗位与评分标准"])
HR = Annotated[User, Depends(current_user)]
SaveKey = Annotated[UUID4, Header(alias="Idempotency-Key")]


@router.post("/job-descriptions", status_code=201)
async def create_job(
    payload: JobCreate, key: SaveKey, db: DB, user: HR, response: Response
) -> JobRead:
    job, created = await service.create_job(db, user.id, payload, key)
    if not created:
        response.status_code = 200
    return job


@router.get("/job-descriptions")
async def list_jobs(
    db: DB,
    user: HR,
    page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: JobStatus | None = None,
    search: Annotated[str, Query(max_length=200, pattern=r"^[^\x00]*$")] = "",
) -> JobPage:
    return await service.list_jobs(db, user.id, page, size, status, search.strip())


@router.get("/job-descriptions/{job_id}")
async def get_job(job_id: UUID, db: DB, user: HR) -> JobRead:
    return await service.get_job(db, user.id, job_id)


@router.put("/job-descriptions/{job_id}")
async def update_job(job_id: UUID, payload: JobUpdate, db: DB, user: HR) -> JobRead:
    return await service.update_job(db, user.id, job_id, payload)


@router.delete("/job-descriptions/{job_id}")
async def delete_job(job_id: UUID, db: DB, user: HR) -> DeleteReport:
    return await service.delete_job(db, user.id, job_id)


@router.post("/scoring-criteria", status_code=201)
async def save_criteria(
    payload: CriteriaCreate, key: SaveKey, db: DB, user: HR, response: Response
) -> CriteriaRead:
    criteria, created = await service.save_criteria(db, user.id, payload, key)
    if not created:
        response.status_code = 200
    return criteria


@router.get("/scoring-criteria/{criteria_id}")
async def get_criteria(criteria_id: UUID, db: DB, user: HR) -> CriteriaRead:
    return await service.get_criteria(db, user.id, criteria_id)


@router.get("/job-descriptions/{job_id}/scoring-criteria")
async def latest_criteria(job_id: UUID, db: DB, user: HR) -> CriteriaRead | NoCriteria:
    return await service.latest_criteria(db, user.id, job_id)
