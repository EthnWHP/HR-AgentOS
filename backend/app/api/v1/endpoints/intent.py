"""工作台自然语言入口。只返回导航建议，不发起业务操作。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import Db, current_user
from app.models.identity import User
from app.services.intent import IntentResult, route_query

router = APIRouter(tags=["工作台"])


class IntentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")


@router.post("/intent/route")
async def navigate(
    body: IntentQuery, db: Db, user: Annotated[User, Depends(current_user)]
) -> IntentResult:
    return await route_query(db, user.id, body.text)
