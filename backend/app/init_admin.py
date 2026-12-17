"""兼容旧脚本的建号工具。admin 仅为历史标记，不授予额外权限。"""

import asyncio
from getpass import getpass

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.auth import Registration, hasher
from app.core.db import Session, engine
from app.models.identity import Role, User, user_roles


async def initialize(db: AsyncSession, account: Registration) -> bool:
    role = await db.scalar(select(Role).where(Role.name == "admin").with_for_update())
    if not role:
        raise ValueError("请先执行数据库迁移")
    if await db.scalar(
        select(user_roles.c.user_id).where(user_roles.c.role_id == role.id).limit(1)
    ):
        return False
    user = User(
        username=account.username,
        email=account.email.lower(),
        roles=[role],
        hashed_password=await asyncio.to_thread(hasher.hash, account.password),
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ValueError("用户名或邮箱已占用，请使用独立的新账号") from None
    return True


async def main():
    try:
        username = input("新账号用户名 ").strip()
        email = input("账号邮箱 ").strip()
        password = getpass("新密码（至少 8 位） ")
        if password != getpass("请再输入一次密码 "):
            raise ValueError("两次密码不一致")
        account = Registration(username=username, email=email, password=password)
        async with Session() as db:
            created = await initialize(db, account)
        print(
            "已创建兼容账号，权限与其他账号相同。"
            if created
            else "已有带 admin 标记的账号，不重复创建。"
        )
    except ValidationError:
        raise SystemExit("请检查用户名、邮箱格式和密码长度") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
