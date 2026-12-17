"""用临时 PostgreSQL 验证原件原子性、上海日期边界、方案并发与重试。"""

import asyncio
from datetime import UTC, date, datetime
from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import AppError
from app.models.identity import User
from app.models.screening import InterviewPlan, ResumeEvaluation
from app.services import screening as store


@pytest.fixture
async def owner(db):
    name = "screen_" + uuid4().hex
    user = User(username=name, email=f"{name}@example.org", hashed_password="test-only")
    db.add(user)
    await db.commit()
    return user.id


def fields(**overrides):
    return {
        "job_description_id": uuid4(),
        "job_title": "数据分析师",
        "jd_content": "搭建指标体系",
        "criteria_content": "技能 100 分",
        "criteria_id": uuid4(),
        "criteria_version": 1,
        "filename": "test.txt",
        "file_bytes": b"SQL",
        "resume_text": "SQL",
        "candidate_name": "测试候选人",
        "candidate_position": "BI",
        "education": "本科",
        "school": "",
        "metrics": [{"name": "技能", "score": 85, "max": 100, "reason": "SQL"}],
        "total_score": 85,
        "model_score": 85,
        "mode": "demo",
        **overrides,
    }


async def test_evaluation_rollback_leaves_no_original(db, owner):
    async def fail_after_insert():
        await db.flush()
        raise SQLAlchemyError("injected")

    with patch.object(db, "commit", fail_after_insert), pytest.raises(AppError) as error:
        await store.create_evaluation(db, owner, **fields())
    assert error.value.code == "SAVE_FAILED"
    assert not await db.scalar(
        select(ResumeEvaluation.id).where(ResumeEvaluation.owner_id == owner)
    )


async def test_date_window_and_no_original_in_list_or_detail(db, sessions, owner):
    for stamp in (
        datetime(2026, 1, 1, 15, 59, 59, tzinfo=UTC),
        datetime(2026, 1, 1, 16, tzinfo=UTC),
        datetime(2026, 1, 2, 15, 59, 59, 999999, tzinfo=UTC),
        datetime(2026, 1, 2, 16, tzinfo=UTC),
    ):
        await store.create_evaluation(db, owner, **fields(created_at=stamp))
    day = date(2026, 1, 2)
    async with sessions() as reader:
        rows, count = await store.list_evaluations(
            reader, owner, page=1, size=10, start_date=day, end_date=day
        )
        assert count == len(rows) == 2
        assert rows[0].created_at > rows[1].created_at
        assert {"file_bytes", "resume_text", "metrics"} <= inspect(rows[0]).unloaded
        detail = await store.get_evaluation(reader, owner, rows[0].id)
        assert detail.resume_text == "SQL"
        assert "file_bytes" in inspect(detail).unloaded
    with pytest.raises(AppError):
        await store.list_evaluations(db, owner, page=1, size=101)
    with pytest.raises(AppError):
        await store.list_evaluations(
            db, owner, page=1, size=10, start_date=day, end_date=date(2026, 1, 1)
        )


async def test_invalid_decision_and_bulk_limits(db, owner):
    evaluation = await store.create_evaluation(db, owner, **fields())
    with pytest.raises(AppError) as decision:
        await store.set_status(db, owner, evaluation.id, "passed")
    assert decision.value.status == 422
    assert (await store.get_evaluation(db, owner, evaluation.id)).status == "pending"
    for ids in ([], [evaluation.id] * 51):
        with pytest.raises(AppError) as bulk:
            await store.get_files(db, owner, ids)
        assert bulk.value.status == 422
    assert await store.get_files(db, owner, [evaluation.id] * 2) == [
        (evaluation.id, "test.txt", b"SQL")
    ]


async def test_concurrent_plan_and_late_replay(db, sessions, owner):
    evaluation = await store.create_evaluation(db, owner, **fields(status="interview"))
    evaluation_id = evaluation.id
    first, second = uuid4(), uuid4()

    async def save(content, key):
        async with sessions() as writer:
            return await store.save_plan(writer, owner, evaluation_id, content, 15, key)

    plans = await asyncio.gather(save("甲", first), save("乙", first), save("丙", second))
    assert len({p.id for p in plans}) == 1
    count = await db.scalar(
        select(func.count()).select_from(InterviewPlan).where(InterviewPlan.owner_id == owner)
    )
    assert count == 1
    edited = await save("修订", uuid4())
    assert edited.id == plans[0].id
    for old_key in (first, second):
        replay = await save("迟到的首版", old_key)
        assert replay.id == edited.id and replay.content == "修订"
        assert replay.updated_at == edited.updated_at

    # 旧键不能让已删方案复活，也不能把新建方案覆盖成旧版。
    await store.delete_plan(db, owner, edited.id)
    with pytest.raises(AppError) as error:
        await save("迟到的首版", first)
    assert error.value.code == "SAVE_CONFLICT"
    assert await store.plan_for(db, owner, evaluation_id) is None
    new = await save("重建", uuid4())
    assert new.id != edited.id
    with pytest.raises(AppError):
        await save("覆盖", second)
    assert (await store.plan_for(db, owner, evaluation_id)).content == "重建"
