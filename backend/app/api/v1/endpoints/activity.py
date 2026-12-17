"""个人活动与本人全部业务待办。"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.core.auth import Db, current_user
from app.models.identity import User
from app.services import activity

router = APIRouter(prefix="/stats", tags=["运营与数据分析"])


class Activity(BaseModel):
    id: str
    kind: activity.Kind
    title: str
    description: str
    created_at: datetime
    route: str
    params: dict[str, str]


class ActivityPage(BaseModel):
    items: list[Activity]
    total: int
    page: int
    size: int
    unavailable: list[str]


class Notification(BaseModel):
    kind: str
    title: str
    count: int
    route: str
    params: dict[str, str]


class Notifications(BaseModel):
    items: list[Notification]
    total: int
    unavailable: list[str]


@router.get("/recent-activities", response_model=ActivityPage)
async def recent_activities(
    db: Db,
    user: Annotated[User, Depends(current_user)],
    page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 4,
    kind: activity.Kind | None = None,
):
    return await activity.recent_activities(db, user.id, page, size, kind)


@router.get("/notifications", response_model=Notifications)
async def notifications(db: Db, user: Annotated[User, Depends(current_user)]):
    return await activity.notifications(db, user.id)
