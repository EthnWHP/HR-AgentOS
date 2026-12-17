"""从合成候选人走到面试复核。ASGI 请求连接临时 PostgreSQL，不调用外部服务。"""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.identity import Role, User
from app.services import interview_ai

JOBS = "/api/v1/job-descriptions"
RESUMES = "/api/v1/resume-evaluations"
PLANS = "/api/v1/interview-plans"
INTERVIEWS = "/api/v1/interviews"
PLAN = "\n".join(f"{n}. 请解释指标 {n} 的统计口径？" for n in range(1, 16))
SHORT = "面试官：你熟悉哪些工具？\n林青：我用 SQL 计算指标。"
TRANSCRIPT = "\n".join(
    f"面试官：请介绍在第 {n} 家门店核对退款数据时的困难，你如何验证改进效果？\n"
    f"林青：第 {n} 家门店迟到订单比较多。我先核对了收银系统和财务报表的日期口径，"
    "发现财务使用入账日期。随后我用 SQL 按订单编号关联流水与退款记录，"
    "将跨日退款单独汇总交给门店负责人核实。上线后连续核对了两周，"
    f"未解释的差异从 {n * 20} 笔下降到 {n} 笔。"
    for n in range(1, 9)
)


def key():
    return {"Idempotency-Key": str(uuid4())}


def slot(candidate, minutes=0):
    start = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=1, minutes=minutes)
    return {
        "resume_evaluation_id": candidate,
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(hours=1)).isoformat(),
    }


@pytest.fixture
async def candidate(client):
    assert settings.dify_mode == "demo"
    job = await client.post(
        JOBS, json={"title": "数据分析师", "content": "指标分析"}, headers=key()
    )
    assert job.status_code == 201
    body = "姓名：林青\n应聘岗位：数据工程师\n技能：SQL"
    resume = await client.post(
        RESUMES,
        data={"job_description_id": job.json()["id"], "use_default": "true"},
        files={"file": ("林青.txt", body.encode(), "text/plain")},
    )
    assert resume.status_code == 201
    rid = resume.json()["id"]
    decision = await client.patch(f"{RESUMES}/{rid}/status", json={"status": "interview"})
    assert decision.status_code == 200
    return rid


@pytest.fixture
async def path(client, candidate):
    created = await client.post(INTERVIEWS, json=slot(candidate))
    assert created.status_code == 201
    return f"{INTERVIEWS}/{created.json()['id']}"


async def upload(client, path, text=TRANSCRIPT, name="面试.txt"):
    return await client.post(
        f"{path}/materials", files={"file": (name, text.encode(), "application/octet-stream")}
    )


async def detail(client, path):
    result = await client.get(path)
    assert result.status_code == 200
    return result.json()


async def test_schedule_input_and_missing_report(client, candidate, path):
    original = await detail(client, path)
    times = slot(candidate, 120)
    naive = times["start_at"].removesuffix("+00:00")
    for changes in (
        {"start_at": naive},
        {"candidate_name": " "},
        {"owner_id": str(uuid4())},
    ):
        assert (await client.post(INTERVIEWS, json={**times, **changes})).status_code == 422
    for patch in (
        {},
        {"candidate_name": None},
        {"candidate_name": "  "},
        {"start_at": naive},
        {"end_at": original["start_at"]},
        {"schedule_status": "completed"},
        {"schedule_status": "cancelled", "candidate_name": "林清"},
        {"evaluation": {"total_score": 100}},
    ):
        assert (await client.patch(path, json=patch)).status_code == 422, patch
    missing = await client.get(f"{path}/evaluation")
    assert missing.status_code == 409 and missing.json()["code"] == "EVALUATION_REQUIRED"
    assert await detail(client, path) == original


async def test_schedule_snapshot_and_reschedule_conflict(client, candidate):
    payload = {"resume_evaluation_id": candidate, "content": PLAN}
    saved = await client.post(PLANS, json=payload, headers=key())
    assert saved.status_code == 201
    start = slot(candidate)
    invalid = await client.post(INTERVIEWS, json={**start, "end_at": start["start_at"]})
    assert invalid.status_code == 422
    scheduled = await client.post(INTERVIEWS, json=start)
    assert scheduled.status_code == 201
    path = f"{INTERVIEWS}/{scheduled.json()['id']}"
    assert (await client.delete(f"{PLANS}/{saved.json()['id']}")).status_code == 204
    row = await detail(client, path)
    assert row["job_source"] == "jd" and row["job_title"] == "数据分析师"
    assert row["candidate_name"] == "林青"
    assert row["plan_id"] == saved.json()["id"] and row["plan_content"] == PLAN
    assert not {"meeting_id", "join_url", "owner_id", "run_id"} & row.keys()
    assert row["schedule_status"] == "scheduled" and row["analysis_status"] == "not_started"

    conflict = await client.post(INTERVIEWS, json=slot(candidate, 30))
    assert conflict.status_code == 409 and conflict.json()["code"] == "INTERVIEW_TIME_CONFLICT"
    other = await client.post(INTERVIEWS, json=slot(candidate, 120))
    assert other.status_code == 201 and other.json()["plan_content"] is None
    other_path = f"{INTERVIEWS}/{other.json()['id']}"
    times = {"start_at": start["start_at"], "end_at": start["end_at"]}
    assert (await client.patch(other_path, json=times)).status_code == 409
    assert (await detail(client, other_path))["start_at"] == other.json()["start_at"]
    assert (await client.patch(path, json={"schedule_status": "cancelled"})).status_code == 200
    assert (await client.patch(other_path, json=times)).status_code == 200
    filtered = await client.get(
        INTERVIEWS, params={"schedule_status": "scheduled", "search": "林青", "size": 1}
    )
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == other.json()["id"]
    assert (await client.get(INTERVIEWS, params={"size": 101})).status_code == 422
    assert (await client.delete(f"{RESUMES}/{candidate}")).status_code == 409
    assert (await client.delete(path)).status_code == 204
    assert (await client.get(path)).status_code == 404
    assert (await client.delete(other_path)).status_code == 204
    assert (await client.delete(f"{RESUMES}/{candidate}")).status_code == 204


async def test_document_analysis_review_and_independent_cancellation(client, path, candidate):
    submitted = await upload(client, path)
    assert submitted.status_code == 202
    assert submitted.json()["analysis_status"] == "analyzing"
    # ASGITransport 在后台任务结束后才返回请求，持久化结果仍须查详情。
    row = await detail(client, path)
    assert row["schedule_status"] == "scheduled" and row["analysis_status"] == "completed"
    assert row["transcript"] == TRANSCRIPT
    summary = (await client.get(INTERVIEWS)).json()["items"][0]
    assert summary["analysis_status"] == "completed"
    assert not {"transcript", "plan_content", "evaluation", "analysis_history"} & summary.keys()
    report = row["evaluation"]
    assert report == await detail(client, f"{path}/evaluation")
    assert report["rule_version"] == "v1.1" and not report["insufficient"]
    assert len(report["qa_pairs"]) == 8 and len(report["dimensions"]) == 4
    assert report["qa_pairs"][0]["answer"] in TRANSCRIPT
    weights = {"问答一致性": 35, "事实信息量": 35, "逻辑条理性": 15, "表达组织能力": 15}
    scores = {dim["name"]: dim["score"] for dim in report["dimensions"]}
    assert scores.keys() == weights.keys()
    before = report["total_score"]
    assert before == round(sum(weights[name] * score for name, score in scores.items()) / 4, 1)
    name = "问答一致性"
    new_score = (scores[name] + 1) % 5
    patch = {
        "dimensions": [{"name": name, "score": new_score}],
        "note": "核实了门店案例",
        "recommendation": "推荐",
    }
    for bad in (
        {"note": "  "},
        {"note": "复" * 501},
        {"dimensions": [{"name": name, "score": 5}]},
        {"dimensions": [{"name": name, "score": 2.5}]},
        {"dimensions": patch["dimensions"] * 2},
        {"recommendation": "自动录用"},
    ):
        assert (await client.patch(f"{path}/evaluation", json={**patch, **bad})).status_code == 422
    edited = await client.patch(f"{path}/evaluation", json=patch)
    assert edited.status_code == 200
    revised = edited.json()
    manual = revised["manual_override"]
    assert manual["count"] == 1 and manual["original_total_score"] == before
    record = manual["history"][0]
    assert record["note"] == patch["note"]
    assert record["changes"][0]["ai_score"] == scores[name]
    assert record["changes"][0]["manual_score"] == new_score
    assert record["recommendation"] == {"from": "待定", "to": "推荐"}
    assert revised["recommendation"] == "推荐"
    scores[name] = new_score
    assert revised["total_score"] == round(sum(weights[n] * s for n, s in scores.items()) / 4, 1)
    assert revised["total_score"] != before
    assert (await client.patch(path, json={"schedule_status": "cancelled"})).status_code == 200
    cancelled = await detail(client, path)
    assert cancelled["schedule_status"] == "cancelled"
    assert cancelled["analysis_status"] == "completed" and cancelled["evaluation"] == revised
    assert (await detail(client, f"{RESUMES}/{candidate}"))["status"] == "interview"


async def test_new_transcript_and_name_keep_history_and_clear_old_result(client, path):
    assert (await upload(client, path)).status_code == 202
    first = (await detail(client, path))["evaluation"]
    assert (await upload(client, path, SHORT, "补录.md")).status_code == 202
    second = await detail(client, path)
    assert second["filename"] == "补录.md" and second["transcript"] == SHORT
    assert second["analysis_history"][-1]["evaluation"] == first
    incomplete = second["evaluation"]
    assert incomplete["insufficient"] and incomplete["recommendation"] == "待定"
    assert incomplete["total_score"] is None
    patch = {"dimensions": [{"name": "事实信息量", "score": 4}], "note": "不可强制补齐"}
    assert (await client.patch(f"{path}/evaluation", json=patch)).status_code == 409

    changed = await client.patch(path, json={"candidate_name": "林清"})
    assert changed.status_code == 200
    renamed = await detail(client, path)
    assert renamed["candidate_name"] == "林清" and renamed["transcript"] == SHORT
    assert renamed["analysis_status"] == "transcript_ready" and renamed["evaluation"] is None
    assert renamed["analysis_history"][-1]["evaluation"] == incomplete
    assert (await client.post(f"{path}/analyze")).status_code == 202
    assert (await detail(client, path))["evaluation"]["insufficient"]


async def test_invalid_material_missing_meeting_or_audio_are_rejected(client, path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("无效材料不能发起分析")

    monkeypatch.setattr(interview_ai, "analyze_interview", unexpected)
    missing = await client.post(f"{path}/analyze")
    assert missing.status_code == 409 and missing.json()["code"] == "MATERIAL_REQUIRED"
    for name, body, code in (
        ("音频.mp3", "ID3", "UNSUPPORTED_FILE_TYPE"),
        ("会议.mp4", "视频", "UNSUPPORTED_FILE_TYPE"),
        ("空.txt", "  ", "MATERIAL_UNREADABLE"),
        ("坏.pdf", "x", "MATERIAL_UNREADABLE"),
        ("超长.txt", "x" * 50001, "MATERIAL_TOO_LONG"),
    ):
        invalid = await upload(client, path, body, name)
        assert invalid.status_code == 422 and invalid.json()["code"] == code
    disguised = await client.post(
        f"{path}/materials", files={"file": ("伪装.txt", b"ID3", "audio/mpeg")}
    )
    assert disguised.status_code == 422 and disguised.json()["code"] == "UNSUPPORTED_FILE_TYPE"
    assert (await client.post(f"{path}/transcript/tencent")).status_code == 409
    assert (await client.post(f"{path}/media")).status_code == 422
    untouched = await detail(client, path)
    assert untouched["analysis_status"] == "not_started"
    assert untouched["transcript"] is None and untouched["evaluation"] is None


async def test_analysis_failure_and_manual_retry_without_duplicate_work(client, path, monkeypatch):
    real = interview_ai.analyze_interview
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def controlled(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("synthetic-private-failure")
        entered.set()
        await release.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(interview_ai, "analyze_interview", controlled)
    assert (await upload(client, path)).status_code == 202
    failed = await detail(client, path)
    assert failed["analysis_status"] == "failed" and failed["analysis_error"]
    assert "synthetic-private-failure" not in failed["analysis_error"]
    assert failed["transcript"] == TRANSCRIPT and failed["evaluation"] is None
    retry = asyncio.create_task(client.post(f"{path}/analyze"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        duplicate = await asyncio.wait_for(client.post(f"{path}/analyze"), timeout=5)
        assert duplicate.status_code == 409 and duplicate.json()["code"] == "ANALYSIS_RUNNING"
    finally:
        release.set()
        response = await retry
    assert response.status_code == 202 and calls == 2
    row = await detail(client, path)
    assert row["analysis_status"] == "completed" and row["analysis_error"] is None
    assert row["evaluation"]["total_score"] is not None


async def test_owner_isolation_including_materials_and_reviews(
    client, candidate, path, other_client, db
):
    assert (await upload(client, path)).status_code == 202
    before = await detail(client, path)
    assert (await other_client.get(INTERVIEWS)).json()["total"] == 0
    review = {"dimensions": [{"name": "问答一致性", "score": 1}], "note": "未经授权"}
    for result in (
        await other_client.post(INTERVIEWS, json=slot(candidate, 120)),
        await other_client.get(path),
        await other_client.patch(path, json={"schedule_status": "cancelled"}),
        await upload(other_client, path, SHORT),
        await other_client.post(f"{path}/analyze"),
        await other_client.get(f"{path}/evaluation"),
        await other_client.patch(f"{path}/evaluation", json=review),
        await other_client.delete(path),
    ):
        assert result.status_code == 404, (result.request.url.path, result.status_code)
        assert "林青" not in result.text and "门店" not in result.text
    assert await detail(client, path) == before
    # 历史角色改变不会收回本人面试的读写权限，也不会授予他人访问权限。
    user = await db.get(User, UUID((await client.get("/api/v1/auth/me")).json()["id"]))
    user.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
    await db.commit()
    assert await detail(client, path) == before
    own_review = {**review, "note": "本人核实门店案例", "recommendation": "推荐"}
    assert (await client.patch(f"{path}/evaluation", json=own_review)).status_code == 200
    revised = await detail(client, f"{path}/evaluation")
    assert revised["manual_override"]["history"][0]["note"] == own_review["note"]
    assert (await other_client.get(f"{path}/evaluation")).status_code == 404
    del other_client.headers["Authorization"]
    assert (await other_client.get(path)).status_code == 401
    assert (await upload(other_client, path)).status_code == 401
