"""生成时查询真实数据库，检验保存边界。"""

import json
from uuid import UUID, uuid4

from sqlalchemy import func, select

from app.models.recruitment import JobDescription, ScoringCriteria


def final(response):
    assert response.status_code == 200
    frames = response.text.strip().split("\n\n")
    assert frames[-1].startswith("event: done")
    assert frames[-2].startswith("event: final")
    payload = json.loads(frames[-2].split("data: ")[1])
    assert payload["saved"] is False and "id" not in payload
    return payload["response"]


async def test_generate_is_read_only(client, db):
    req = {"requirement_text": "上海招聘数据分析师，3年经验，本科，熟悉 SQL"}
    owner = UUID((await client.get("/api/v1/auth/me")).json()["id"])
    url = "/api/v1/recruitment/"
    jobs = "/api/v1/job-descriptions"
    data = (await client.post(url + "requirements/parse", json=req)).json()
    assert data["empty_fields"] == ["salary"]
    jd = final(await client.post(url + "jd/generate", json=req))
    assert (
        await db.scalar(
            select(func.count()).select_from(JobDescription).where(JobDescription.owner_id == owner)
        )
        == 0
    )
    created = (
        await client.post(
            jobs,
            json={"title": data["job_title"], "content": jd},
            headers={"Idempotency-Key": str(uuid4())},
        )
    ).json()
    content = final(await client.post(url + "scoring-criteria/generate", json={"jd_content": jd}))
    assert "技能" in content
    assert (
        await db.scalar(
            select(func.count())
            .select_from(ScoringCriteria)
            .where(ScoringCriteria.owner_id == owner)
        )
        == 0
    )
    assert (await client.get(jobs + "/" + created["id"] + "/scoring-criteria")).json() == {
        "criteria": None
    }
