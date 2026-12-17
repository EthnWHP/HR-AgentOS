"""M05 调用 M06 业务函数。使用临时 PostgreSQL 和合成材料，测试期间不调用模型。"""

import json
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.agent import training
from app.core.errors import AppError
from app.models.identity import User
from app.models.screening import ResumeEvaluation
from app.schemas.recruitment import CriteriaCreate, JobCreate
from app.services import recruitment, screening, screening_ai

RUBRIC = "总分 100 分\n技能 40%\n经验 30%\n教育 15%\n项目 15%"
RESUME = "姓名：合成候选人\n仅限测试的个人简历。"


@pytest.fixture
async def owner(db):
    name = "agent_train_" + uuid4().hex
    user = User(username=name, email=name + "@example.org", hashed_password="test-only")
    db.add(user)
    await db.commit()
    return user.id


async def new_job(db, owner, title="数据分析师"):
    payload = JobCreate(title=title, content="负责指标体系搭建。")
    job, _ = await recruitment.create_job(db, owner, payload, uuid4())
    return job.id


async def standard(db, owner, job_id):
    criteria, _ = await recruitment.save_criteria(
        db, owner, CriteriaCreate(job_description_id=job_id, content=RUBRIC), uuid4()
    )
    return criteria


@pytest.fixture
async def position(db, owner):
    job = await new_job(db, owner)
    criteria = await standard(db, owner, job)
    return job, criteria.id


def upload(filename="简历.txt", text=RESUME):
    return UploadFile(file=BytesIO(text.encode()), filename=filename)


async def events(db, owner, card, answers, file=None):
    return [event async for event in training.execute(db, owner, card, answers, file)]


async def review(db, owner):
    card = await training.prepare(db, owner, "resume", "筛选简历", [])
    file = upload()
    values = await training.validate(db, owner, card, card["values"], file)
    return dict(await events(db, owner, card, values, file))["artifact"]


@pytest.fixture
async def applicant(db, owner, position):
    row = await review(db, owner)
    return UUID(row["id"])


async def test_empty_lists_and_unsupported_intents(db, owner):
    await new_job(db, owner)
    for intent, code in (
        ("resume", "CRITERIA_REQUIRED"),
        ("interview", "EVALUATION_REQUIRED"),
        ("write", "INVALID_INPUT"),
    ):
        with pytest.raises(AppError) as ex:
            await training.prepare(db, owner, intent, "请处理", [])
        assert ex.value.code == code


async def test_only_valid_current_inputs_can_start_scoring(db, owner, position):
    job, criteria = position
    card = await training.prepare(db, owner, "resume", "筛选简历", [])
    assert card["missing_fields"] == ["file"]
    with pytest.raises(AppError) as ex:
        await training.validate(db, uuid4(), card, card["values"], upload())
    assert ex.value.status == 404
    with pytest.raises(AppError) as ex:
        await training.validate(db, owner, card, {"job_description_id": str(uuid4())}, upload())
    assert ex.value.status == 422
    for file, code in [
        (None, "MISSING_FIELDS"),
        (upload("p.exe"), "UNSUPPORTED_FILE_TYPE"),
        (upload(text=""), "RESUME_UNREADABLE"),
    ]:
        with pytest.raises(AppError) as ex:
            await training.validate(db, owner, card, card["values"], file)
        assert ex.value.code == code
    with pytest.raises(AppError) as ex:
        await events(db, owner, card, card["values"])
    assert ex.value.code == "MISSING_FIELDS"
    file = upload()
    values = await training.validate(db, owner, card, card["values"], file)
    assert values == {"job_description_id": str(job)}
    assert "仅限测试" not in json.dumps(card, ensure_ascii=False)
    assert not await db.scalar(select(ResumeEvaluation.id).filter_by(owner_id=owner))
    stream = await events(db, owner, card, values, file)
    assert "仅限测试" not in json.dumps(stream, ensure_ascii=False)
    artifact = dict(stream)["artifact"]
    assert artifact["kind"] == "resume_evaluation"
    assert artifact["stats"] == {
        "total_score": 80,
        "criteria_id": str(criteria),
        "criteria_version": 1,
        "job_description_id": str(job),
        "mode": "demo",
    }
    item = await screening.get_evaluation(db, owner, UUID(artifact["id"]))
    assert item.status == "pending" and item.resume_text == RESUME
    assert (await screening.get_files(db, owner, [item.id]))[0][2] == RESUME.encode()


async def test_confirmed_basis_must_not_drift(db, owner, position):
    job, _ = position
    card = await training.prepare(db, owner, "resume", "筛选简历", [])
    file = upload()
    values = await training.validate(db, owner, card, card["values"], file)
    await standard(db, owner, job)
    with pytest.raises(AppError) as ex:
        await events(db, owner, card, values, file)
    assert ex.value.code == "CRITERIA_CHANGED"
    assert not await db.scalar(select(ResumeEvaluation.id).filter_by(owner_id=owner))


async def test_named_choice_and_same_name_require_explicit_selection(db, owner, position):
    job, _ = position
    first = await review(db, owner)
    second = await review(db, owner)
    named = await training.prepare(
        db, owner, "interview", "给合成候选人生成面试方案", [first, second]
    )
    assert named["missing_fields"] == ["resume_evaluation_id"]
    assert len(named["fields"][0]["options"]) == 2
    refer = await training.prepare(
        db, owner, "interview", "给刚才这位生成面试方案", [first, second]
    )
    assert refer["values"]["resume_evaluation_id"] == second["id"]
    await standard(db, owner, await new_job(db, owner, "测试工程师"))
    chosen = await training.prepare(db, owner, "resume", "按数据分析师岗位筛选", [])
    assert chosen["values"]["job_description_id"] == str(job)


async def test_plan_generated_only_on_confirmation_and_updated_in_place(db, owner, applicant):
    card = await training.prepare(db, owner, "interview", "给合成候选人生成面试方案", [])
    values = await training.validate(db, owner, card, card["values"], None)
    assert values["resume_evaluation_id"] == str(applicant)
    assert (await screening.get_evaluation(db, owner, applicant)).status == "pending"
    assert await screening.plan_for(db, owner, applicant) is None
    stream = await events(db, owner, card, values)
    artifact = dict(stream)["artifact"]
    plan = await screening.plan_for(db, owner, applicant)
    assert artifact["kind"] == "interview_plan" and artifact["id"] == str(plan.id)
    assert artifact["stats"]["resume_evaluation_id"] == str(applicant)
    assert plan.question_count == artifact["stats"]["question_count"] == 15
    assert plan.content == "".join(payload["text"] for kind, payload in stream if kind == "delta")
    assert (await screening.get_evaluation(db, owner, applicant)).status == "interview"
    with pytest.raises(AppError) as ex:
        await training.validate(db, owner, card, values, None)
    assert ex.value.code == "PLAN_CHANGED"
    again = await training.prepare(db, owner, "interview", "生成方案", [])
    assert "将替换已有方案" in again["fields"][0]["options"][0]["label"]
    result = dict(await events(db, owner, again, again["values"]))["artifact"]
    assert result["id"] == artifact["id"]


async def test_rejected_candidate_not_promoted(db, owner, applicant):
    card = await training.prepare(db, owner, "interview", "生成面试方案", [])
    await screening.set_status(db, owner, applicant, "rejected")
    with pytest.raises(AppError) as ex:
        await training.validate(db, owner, card, card["values"], None)
    assert ex.value.code == "INTERVIEW_REQUIRED"


@pytest.mark.parametrize("bad", ["只有一道题。", "文本\x00异常", "问" * 50001])
async def test_failed_plan_generation_never_promotes(db, owner, applicant, bad, monkeypatch):
    card = await training.prepare(db, owner, "interview", "生成面试方案", [])

    async def broken(resume, jd):
        assert resume == RESUME and jd == "负责指标体系搭建。"
        yield bad

    monkeypatch.setattr(screening_ai, "generate_plan", broken)
    with pytest.raises(AppError) as ex:
        await events(db, owner, card, card["values"])
    assert ex.value.code in {"CONTENT_BELOW_THRESHOLD", "GENERATION_FAILED"}
    assert (await screening.get_evaluation(db, owner, applicant)).status == "pending"
    assert await screening.plan_for(db, owner, applicant) is None


async def test_failed_commit_rolls_back_both_plan_and_status(db, owner, applicant, monkeypatch):
    card = await training.prepare(db, owner, "interview", "生成面试方案", [])

    async def fail():
        raise SQLAlchemyError("injected")

    monkeypatch.setattr(db, "commit", fail)
    with pytest.raises(AppError) as ex:
        await events(db, owner, card, card["values"])
    assert ex.value.code == "SAVE_FAILED"
    assert (await screening.get_evaluation(db, owner, applicant)).status == "pending"
    assert await screening.plan_for(db, owner, applicant) is None


async def test_concurrent_plan_edit_is_not_overwritten(db, owner, applicant, monkeypatch, sessions):
    await screening.set_status(db, owner, applicant, "interview")
    card = await training.prepare(db, owner, "interview", "生成面试方案", [])

    async def edited_elsewhere(resume, jd):
        async with sessions() as other:
            await screening.save_plan(other, owner, applicant, "人工修改内容", 15, uuid4())
        yield screening_ai._demo_plan(jd)

    monkeypatch.setattr(screening_ai, "generate_plan", edited_elsewhere)
    with pytest.raises(AppError) as ex:
        await events(db, owner, card, card["values"])
    assert ex.value.code == "PLAN_CHANGED"
    assert (await screening.plan_for(db, owner, applicant)).content == "人工修改内容"


async def test_exam_card_uses_training_entry(db, owner):
    card = await training.prepare(db, owner, "exam", "出单选题共1题10分", [])
    answers = {**card["values"], "title": "培训入门", "subject": "培训"}
    valid = await training.validate(db, owner, card, answers, None)
    artifact = dict(await events(db, owner, card, valid))["artifact"]
    assert artifact["kind"] == "exam" and artifact["stats"]["question_count"] == 1
