"""通过 ASGI 入口和真实 PostgreSQL 验证保存、权限、版本及回滚。"""

import asyncio
from hashlib import sha256
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.recruitment import IdempotencyKey, ScoringCriteria

JOBS = "/api/v1/job-descriptions"
CRITERIA = "/api/v1/scoring-criteria"
JD = {
    "title": "BI 工程师",
    "location": "上海",
    "salary": "20-30K",
    "experience": "3 年",
    "education": "本科",
    "content": "  # 岗位职责\n\n建设指标体系。\n",
}
RUBRIC = "总分：100 分\n- 技能 40%\n- 经验 30%\n- 教育 15%\n- 项目 15%\n"


def key():
    return {"Idempotency-Key": str(uuid4())}


async def create_job(client):
    response = await client.post(JOBS, json=JD, headers=key())
    assert response.status_code == 201, response.text
    return response.json()


def criteria(job, content=RUBRIC):
    return {"job_description_id": job["id"], "content": content}


async def test_job_and_criteria_round_trip(client):
    job = await create_job(client)
    path = f"{JOBS}/{job['id']}"
    by_job = f"{path}/scoring-criteria"
    assert job["content"] == JD["content"]
    assert job["status"] == "draft" and not job["has_criteria"]
    assert (await client.get(by_job)).json() == {"criteria": None}

    response = await client.post(CRITERIA, json=criteria(job), headers=key())
    assert response.status_code == 201, response.text
    first = response.json()
    assert first["status"] == "active" and first["version"] == 1
    assert first["stats"]["detected_total"] == 100 and first["stats"]["detected_dimensions"] == 4
    assert first["id"] != job["id"] == first["job_description_id"]
    assert first["content_hash"] == sha256(RUBRIC.encode()).hexdigest()
    assert (await client.get(by_job)).json() == first
    assert (await client.get(f"{CRITERIA}/{first['id']}")).json() == first

    changed = (await client.put(path, json={**JD, "content": "维护数据指标"})).json()
    assert changed["id"] == job["id"] and changed["content"] == "维护数据指标"
    assert changed["has_criteria"] and changed["status"] == "draft"
    assert (await client.get(path)).json() == changed
    assert (await client.get(JOBS)).json() == {
        "items": [changed],
        "page": 1,
        "size": 20,
        "total": 1,
    }

    second = (
        await client.post(CRITERIA, json=criteria(job, RUBRIC + "复核"), headers=key())
    ).json()
    assert second["version"] == 2 and second["id"] != first["id"]
    assert (await client.get(by_job)).json() == second
    assert (await client.get(f"{CRITERIA}/{first['id']}")).json()["status"] == "archived"
    deleted = (await client.delete(path)).json()
    assert not deleted["failed"]
    assert [item["id"] for item in deleted["deleted"]] == [first["id"], second["id"], job["id"]]
    for url in (path, by_job, f"{CRITERIA}/{first['id']}", f"{CRITERIA}/{second['id']}"):
        assert (await client.get(url)).status_code == 404


async def test_job_pagination_search_and_status(client):
    first = await create_job(client)
    second = await create_job(client)
    assert first["id"] != second["id"]
    path = f"{JOBS}/{first['id']}"
    published = (await client.put(path, json={**JD, "status": "published"})).json()
    assert published["status"] == "published"
    assert (await client.get(JOBS, params={"status": "published"})).json()["items"] == [published]
    assert (await client.get(JOBS, params={"status": "draft"})).json()["items"] == [second]
    for search, total in (("bi", 2), ("上海", 2), ("%", 0), ("_", 0)):
        result = await client.get(JOBS, params={"page": 2, "size": 1, "search": search})
        assert result.json()["total"] == total
        assert len(result.json()["items"]) == min(total, 1)
    archived = (await client.put(path, json={**JD, "status": "archived"})).json()
    assert archived["status"] == "archived"
    assert (await client.put(path, json={**JD, "status": "draft"})).status_code == 409
    assert (await client.get(path)).json() == archived


async def test_validation_never_writes_bad_payloads(client):
    for fields in (
        {"title": "   "},
        {"title": "岗" * 201},
        {"content": "\t\n"},
        {"location": "\x00"},
        {"content": "x" * 50_001},
        {"owner_id": str(uuid4())},
        {"status": "published"},
    ):
        result = await client.post(JOBS, json={**JD, **fields}, headers=key())
        assert result.status_code == 422 and result.json()["request_id"]
    for headers in ({}, {"Idempotency-Key": str(UUID(int=0))}):
        assert (await client.post(JOBS, json=JD, headers=headers)).status_code == 422
    for params in ({"size": 0}, {"size": 101}, {"page": 0}, {"status": "rejected"}):
        assert (await client.get(JOBS, params=params)).status_code == 422
    assert (await client.get(JOBS)).json()["total"] == 0
    job = await create_job(client)
    payload = criteria(job, "总分 80\n技能 30分\n学历 30分\n项目 20分")
    result = await client.post(CRITERIA, json=payload, headers=key())
    assert result.status_code == 422 and result.json()["code"] == "CONTENT_BELOW_THRESHOLD"
    assert result.json()["details"]["detected_total"] == 80
    assert result.json()["details"]["detected_dimensions"] == 3
    assert (await client.get(f"{JOBS}/{job['id']}/scoring-criteria")).json() == {"criteria": None}


async def test_owner_isolation(client, other_client):
    job = await create_job(client)
    path = f"{JOBS}/{job['id']}"
    active = (await client.post(CRITERIA, json=criteria(job), headers=key())).json()
    assert (await other_client.get(JOBS)).json()["total"] == 0
    requests = [
        await other_client.get(path),
        await other_client.get(f"{path}/scoring-criteria"),
        await other_client.get(f"{CRITERIA}/{active['id']}"),
        await other_client.put(path, json=JD),
        await other_client.post(CRITERIA, json=criteria(job), headers=key()),
        await other_client.delete(path),
    ]
    for response in requests:
        assert response.status_code == 404 and response.json()["code"] == "NOT_FOUND"
        assert JD["title"] not in response.text
    assert (await client.get(f"{path}/scoring-criteria")).json() == active


async def test_concurrent_save_keys_and_versions(client, other_client):
    headers = key()
    responses = await asyncio.gather(
        *(client.post(JOBS, json=JD, headers=headers) for _ in range(2))
    )
    assert sorted(r.status_code for r in responses) == [200, 201]
    job = responses[0].json()
    assert job == responses[1].json()
    assert (await client.get(JOBS)).json()["total"] == 1
    other = await other_client.post(JOBS, json=JD, headers=headers)
    assert other.status_code == 201 and other.json()["id"] != job["id"]

    saved = await client.post(CRITERIA, json=criteria(job), headers=headers)
    retry = await client.post(CRITERIA, json=criteria(job), headers=headers)
    assert saved.status_code == 201 and retry.status_code == 200 and saved.json() == retry.json()
    same_title = await create_job(client)
    conflict = await client.post(CRITERIA, json=criteria(same_title), headers=headers)
    assert conflict.status_code == 409
    assert (await client.get(f"{JOBS}/{same_title['id']}/scoring-criteria")).json() == {
        "criteria": None
    }
    responses = await asyncio.gather(
        *(
            client.post(CRITERIA, json=criteria(job, RUBRIC + str(i)), headers=key())
            for i in range(2)
        )
    )
    assert sorted(r.json()["version"] for r in responses) == [2, 3]
    latest = (await client.get(f"{JOBS}/{job['id']}/scoring-criteria")).json()
    assert latest["version"] == 3 and latest["status"] == "active"


async def test_delayed_replay_never_undoes_edit_or_deletion(client):
    headers = key()
    job = (await client.post(JOBS, json=JD, headers=headers)).json()
    path = f"{JOBS}/{job['id']}"
    edited = await client.put(path, json={**JD, "content": "修改后的岗位正文"})
    replay = await client.post(JOBS, json=JD, headers=headers)
    assert replay.status_code == 200 and replay.json() == edited.json()
    assert (await client.delete(path)).status_code == 200
    assert (await client.post(JOBS, json=JD, headers=headers)).status_code == 404
    assert (await client.get(JOBS)).json()["total"] == 0


@pytest.mark.parametrize("with_previous", [False, True])
async def test_second_save_failure_and_retry(client, db, with_previous):
    job = await create_job(client)
    by_job = f"{JOBS}/{job['id']}/scoring-criteria"
    previous = {"criteria": None}
    if with_previous:
        previous = (await client.post(CRITERIA, json=criteria(job), headers=key())).json()
    headers = key()
    payload = criteria(job, RUBRIC + "补充说明")
    # 到达 commit 时新版、旧版归档、幂等键已实际写入同一个尚未提交的事务。
    with patch.object(AsyncSession, "commit", side_effect=SQLAlchemyError("synthetic-error")):
        failure = await client.post(CRITERIA, json=payload, headers=headers)
    assert failure.status_code == 503 and "synthetic-error" not in failure.text
    assert failure.json()["details"] == {"saved_jd": True, "criteria_saved": False}
    assert (await client.get(by_job)).json() == previous
    assert not await db.scalar(
        select(IdempotencyKey.id).where(IdempotencyKey.key == UUID(headers["Idempotency-Key"]))
    )
    saved = await client.post(CRITERIA, json=payload, headers=headers)
    assert saved.status_code == 201 and saved.json()["version"] == 1 + with_previous
    replay = await client.post(CRITERIA, json=payload, headers=headers)
    assert replay.status_code == 200 and saved.json() == replay.json()
    assert (await client.get(JOBS)).json()["total"] == 1
    assert (
        await db.scalar(
            select(func.count())
            .select_from(ScoringCriteria)
            .where(ScoringCriteria.job_description_id == UUID(job["id"]))
        )
        == 1 + with_previous
    )


async def test_delete_failure_rolls_back_and_reports_all_resources(client):
    job = await create_job(client)
    path = f"{JOBS}/{job['id']}"
    active = (await client.post(CRITERIA, json=criteria(job), headers=key())).json()
    with patch.object(AsyncSession, "commit", side_effect=SQLAlchemyError("synthetic-error")):
        result = await client.delete(path)
    assert result.status_code == 409 and result.json()["code"] == "DELETE_FAILED"
    report = result.json()["details"]
    assert report["deleted"] == []
    assert [item["id"] for item in report["failed"]] == [active["id"], job["id"]]
    assert "synthetic-error" not in result.text
    assert (await client.get(f"{path}/scoring-criteria")).json() == active
    assert (await client.delete(path)).status_code == 200
