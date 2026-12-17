from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated
from uuid import UUID, uuid4

import jwt
from fastapi import Depends, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.errors import AppError
from app.models.identity import RefreshToken, User

# 身份校验完成、生成接口返回 StreamingResponse 后即可释放数据库连接。
Db = Annotated[AsyncSession, Depends(get_db, scope="function")]
ACCESS_SECONDS = 30 * 60
REFRESH_SECONDS = 7 * 86400
COOKIE_PATH = "/api/v1/auth"


def token_hash(token: str):
    return sha256(token.encode()).hexdigest()


def check_active(user: User | None) -> User:
    if not user:
        raise AppError(401, "TOKEN_EXPIRED", "请重新登录")
    if not user.is_active:
        raise AppError(401, "ACCOUNT_DISABLED", "账号已停用")
    return user


# 所有业务共用登录和账号状态校验，各接口另行检查资源归属。
async def current_user(
    db: Db,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
) -> User:
    try:
        payload = jwt.decode(
            credentials.credentials if credentials else "",
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
        user_id = UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise AppError(401, "TOKEN_EXPIRED", "登录已失效，请重新登录") from None
    return check_active(await db.get(User, user_id))


async def issue_tokens(
    db: AsyncSession, response: Response, user: User, previous: UUID | None = None
):
    now = datetime.now(UTC)
    access = jwt.encode(
        {"sub": str(user.id), "exp": now + timedelta(seconds=ACCESS_SECONDS), "jti": str(uuid4())},
        settings.jwt_secret,
        algorithm="HS256",
    )
    refresh = token_urlsafe(48)
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=token_hash(refresh),
            expires_at=now + timedelta(seconds=REFRESH_SECONDS),
            rotated_from=previous,
        )
    )
    await db.commit()
    response.set_cookie(
        "refresh_token",
        refresh,
        max_age=REFRESH_SECONDS,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": access, "token_type": "bearer", "expires_in": ACCESS_SECONDS}
