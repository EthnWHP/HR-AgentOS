import secrets
from uuid import UUID, uuid4

from sqlalchemy import select

from app.models.identity import Role, User


async def test_public_routes_and_errors(anonymous):
    assert (await anonymous.get("/api/v1/healthz")).json() == {"status": "ok"}
    assert (await anonymous.get("/api/v1/readyz")).json()["database"] == "ok"
    assert (await anonymous.get("/api/v1/job-descriptions")).status_code == 401
    assert (await anonymous.get("/api/v1/nope")).status_code == 404
    auth = "/api/v1/auth/"
    name = "synthetic_" + uuid4().hex
    login = {"username": name, "password": secrets.token_urlsafe(16)}
    user = {**login, "email": name + "@example.com"}
    invalid = await anonymous.post(auth + "register", json={**user, "roles": ["admin"]})
    assert invalid.status_code == 422 and login["password"] not in invalid.text
    assert invalid.headers["x-request-id"] == invalid.json()["request_id"]
    assert (await anonymous.post(auth + "register", json=user)).json()["roles"] == ["user"]
    assert (await anonymous.post(auth + "register", json=user)).status_code == 409
    assert (
        await anonymous.post(auth + "login", data={**login, "password": "bad"})
    ).status_code == 401


async def test_rotation_and_signout(client):
    path = "/api/v1/auth/"
    first = client.cookies["refresh_token"]
    reply = await client.post(path + "refresh")
    assert reply.status_code == 200 and reply.json()["expires_in"] == 1800
    assert first != client.cookies["refresh_token"] and "HttpOnly" in reply.headers["set-cookie"]
    assert (
        await client.post(path + "refresh", headers={"cookie": "refresh_token=" + first})
    ).status_code == 401
    assert (await client.post(path + "logout")).status_code == 204
    assert (await client.post(path + "refresh")).status_code == 401


async def test_active_account_has_access_with_any_legacy_role_combination(client, db):
    user_id = UUID((await client.get("/api/v1/auth/me")).json()["id"])
    user = await db.get(User, user_id)
    roles = {role.name: role for role in (await db.scalars(select(Role))).all()}
    for names in (["user"], ["admin"], ["user", "admin"], []):
        user.roles = [roles[name] for name in names]
        await db.commit()
        response = await client.get("/api/v1/job-descriptions")
        assert response.status_code == 200 and response.json()["total"] == 0
    user.is_active = False
    await db.commit()
    denied = await client.get("/api/v1/job-descriptions")
    assert denied.status_code == 401 and denied.json()["code"] == "ACCOUNT_DISABLED"
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
