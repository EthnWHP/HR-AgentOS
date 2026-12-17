from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.core.auth import Db, current_user
from app.core.errors import AppError
from app.models.identity import User
from app.schemas.stats import Dashboard
from app.services.stats import dashboard, export_csv

router = APIRouter(prefix="/stats", tags=["运营分析"])


async def report(
    db: Db, user: Annotated[User, Depends(current_user)], days: int = Query(7)
) -> Dashboard:
    if days not in (7, 30, 90):
        raise AppError(422, "INVALID_INPUT", "统计周期仅支持 7、30 或 90 天")
    return await dashboard(db, user, days)


@router.get("/dashboard")
async def overview(data: Annotated[Dashboard, Depends(report)]) -> Dashboard:
    return data


@router.get(
    "/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
async def export(data: Annotated[Dashboard, Depends(report)]) -> Response:
    filename = f"hr-stats-{data.start_date}-{data.end_date}.csv"
    return Response(
        export_csv(data),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
