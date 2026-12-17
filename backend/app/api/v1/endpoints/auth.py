from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Cookie, Depends, Form, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.core.auth import COOKIE_PATH, Db, check_active, current_user, issue_tokens, token_hash
from app.core.errors import AppError
from app.models.identity import RefreshToken, Role, User

router = APIRouter(prefix="/auth", tags=["登录"])
hasher = PasswordHasher()
Username = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=48, pattern=r"^[\w.-]+$")
]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Username
    email: EmailStr
    password: str = Field(min_length=8, max_length=128, pattern=r"\S")
    department: str | None = Field(None, max_length=100)
    employee_id: str | None = Field(None, max_length=64)


class Identity(BaseModel):
    id: UUID
    username: str
    roles: list[str]


class Profile(Identity):
    email: str
    department: str | None
    employee_id: str | None


class Tokens(BaseModel):
    access_token: str
    token_type: str
    expires_in: int


@router.post("/register", status_code=201)
async def register(body: Registration, db: Db) -> Identity:
    role = await db.scalar(select(Role).where(Role.name == "user"))
    if role is None:
        raise AppError(503, "NOT_READY", "新账号的默认标记尚未初始化")
    user = User(
        username=body.username,
        email=body.email.lower(),
        employee_id=body.employee_id or None,
        department=body.department,
        roles=[role],
        hashed_password=await run_in_threadpool(hasher.hash, body.password),
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise AppError(409, "ACCOUNT_EXISTS", "用户名、邮箱或员工编号已被使用") from None
    return Identity(id=user.id, username=user.username, roles=[role.name])


@router.post("/login")
async def login(
    response: Response,
    db: Db,
    username: Annotated[str, Form(max_length=48)],
    password: Annotated[str, Form(max_length=128)],
) -> Tokens:
    user = await db.scalar(select(User).where(User.username == username.strip()))
    try:
        if user is None or not await run_in_threadpool(
            hasher.verify, user.hashed_password, password
        ):
            raise AppError(401, "AUTH_INVALID_CREDENTIALS", "用户名或密码错误")
    except VerificationError:
        raise AppError(401, "AUTH_INVALID_CREDENTIALS", "用户名或密码错误") from None
    check_active(user)
    user.last_login_at = datetime.now(UTC)
    return Tokens(**await issue_tokens(db, response, user))


async def lock_token(db: Db, refresh_token: Annotated[str | None, Cookie()] = None):
    if not refresh_token:
        return None
    return await db.scalar(
        select(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash(refresh_token), RefreshToken.revoked_at.is_(None)
        )
        .with_for_update()
    )


Refresh = Annotated[RefreshToken | None, Depends(lock_token)]


@router.post("/refresh")
async def refresh(response: Response, db: Db, token: Refresh) -> Tokens:
    if token is None or token.expires_at <= datetime.now(UTC):
        raise AppError(401, "REFRESH_INVALID", "会话已失效，请重新登录")
    user = check_active(await db.get(User, token.user_id))
    token.revoked_at = datetime.now(UTC)
    return Tokens(**await issue_tokens(db, response, user, token.id))


@router.post("/logout", status_code=204)
async def logout(response: Response, db: Db, token: Refresh):
    if token:
        token.revoked_at = datetime.now(UTC)
        await db.commit()
    response.delete_cookie("refresh_token", path=COOKIE_PATH, httponly=True, samesite="lax")


@router.get("/me")
async def me(user: Annotated[User, Depends(current_user)]) -> Profile:
    return Profile(
        id=user.id,
        username=user.username,
        roles=[r.name for r in user.roles],
        email=user.email,
        department=user.department,
        employee_id=user.employee_id,
    )
