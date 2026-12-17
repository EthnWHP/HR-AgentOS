"""M05 资源候选、人工选择、跨账号和并发变更。仅使用隔离库和离线改写。"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.agent import cards, resources
from app.core.config import settings
from app.core.errors import AppError
from app.models.exam import Exam
from app.models.identity import User
from app.models.interview import Interview
from app.models.recruitment import JobDescription, ScoringCriteria
from app.models.screening import ResumeEvaluation
from app.schemas.recruitment import CriteriaCreate, JobCreate, JobUpdate
from app.services import recruitment, screening

RULE = "总分 100 分\n- 技能 40%\n- 经验 30%\n- 教育 15%\n- 项目 15%"


async def user(db):
    name = "agent_" + uuid4().hex
    row = User(username=name, email=name + "@example.org", hashed_password="synthetic")
    db.add(row)
    await db.commit()
    return row.id


@pytest.fixture
async def owner(db, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "demo")
    return await user(db)


async def job(db, owner, title="产品经理", location="长沙"):
    data = JobCreate(
        title=title,
        location=location,
        salary="15-25K",
        content=f"# {title}\n- 薪资范围：15-25K\n- 需求跟进。",
    )
    row, _ = await recruitment.create_job(db, owner, data, uuid4())
    return row.id


async def evaluate(db, owner, name, score):
    row = await screening.create_evaluation(
        db,
        owner,
        job_description_id=uuid4(),
        job_title="产品经理",
        jd_content="职责",
        criteria_content=RULE,
        filename="测试.txt",
        file_bytes=b"test",
        resume_text="原始简历",
        candidate_name=name,
        candidate_position="产品",
        education="本科",
        school="",
        metrics=[],
        model_score=score,
        total_score=score,
        mode="demo",
        status="interview",
    )
    return row.id


def ref(kind, target):
    return {"kind": kind, "id": str(target)}


async def confirm(db, owner, card, **changes):
    data = cards.merge(card, changes, submit=True)
    values = await resources.validate(db, owner, card, data["values"])
    return [event async for event in resources.execute(db, owner, card, values)]


async def test_edit_exact_target_and_protect_other_jobs(db, owner):
    a = await job(db, owner)
    b = await job(db, owner, location="杭州")
    other = await job(db, await user(db), location="另一城市")
    listing = await resources.query(db, owner, "list_jobs", "列出我的岗位")
    assert "长沙" in listing and "杭州" in listing and "另一城市" not in listing
    recent = [ref("jd", a), ref("jd", b)]
    card = await resources.prepare(db, owner, "edit_jd", "改刚才那个", recent)
    assert set(card["missing_fields"]) == {"instruction", "target_id"}
    assert len(card["fields"][0]["options"]) == 2 and str(other) not in str(card)
    with pytest.raises(AppError):
        await resources.validate(
            db, owner, card, {"target_id": str(other), "instruction": "修改地点为北京"}
        )
    with pytest.raises(AppError):
        await resources.validate(db, owner, card, {"target_id": str(a), "instruction": "  "})
    assert (await recruitment.get_job(db, owner, b)).salary == "15-25K"
    events = await confirm(db, owner, card, target_id=str(b), instruction="请把薪资改成 30-40K")
    artifact = next(body for event, body in events if event == "artifact")
    assert artifact["kind"] == "jd" and artifact["id"] == str(b)
    assert (await recruitment.get_job(db, owner, a)).salary == "15-25K"
    changed = await recruitment.get_job(db, owner, b)
    assert changed.salary == "30-40K" and "30-40K" in changed.content
    assert changed.location == "杭州"
    with pytest.raises(AppError, match="修改或删除"):
        await confirm(db, owner, card, target_id=str(b), instruction="薪资改为50K")


async def test_same_thread_and_late_concurrent_edit(db, owner, sessions, monkeypatch):
    a = await job(db, owner)
    await job(db, owner)
    card = await resources.prepare(
        db, owner, "edit_jd", "把刚才那个岗位的薪资改成25-35K", [ref("jd", a)]
    )
    assert card["values"]["target_id"] == str(a) and not card["missing_fields"]

    async def rewrite(*args):
        async with sessions() as other:
            await recruitment.update_job(
                other, owner, a, JobUpdate(title="人工更新", content="新的版本")
            )
        return "过时的修订"

    monkeypatch.setattr(resources.routing, "rewrite", rewrite)
    with pytest.raises(AppError, match="修改或删除"):
        await confirm(db, owner, card)
    await db.rollback()
    assert (await recruitment.get_job(db, owner, a)).content == "新的版本"


async def test_rubric_version_and_bad_rewrite(db, owner, monkeypatch):
    a = await job(db, owner)
    rubric, _ = await recruitment.save_criteria(
        db, owner, CriteriaCreate(job_description_id=a, content=RULE), uuid4()
    )
    card = await resources.prepare(
        db, owner, "edit_criteria", "把产品经理评分标准的技能权重提高至45%", []
    )
    assert card["values"]["target_id"] == str(rubric.id)
    with monkeypatch.context() as patch:
        patch.setattr(resources.routing, "rewrite", AsyncMock(return_value="总分30分"))
        with pytest.raises(AppError):
            await confirm(db, owner, card)
        await db.rollback()
    assert (await recruitment.latest_criteria(db, owner, a)).id == rubric.id
    await confirm(db, owner, card)
    after = await recruitment.latest_criteria(db, owner, a)
    assert after.version == 2 and after.id != rubric.id
    assert (await recruitment.get_criteria(db, owner, rubric.id)).status == "archived"
    with pytest.raises(AppError):
        await confirm(db, owner, card)
    remove = await resources.prepare(db, owner, "delete", "删掉这个岗位", [ref("jd", a)])
    await confirm(db, owner, remove)
    assert not await db.scalar(select(ScoringCriteria.id).where(ScoringCriteria.owner_id == owner))


async def test_low_scores_scoped_and_linked_interview(db, owner):
    a = await evaluate(db, owner, "测试甲", 45)
    b = await evaluate(db, owner, "测试乙", 60)
    c = await evaluate(db, owner, "其他线程", 40)
    other = await evaluate(db, await user(db), "非本人", 30)
    recent = [ref("resume_evaluation", x) for x in [a, b, other]]
    with pytest.raises(AppError, match="本会话"):
        await resources.prepare(db, owner, "delete", "清理低分候选人", [])
    card = await resources.prepare(db, owner, "delete", "清理低分候选人", recent)
    assert card["values"]["target_ids"] == [str(a)]
    assert "低于 60 分" in card["description"]
    for invalid in [[], [str(a)] * 2, [str(b)], [str(other)], "invalid"]:
        with pytest.raises(AppError):
            await resources.validate(db, owner, card, {"target_ids": invalid})
    await confirm(db, owner, card)
    results = await resources.query(db, owner, "list_resumes", "查看我的简历评价")
    assert (
        "测试乙" in results
        and "其他线程" in results
        and "测试甲" not in results
        and "非本人" not in results
        and "原始简历" not in results
    )
    now = datetime.now(UTC)
    db.add(
        Interview(
            owner_id=owner,
            resume_evaluation_id=b,
            job_title="产品经理",
            job_source="resume",
            candidate_name="测试乙",
            start_at=now,
            end_at=now + timedelta(hours=1),
        )
    )
    await db.commit()
    card = await resources.prepare(db, owner, "delete", "删除所有低于70分的简历", [])
    assert set(card["values"]["target_ids"]) == {str(c), str(b)}
    with pytest.raises(AppError, match="关联面试"):
        await confirm(db, owner, card)
    assert await db.get(ResumeEvaluation, c)
    await confirm(db, owner, card, target_ids=[str(c)])
    assert (
        await db.scalar(select(ResumeEvaluation.id).where(ResumeEvaluation.owner_id == owner)) == b
    )


async def test_plans_and_exams(db, owner):
    candidate = await evaluate(db, owner, "测试甲", 80)
    plan = await screening.save_plan(db, owner, candidate, "私密面试题", 15, uuid4())
    summary = await resources.query(db, owner, "list_interviews", "查看我的面试方案")
    assert "测试甲" in summary and "私密面试题" not in summary
    card = await resources.prepare(db, owner, "delete", "删除测试甲的面试方案", [])
    await confirm(db, owner, card)
    with pytest.raises(AppError):
        await screening.get_plan(db, owner, plan.id)
    assert (await screening.get_evaluation(db, owner, candidate)).id == candidate
    for title in ("入职培训", "安全培训"):
        db.add(
            Exam(
                author_id=owner,
                title=title,
                subject="培训",
                total_score=100,
                config={},
                share_token=uuid4().hex,
            )
        )
    await db.commit()
    summary = await resources.query(db, owner, "list_exams", "查看我的试卷")
    assert "入职培训" in summary and "安全培训" in summary
    card = await resources.prepare(db, owner, "delete", "删除试卷", [])
    assert card["missing_fields"] == ["target_id"]
    narrowed = await resources.prepare(db, owner, "delete", "删除试卷「入职培训」", [])
    await confirm(db, owner, narrowed)
    assert await db.scalar(select(Exam.title).where(Exam.author_id == owner)) == "安全培训"


async def test_all_deletions_snapshot_and_rollback(db, owner, monkeypatch):
    expected = {await job(db, owner), await job(db, owner)}
    card = await resources.prepare(db, owner, "delete", "删除全部岗位", [])
    after = await job(db, owner)
    assert set(card["values"]["target_ids"]) == set(map(str, expected))
    calls = []

    async def fail_second(local, user_id, target):
        calls.append(target)
        if len(calls) == 2:
            raise AppError(409, "TEST", "第二条失败")
        return await recruitment.delete_job(local, user_id, target)

    async def remaining():
        return set(
            await db.scalars(select(JobDescription.id).where(JobDescription.owner_id == owner))
        )

    with monkeypatch.context() as patch:
        patch.setitem(resources.DELETE, "jd", fail_second)
        with pytest.raises(AppError, match="第二条失败"):
            await confirm(db, owner, card)
    assert await remaining() == expected | {after}
    events = await confirm(db, owner, card)
    assert {body["id"] for event, body in events if event == "artifact"} == set(map(str, expected))
    assert await remaining() == {after}


async def test_unknown_reference_never_auto_selects(db, owner):
    a = await job(db, owner)
    for text in [
        "删除不存在的岗位",
        "删除评分标准",
        "删除岗位中的学历要求",
        "清理数据",
        "删除这个岗位",
    ]:
        with pytest.raises(AppError):
            await resources.prepare(db, owner, "delete", text, [])
    card = await resources.prepare(db, owner, "delete", "删掉它", [ref("jd", a)])
    assert card["values"] == {"target_id": str(a)}
    assert "没有找到" in await resources.query(db, owner, "list_jobs", "查看不存在的岗位")
    assert (await recruitment.get_job(db, owner, a)).id == a


async def test_id_prefix_and_edit_instructions(db, owner):
    a = await job(db, owner)
    await job(db, owner)
    criteria, _ = await recruitment.save_criteria(
        db, owner, CriteriaCreate(job_description_id=a, content=RULE), uuid4()
    )
    card = await resources.prepare(
        db, owner, "edit_criteria", f"修改编号{str(a)[:8]}的评分标准，增加 SQL", []
    )
    assert card["values"]["target_id"] == str(criteria.id)
    clarification = await resources.prepare(
        db, owner, "edit_jd", "帮我把刚才那份 JD 的薪资改一下", [ref("jd", a)]
    )
    assert clarification["missing_fields"] == ["instruction"]
    assert resources._patch(
        "岗位名称调整为数据分析师，薪资从15-25K提高到20-30K，地点改为上海，学历改为本科，经验改为3年"
    ) == {
        "title": "数据分析师",
        "salary": "20-30K",
        "location": "上海",
        "education": "本科",
        "experience": "3年",
    }
    assert resources._edit_request("删除 JD 中的学历要求") == ("", "删除 JD 中的学历要求")


async def test_list_phrases_and_scope(db, owner):
    a = await evaluate(db, owner, "测试甲", 59)
    await evaluate(db, owner, "测试乙", 62)
    for text in [
        "查一下已有的简历评分记录",
        "查下我的简历",
        "列举所有候选人",
        "请帮我找出我最近的简历",
    ]:
        reply = await resources.query(db, owner, "list_resumes", text)
        assert "测试甲" in reply and "测试乙" in reply
    reply = await resources.query(db, owner, "list_resumes", "查看低于60分的简历")
    assert "测试甲" in reply and "测试乙" not in reply
    with pytest.raises(AppError):
        await resources.prepare(db, owner, "delete", "删除低于135分的候选人", [])
    batch = await resources.prepare(db, owner, "delete", "批量删除简历", [])
    assert batch["missing_fields"] == ["target_ids"]
    scoped = await resources.prepare(
        db, owner, "delete", "删除刚才的所有简历", [ref("resume_evaluation", a)]
    )
    assert scoped["values"] == {"target_ids": [str(a)]}


async def test_change_after_validation_prevents_delete(db, owner):
    target = await job(db, owner)
    card = await resources.prepare(db, owner, "delete", "删除产品经理岗位", [])
    values = await resources.validate(db, owner, card, card["values"])
    await recruitment.save_criteria(
        db, owner, CriteriaCreate(job_description_id=target, content=RULE), uuid4()
    )
    with pytest.raises(AppError, match="修改或删除"):
        async for _ in resources.execute(db, owner, card, values):
            pytest.fail("目标变更后不应出现成功事件")
    assert (await recruitment.get_job(db, owner, target)).has_criteria


async def test_large_sets_do_not_silently_truncate(db, owner, monkeypatch):
    monkeypatch.setattr(resources, "LIMIT", 1)
    await job(db, owner)
    await job(db, owner)
    assert "最近 1 条" in await resources.query(db, owner, "list_jobs", "显示岗位")
    with pytest.raises(AppError, match="缩小范围"):
        await resources.prepare(db, owner, "delete", "删除所有岗位", [])


async def test_invalid_confirmation_or_rewrite_and_busy_delete(db, owner, monkeypatch, sessions):
    target = await job(db, owner)
    edit = await resources.prepare(db, owner, "edit_jd", "修改产品经理JD，增加英语能力要求", [])
    with pytest.raises(AppError, match="确认字段"):
        await resources.validate(db, owner, edit, {**edit["values"], "title": "绕过校验"})
    monkeypatch.setattr(resources.routing, "rewrite", AsyncMock(return_value=" "))
    with pytest.raises(AppError, match="原记录未更改"):
        await confirm(db, owner, edit)
    await db.rollback()
    card = await resources.prepare(db, owner, "delete", "删除产品经理岗位", [])
    async with sessions() as other:
        await other.scalar(
            select(JobDescription.id).where(JobDescription.id == target).with_for_update()
        )
        with pytest.raises(AppError, match="正在处理中"):
            await confirm(db, owner, card)
    assert (await recruitment.get_job(db, owner, target)).content.startswith("# 产品经理")
