"""从本地 JD 走到候选人和面试方案。使用临时 PostgreSQL、合成文件和模型替身。"""

import json
from io import BytesIO
from unittest.mock import patch
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.dify import DifyClient
from app.core.config import settings
from app.models.identity import Role, User
from app.models.screening import ResumeEvaluation
from app.services import recruitment, screening_ai

JOBS = "/api/v1/job-descriptions"
CRITERIA = "/api/v1/scoring-criteria"
REVIEWS = "/api/v1/resume-evaluations"
EXPORT = f"{REVIEWS}/export-zip"
PLANS = "/api/v1/interview-plans"
GENERATE = "/api/v1/recruitment/interview-plans/generate"
JD = {"title": "数据分析师", "content": "负责经营指标分析，熟练掌握 SQL。"}
RUBRIC = "总分 100 分\n技能 40%\n经验 30%\n教育 15%\n项目 15%"
RESUME = "姓名：陈小林\n应聘：BI 工程师\n工作三年，使用 SQL 建设指标体系。"
ORIGINAL = RESUME.encode()
QUESTIONS = [f"{i}. 请解释第 {i} 个经营指标的统计口径？" for i in range(1, 16)]
PLAN = "\n".join(QUESTIONS)


def key():
    return {"Idempotency-Key": str(uuid4())}


@pytest.fixture
async def job_id(client):
    response = await client.post(JOBS, json=JD, headers=key())
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
async def criteria(client, job_id):
    data = {"job_description_id": job_id, "content": RUBRIC}
    response = await client.post(CRITERIA, json=data, headers=key())
    assert response.status_code == 201
    return response.json()


async def upload(client, job_id, filename="简历.txt", content=ORIGINAL, **options):
    return await client.post(
        REVIEWS,
        data={"job_description_id": job_id, **options},
        files={"file": (filename, content, "application/octet-stream")},
    )


@pytest.fixture
async def pending(client, criteria):
    response = await upload(client, criteria["job_description_id"])
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending"
    return response.json()["id"]


@pytest.fixture
async def interview(client, pending):
    response = await client.patch(f"{REVIEWS}/{pending}/status", json={"status": "interview"})
    assert response.status_code == 200 and response.json()["status"] == "interview"
    return {"resume_evaluation_id": pending}


def last_event(response, event):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = response.text.strip().split("\n\n")
    assert frames[-1].startswith("event: done")
    assert frames[-2].startswith(f"event: {event}"), frames[-2]
    return json.loads(frames[-2].partition("data: ")[2])


async def test_evaluation_and_plan_use_same_snapshot(client, job_id, criteria, monkeypatch):
    # 按分项满分之和归一化。原始分数 88，分项满分 110，最终展示 80。
    metrics = [
        {"name": "技能", "score": 40, "max": 50, "reason": "有 SQL 项目"},
        {"name": "经验", "score": 48, "max": 60, "reason": "三年相关经历"},
    ]
    result = {
        "name": "陈小林",
        "position": "BI 工程师",
        "evaluation_metrics": metrics,
        "total_score": 88,
    }

    async def fake(self, branch, query, *, inputs, stream=True):
        if branch == 3:
            assert not stream and query == RUBRIC
            assert inputs == {"jianli": RESUME, "jobName": JD["title"]}
            yield json.dumps(result, ensure_ascii=False)
        else:
            assert branch == 4 and stream
            assert inputs == {"jianli": RESUME, "jd": JD["content"]}
            yield PLAN[:30]
            yield PLAN[30:]

    monkeypatch.setattr(DifyClient, "generate", fake)
    monkeypatch.setattr(settings, "dify_mode", "live")
    # 即使勾选了通用标准，有启用版本的岗位仍须使用自己的标准。
    created = await upload(client, job_id, use_default="true")
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["candidate_position"] == "BI 工程师" and row["job_title"] == JD["title"]
    assert row["candidate_name"] == "陈小林" and row["metrics"] == metrics
    assert row["model_score"] == 88 and row["total_score"] == 80 and row["status"] == "pending"
    assert row["criteria_id"] == criteria["id"] and row["criteria_version"] == 1
    assert row["criteria_content"] == RUBRIC and row["resume_text"] == RESUME
    assert row["jd_content"] == JD["content"] and row["job_description_id"] == job_id
    assert "file_bytes" not in row and "owner_id" not in row

    # 评分后修改原始资料，已归档的规则和旧 JD 仍能复核，生成使用该次评价的快照。
    changed = {"job_description_id": job_id, "content": RUBRIC + "\n新标准"}
    assert (await client.post(CRITERIA, json=changed, headers=key())).json()["version"] == 2
    change_jd = await client.put(f"{JOBS}/{job_id}", json={**JD, "content": "新岗位职责"})
    assert change_jd.status_code == 200
    path = f"{REVIEWS}/{row['id']}"
    assert (await client.get(path)).json() == row
    assert (await client.patch(f"{path}/status", json={"status": "interview"})).status_code == 200
    data = {"resume_evaluation_id": row["id"]}
    outcome = last_event(await client.post(GENERATE, json=data), "final")
    assert outcome["response"] == PLAN and outcome["stats"]["question_count"] == 15
    assert outcome["saved"] is False and (await client.get(PLANS, params=data)).json() == []


async def test_default_requires_explicit_consent(client, job_id):
    with patch.object(screening_ai, "evaluate_resume") as evaluate:
        missing = await upload(client, job_id)
        assert missing.status_code == 409 and missing.json()["code"] == "CRITERIA_REQUIRED"
        # 明示同意也不能把数据库故障误认为没有标准。
        with patch.object(recruitment, "latest_criteria", side_effect=SQLAlchemyError()):
            failed = await upload(client, job_id, use_default="true")
            assert failed.status_code == 503
        evaluate.assert_not_called()
    assert (await client.get(REVIEWS)).json()["total"] == 0
    fallback = await upload(client, job_id, use_default="true")
    assert fallback.status_code == 201
    data = fallback.json()
    assert data["criteria_content"] == screening_ai.DEFAULT_CRITERIA
    assert data["criteria_id"] is None and data["criteria_version"] is None
    assert data["mode"] == "demo" and data["metrics"]


async def test_bad_uploads_and_failed_scores_leave_no_records(client, db, criteria, monkeypatch):
    job = criteria["job_description_id"]
    with patch.object(screening_ai, "evaluate_resume") as evaluate:
        for name, blob, expected in (
            ("简历.jpg", ORIGINAL, 422),
            ("空文件.txt", b"   ", 422),
            ("超限.txt", b"x" * (10 * 1024 * 1024 + 1), 413),
        ):
            assert (await upload(client, job, name, blob)).status_code == expected
        evaluate.assert_not_called()

    async def fake(self, *args, **kwargs):
        yield answer

    monkeypatch.setattr(DifyClient, "generate", fake)
    monkeypatch.setattr(settings, "dify_mode", "live")
    for answer in (
        "invalid-response",
        '{"evaluation_metrics":[],"total_score":55}',
        '{"evaluation_metrics":[{"name":"项目"}],"total_score":"bad"}',
    ):
        failure = await upload(client, job)
        assert failure.status_code == 502 and failure.json()["code"] == "EVALUATION_INVALID"
        assert answer not in failure.text and RESUME not in failure.text
    # bytea 原件与评价位于同一行，查库排除 HTTP 列表遗漏失败记录的可能。
    assert not await db.scalar(
        select(ResumeEvaluation.id).where(ResumeEvaluation.job_description_id == UUID(job))
    )


async def test_history_status_search_and_paging(client, interview, job_id):
    rejected = (await upload(client, job_id, "应聘材料.MD")).json()["id"]
    path = f"{REVIEWS}/{rejected}"
    assert (await client.patch(f"{path}/status", json={"status": "rejected"})).status_code == 200
    assert (await client.patch(f"{path}/status", json={"status": "unknown"})).status_code == 422
    assert (await client.get(path)).json()["status"] == "rejected"
    for status, expected in (
        ("interview", interview["resume_evaluation_id"]),
        ("rejected", rejected),
    ):
        page = (await client.get(REVIEWS, params={"status": status, "size": 1})).json()
        assert page["total"] == page["size"] == page["page"] == 1
        assert page["items"][0]["id"] == expected and "resume_text" not in page["items"][0]
    queries = [
        ({"page": 2, "size": 1}, 2, 1),
        ({"status": "pending"}, 0, 0),
        ({"search": "应聘材料"}, 1, 1),
        ({"search": "%"}, 0, 0),
        ({"job_description_id": job_id, "min_score": 0}, 2, 2),
        ({"job_description_id": str(uuid4())}, 0, 0),
        ({"end_date": "2000-01-01"}, 0, 0),
    ]
    for params, total, size in queries:
        data = (await client.get(REVIEWS, params=params)).json()
        assert data["total"] == total and len(data["items"]) == size
    for params in ({"size": 101}, {"page": 0}, {"status": "archived"}, {"min_score": -1}):
        assert (await client.get(REVIEWS, params=params)).status_code == 422


async def test_search_sees_records_beyond_first_hundred(client, pending, db):
    # 验证搜索能找到前 100 条以外的记录。批量写入较新的 100 条测试记录，避免逐件评分。
    base = select(ResumeEvaluation.__table__).where(ResumeEvaluation.id == UUID(pending))
    sample = (await db.execute(base)).mappings().one()
    fields = {k: v for k, v in sample.items() if k not in {"id", "created_at", "updated_at"}}
    rows = [{**fields, "filename": f"test-{i}.txt"} for i in range(100)]
    await db.execute(insert(ResumeEvaluation), rows)
    await db.commit()

    first = (await client.get(REVIEWS, params={"size": 100})).json()
    assert first["total"] == 101 and len(first["items"]) == 100
    assert pending not in {item["id"] for item in first["items"]}
    for params in ({"page": 2, "size": 100}, {"search": "简历.txt"}):
        data = (await client.get(REVIEWS, params=params)).json()
        assert [item["id"] for item in data["items"]] == [pending]


async def test_download_export_and_missing_original(client, pending, job_id, db):
    original = await client.get(f"{REVIEWS}/{pending}/file")
    assert original.content == ORIGINAL
    assert original.headers["content-disposition"].startswith("attachment")
    second = (await upload(client, job_id, content=b"another candidate")).json()["id"]
    ids = {"ids": [pending, second]}
    archive = await client.post(EXPORT, json=ids)
    assert archive.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(archive.content)) as z:
        assert len(set(z.namelist())) == 2
        assert {z.read(file) for file in z.namelist()} == {original.content, b"another candidate"}
    for values in ([], [str(uuid4()) for _ in range(51)]):
        assert (await client.post(EXPORT, json={"ids": values})).status_code == 422

    await db.execute(
        update(ResumeEvaluation).where(ResumeEvaluation.id == UUID(second)).values(file_bytes=None)
    )
    await db.commit()
    assert (await client.get(f"{REVIEWS}/{second}/file")).status_code == 404
    with ZipFile(BytesIO((await client.post(EXPORT, json=ids)).content)) as z:
        assert len(z.namelist()) == 2 and "缺失附件.txt" in z.namelist()
        assert second in z.read("缺失附件.txt").decode()
        assert original.content in [z.read(file) for file in z.namelist()]


async def test_pending_candidate_cannot_generate_or_save(client, pending):
    data = {"resume_evaluation_id": pending}
    with patch.object(screening_ai, "generate_plan") as generate:
        assert (await client.post(GENERATE, json=data)).status_code == 409
        generate.assert_not_called()
    saved = await client.post(PLANS, json={**data, "content": PLAN}, headers=key())
    assert saved.status_code == 409
    assert (await client.get(PLANS, params=data)).json() == []


async def test_plan_count_checked_at_stream_end_and_again_on_save(client, interview, monkeypatch):
    short = "\n".join(QUESTIONS[:14])
    structured = "说明\n```json\n" + json.dumps({"questions": QUESTIONS}) + "\n```"

    async def generate(*args):
        yield body

    monkeypatch.setattr(screening_ai, "generate_plan", generate)
    body = short
    rejected = last_event(await client.post(GENERATE, json=interview), "error")
    assert rejected["code"] == "CONTENT_BELOW_THRESHOLD"
    assert rejected["details"]["question_count"] == 14
    saved = await client.post(PLANS, json={**interview, "content": short}, headers=key())
    assert saved.status_code == 422 and saved.json()["details"]["question_count"] == 14
    assert (await client.get(PLANS, params=interview)).json() == []

    body = structured
    result = last_event(await client.post(GENERATE, json=interview), "final")
    assert result["stats"] == {"question_count": 15, "method": "structured"}
    assert result["response"] == structured and result["saved"] is False
    response = await client.post(PLANS, json={**interview, "content": body}, headers=key())
    assert response.status_code == 201
    assert response.json()["question_count"] == 15 and response.json()["content"] == body


async def test_save_retry_edit_and_delete_plan(client, interview):
    generated = last_event(await client.post(GENERATE, json=interview), "final")
    assert generated["stats"]["question_count"] >= 15
    payload = {**interview, "content": generated["response"]}
    assert (await client.post(PLANS, json=payload)).status_code == 422
    headers = key()
    with patch.object(AsyncSession, "commit", side_effect=SQLAlchemyError("synthetic-fault")):
        failed = await client.post(PLANS, json=payload, headers=headers)
    assert failed.status_code == 503 and "synthetic-fault" not in failed.text
    assert (await client.get(PLANS, params=interview)).json() == []

    saved = await client.post(PLANS, json=payload, headers=headers)
    assert saved.status_code == 201
    plan = saved.json()
    assert plan["resume_evaluation_id"] == interview["resume_evaluation_id"]
    assert plan["content"] == payload["content"]
    assert (await client.post(PLANS, json=payload, headers=headers)).json() == plan
    edited = await client.post(PLANS, json={**interview, "content": PLAN}, headers=key())
    assert edited.json()["id"] == plan["id"] and edited.json()["content"] == PLAN
    assert (await client.get(PLANS, params=interview)).json() == [edited.json()]
    path = f"{PLANS}/{plan['id']}"
    assert (await client.get(path)).json() == edited.json()
    assert (await client.delete(path)).status_code == 204
    assert (await client.get(path)).status_code == 404
    assert (await client.get(PLANS, params=interview)).json() == []


async def test_owner_isolation_and_cascade_delete(client, other_client, job_id, interview):
    evaluation = interview["resume_evaluation_id"]
    path = f"{REVIEWS}/{evaluation}"
    data = {**interview, "content": PLAN}
    plan = (await client.post(PLANS, json=data, headers=key())).json()
    plan_path = f"{PLANS}/{plan['id']}"
    assert (await other_client.get(REVIEWS)).json()["total"] == 0
    with (
        patch.object(screening_ai, "evaluate_resume") as evaluate,
        patch.object(screening_ai, "generate_plan") as generate,
    ):
        responses = [
            await upload(other_client, job_id, use_default="true"),
            await other_client.get(path),
            await other_client.get(f"{path}/file"),
            await other_client.post(EXPORT, json={"ids": [evaluation]}),
            await other_client.patch(f"{path}/status", json={"status": "rejected"}),
            await other_client.post(GENERATE, json=interview),
            await other_client.post(PLANS, json=data, headers=key()),
            await other_client.get(PLANS, params=interview),
            await other_client.get(plan_path),
            await other_client.delete(plan_path),
            await other_client.delete(path),
        ]
        evaluate.assert_not_called()
        generate.assert_not_called()
    for reply in responses:
        assert reply.status_code == 404, (reply.request.url.path, reply.status_code)
        assert "陈小林" not in reply.text and JD["title"] not in reply.text
    assert (await client.get(plan_path)).json() == plan
    assert (await client.get(path)).json()["status"] == "interview"
    assert (await client.delete(path)).status_code == 204
    for url in (path, f"{path}/file", plan_path):
        assert (await client.get(url)).status_code == 404
    assert (await client.get(REVIEWS)).json()["total"] == 0


async def test_screening_requires_active_login_and_accepts_legacy_admin(
    client, db, job_id, interview
):
    user = await db.get(User, UUID((await client.get("/api/v1/auth/me")).json()["id"]))
    user.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
    await db.commit()
    ids = {"ids": [interview["resume_evaluation_id"]]}
    assert (await client.get(REVIEWS)).json()["total"] == 1
    assert (await upload(client, job_id)).status_code == 201
    assert (await client.post(EXPORT, json=ids)).status_code == 200
    assert last_event(await client.post(GENERATE, json=interview), "final")["response"]
    assert (await client.get(PLANS, params=interview)).json() == []
    del client.headers["Authorization"]
    for response in (
        await client.get(REVIEWS),
        await upload(client, job_id),
        await client.post(EXPORT, json=ids),
        await client.post(GENERATE, json=interview),
        await client.get(PLANS, params=interview),
    ):
        assert response.status_code == 401
    # 匿名请求不可通过自动匹配路径绕过登录校验。
    assert (await client.post("/api/v1/resume-evaluation/evaluate-auto")).status_code == 404
