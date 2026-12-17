"""出卷人管理入口与两个匿名考试接口。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query, Response
from pydantic import UUID4, BaseModel

from app.core.auth import Db, current_user
from app.models.identity import User
from app.schemas.exam import PaperIn, SubmitIn
from app.schemas.knowledge import Page
from app.services import exams

Author = Annotated[User, Depends(current_user)]
SaveKey = Annotated[UUID4, Header(alias="Idempotency-Key")]
PageNumber = Annotated[int, Query(ge=1, le=2_147_483_647)]
PageSize = Annotated[int, Query(ge=1, le=100)]
Search = Annotated[str, Query(max_length=200, pattern=r"^[^\x00]*$")]
Department = Annotated[str, Query(max_length=100, pattern=r"^[^\x00]*$")]
ShareToken = Annotated[str, Path(max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]


router = APIRouter(tags=["培训考试"])


class DeletedPaper(BaseModel):
    paper_id: UUID
    deleted: bool = True


class DeletedResult(BaseModel):
    result_id: UUID
    deleted: bool = True


@router.post("/exam-management/papers", status_code=201)
async def create_paper(
    db: Db,
    user: Author,
    key: SaveKey,
    data: PaperIn,
    response: Response,
) -> exams.PaperDetail:
    paper, created = await exams.save_paper(db, user.id, data, key=key)
    if not created:
        response.status_code = 200
    return paper


@router.get("/exam-management/papers")
async def list_papers(
    db: Db,
    user: Author,
    search: Search = "",
    page: PageNumber = 1,
    size: PageSize = 20,
) -> Page[exams.PaperSummary]:
    return await exams.list_papers(db, user.id, search.strip(), page, size)


@router.get("/exam-management/papers/{paper_id}")
async def get_paper(db: Db, user: Author, paper_id: UUID) -> exams.PaperDetail:
    return await exams.get_paper(db, user.id, paper_id)


@router.put("/exam-management/papers/{paper_id}")
async def update_paper(db: Db, user: Author, paper_id: UUID, data: PaperIn) -> exams.PaperDetail:
    paper, _ = await exams.save_paper(db, user.id, data, paper_id=paper_id)
    return paper


@router.delete("/exam-management/papers/{paper_id}")
async def delete_paper(db: Db, user: Author, paper_id: UUID) -> DeletedPaper:
    await exams.delete_paper(db, user.id, paper_id)
    return DeletedPaper(paper_id=paper_id)


@router.get("/share/exams/{token}")
async def shared_exam(db: Db, token: ShareToken) -> exams.SharedPaper:
    return await exams.share(db, token)


@router.post("/share/exams/{token}/submit")
async def submit_exam(db: Db, token: ShareToken, data: SubmitIn) -> exams.Receipt:
    return await exams.submit(db, token, data)


@router.get("/exam-management/results")
async def list_results(
    db: Db,
    user: Author,
    exam_id: UUID | None = None,
    department: Department = "",
    search: Search = "",
    page: PageNumber = 1,
    size: PageSize = 20,
) -> Page[exams.ResultSummary]:
    return await exams.list_results(
        db, user.id, exam_id, department.strip(), search.strip(), page, size
    )


@router.get("/exam-management/results/export")
async def export_results(
    db: Db,
    user: Author,
    exam_id: UUID | None = None,
    department: Department = "",
    search: Search = "",
) -> Response:
    data = await exams.export_results(db, user.id, exam_id, department.strip(), search.strip())
    return Response(
        data,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="exam-results.csv"'},
    )


@router.get("/exam-management/results/{result_id}")
async def get_result(db: Db, user: Author, result_id: UUID) -> exams.ResultDetail:
    return await exams.get_result(db, user.id, result_id)


@router.delete("/exam-management/results/{result_id}")
async def delete_result(db: Db, user: Author, result_id: UUID) -> DeletedResult:
    await exams.delete_result(db, user.id, result_id)
    return DeletedResult(result_id=result_id)
