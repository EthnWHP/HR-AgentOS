"""临时 PostgreSQL 上验证面试排期并发、快照、分析任务与复核。"""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, inspect, update

from app.core.errors import AppError
from app.models.identity import User
from app.models.interview import Interview
from app.models.recruitment import JobDescription
from app.services import interviews as store
from app.services import screening
from app.services.interview_rules import build_evaluation

HOUR = timedelta(hours=1)


@pytest.fixture
async def candidate(db):
    username = uuid4().hex
    user = User(username=username, email=f"{username}@example.org", hashed_password="test")
    db.add(user)
    await db.flush()
    jd = JobDescription(owner_id=user.id, title="数据分析师", content="指标体系")
    db.add(jd)
    await db.flush()
    row = await screening.create_evaluation(
        db,
        user.id,
        job_description_id=jd.id,
        job_title=jd.title,
        jd_content=jd.content,
        criteria_content="技能 100 分",
        filename="test.txt",
        file_bytes=b"SQL",
        resume_text="SQL",
        candidate_name="测试候选人",
        candidate_position="BI",
        education="本科",
        school="",
        metrics=[],
        total_score=80,
        model_score=80,
        mode="demo",
        status="interview",
    )
    return user.id, row.id


async def test_concurrent_scheduling_reschedule_and_cancel(db, sessions, candidate):
    start = datetime.now(UTC) + HOUR
    owner, evaluation_id = candidate

    async def reserve():
        async with sessions() as writer:
            try:
                return await store.create_interview(writer, *candidate, start, start + HOUR)
            except AppError as error:
                return error

    results = await asyncio.gather(reserve(), reserve())
    winner = next(row for row in results if isinstance(row, Interview))
    conflict = next(row for row in results if isinstance(row, AppError))
    assert conflict.status == 409 and conflict.code == "INTERVIEW_TIME_CONFLICT"
    assert winner.schedule_status == "scheduled"

    adjacent = await store.create_interview(db, *candidate, start + HOUR, start + 2 * HOUR)
    with pytest.raises(AppError) as error:
        await store.update_interview(db, owner, adjacent.id, {"start_at": start})
    assert error.value.code == "INTERVIEW_TIME_CONFLICT"
    cancel = {"schedule_status": "cancelled"}
    assert (
        await store.update_interview(db, owner, winner.id, cancel)
    ).schedule_status == "cancelled"
    moved = await store.update_interview(db, owner, adjacent.id, {"start_at": start})
    assert moved.start_at == start
    rows, count = await store.list_interviews(
        db, owner, schedule_status="scheduled", resume_evaluation_id=evaluation_id
    )
    assert count == 1 and rows[0].id == adjacent.id


async def test_plan_snapshot_job_source_permissions_and_delete_guard(db, sessions, candidate):
    owner, evaluation_id = candidate
    now = datetime.now(UTC)
    with pytest.raises(AppError) as error:
        await store.create_interview(db, uuid4(), evaluation_id, now, now + HOUR)
    assert error.value.status == 404
    await screening.set_status(db, owner, evaluation_id, "rejected")
    with pytest.raises(AppError) as error:
        await store.create_interview(db, *candidate, now, now + HOUR)
    assert error.value.code == "INTERVIEW_REQUIRED"
    await screening.set_status(db, owner, evaluation_id, "interview")
    with pytest.raises(AppError) as error:
        await store.create_interview(db, *candidate, now, now)
    assert error.value.status == 422

    plan = await screening.save_plan(db, *candidate, "原始提纲", 15, uuid4())
    row = await store.create_interview(db, *candidate, now - HOUR, now + HOUR)
    assert row.schedule_status == "ongoing"
    assert (row.job_title, row.job_source) == ("数据分析师", "jd")
    await screening.save_plan(db, *candidate, "修改提纲", 15, uuid4())
    await screening.delete_plan(db, owner, plan.id)
    await db.execute(delete(JobDescription).where(JobDescription.owner_id == owner))
    previous = await store.get_interview(db, owner, row.id)
    assert (previous.plan_id, previous.plan_content) == (plan.id, "原始提纲")
    old = await store.create_interview(db, *candidate, now - 2 * HOUR, now - HOUR)
    assert (old.job_title, old.job_source, old.plan_id) == ("BI", "resume", None)
    assert old.schedule_status == "completed"
    async with sessions() as reader:
        rows, count = await store.list_interviews(reader, owner, search="分析")
        assert count == 1 and rows[0].id == row.id
        assert {"plan_content", "evaluation", "transcript", "analysis_history"} <= inspect(
            rows[0]
        ).unloaded
        assert await store.list_interviews(reader, uuid4()) == ([], 0)
        with pytest.raises(AppError) as error:
            await store.delete_interview(reader, uuid4(), row.id)
        assert error.value.status == 404
    with pytest.raises(AppError) as error:
        await screening.delete_evaluation(db, *candidate)
    assert error.value.status == 409 and error.value.code == "INTERVIEW_EXISTS"
    await store.delete_interview(db, owner, row.id)
    await store.delete_interview(db, owner, old.id)
    await screening.delete_evaluation(db, *candidate)


async def test_analysis_replacement_retry_and_late_completion(db, candidate):
    now = datetime.now(UTC)
    row = await store.create_interview(db, *candidate, now, now + HOUR)
    key = candidate[0], row.id
    await store.update_interview(db, *key, {"schedule_status": "cancelled"})
    with pytest.raises(AppError) as error:
        await store.begin_analysis(db, *key)
    assert error.value.code == "MATERIAL_REQUIRED"
    first = await store.begin_analysis(db, *key, filename="first.txt", transcript="初始材料")
    old_id = first.run_id
    with pytest.raises(AppError) as error:
        await store.begin_analysis(db, *key)
    assert error.value.code == "ANALYSIS_RUNNING"
    second = await store.begin_analysis(db, *key, filename="second.txt", transcript="修正材料")
    new_id = second.run_id
    assert new_id != old_id and second.schedule_status == "cancelled"
    assert second.analysis_history[-1]["transcript"] == "初始材料"
    assert not await store.finish_analysis(db, *key, old_id, error="迟到的错误")
    assert not await store.finish_analysis(db, uuid4(), row.id, new_id, error="越权")
    assert await store.finish_analysis(db, *key, new_id, error="模型超时")
    failed = await store.get_interview(db, *key)
    assert failed.analysis_status == "failed" and failed.transcript == "修正材料"
    retry_id = (await store.begin_analysis(db, *key)).run_id
    await db.execute(
        update(Interview).where(Interview.id == row.id).values(analysis_started_at=now - HOUR)
    )
    restarted = await store.begin_analysis(db, *key)
    assert restarted.run_id != retry_id and restarted.analysis_error is None
    assert not await store.finish_analysis(db, *key, retry_id, evaluation={"旧": True})
    stale_id = restarted.run_id
    renamed = await store.update_interview(db, *key, {"candidate_name": "新姓名"})
    assert renamed.run_id is None and renamed.analysis_status == "transcript_ready"
    assert not await store.finish_analysis(db, *key, stale_id, evaluation={"旧": True})
    active_id = (await store.begin_analysis(db, *key)).run_id
    await store.delete_interview(db, *key)
    assert not await store.finish_analysis(db, *key, active_id, error="已删除")


async def test_completed_interview_review_survives_rename_and_reanalysis(db, candidate):
    now = datetime.now(UTC)
    row = await store.create_interview(db, *candidate, now - 2 * HOUR, now - HOUR)
    key = candidate[0], row.id
    transcript = "合成逐字稿" * 200
    report = build_evaluation(
        [{"verdict": "切题", "substance": "action", "followup": "none"}] * 3,
        {"dimensions": [{"name": "逻辑条理性", "score": 3}, {"name": "表达组织能力", "score": 2}]},
        len(transcript),
        mode="demo",
    )
    run = await store.begin_analysis(db, *key, filename="interview.txt", transcript=transcript)
    run_id = run.run_id
    assert await store.finish_analysis(db, *key, run_id, evaluation=report)
    revised = await store.review(
        db, *key, [{"name": "逻辑条理性", "score": 4}], "重新核对原文", "复核员"
    )
    assert revised["manual_override"]["original_total_score"] == report["total_score"]
    assert not await store.finish_analysis(db, *key, run_id, evaluation=report)
    assert (await store.get_interview(db, *key)).evaluation == revised
    renamed = await store.update_interview(db, *key, {"candidate_name": "新姓名"})
    assert renamed.schedule_status == "completed" and renamed.analysis_status == "transcript_ready"
    assert renamed.evaluation is None and renamed.transcript == transcript
    assert renamed.analysis_history[-1]["candidate_name"] == "测试候选人"
    assert renamed.analysis_history[-1]["evaluation"] == revised
    with pytest.raises(AppError) as error:
        await store.review(db, *key, [], "暂无报告", "复核员")
    assert error.value.code == "EVALUATION_REQUIRED"
    rerun = await store.begin_analysis(db, *key)
    assert await store.finish_analysis(db, *key, rerun.run_id, evaluation=report)
    again = await store.begin_analysis(db, *key)
    assert again.evaluation is None and again.analysis_history[-1]["evaluation"] == report
    assert again.analysis_history[-1]["candidate_name"] == "新姓名"
