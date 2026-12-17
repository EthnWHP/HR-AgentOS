"""M05 复用 M09。临时 PostgreSQL 隔离账号，模型用演示模板或替身。"""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.agent import training_exam
from app.agent.cards import merge
from app.core.errors import AppError
from app.models.exam import Exam
from app.models.knowledge import Document, KnowledgeBase
from app.services import exam_ai, exams, screening

REQUEST = "请出单选题、判断题，共3题，总分100分。"
LABELS = {"title": "数据培训考试", "subject": "数据建模"}


@pytest.fixture
async def owner(client):
    return UUID((await client.get("/api/v1/auth/me")).json()["id"])


@pytest.fixture
async def materials(db, owner):
    kb = KnowledgeBase(owner_id=owner, name="培训", is_public=True)
    db.add(kb)
    await db.flush()
    doc = Document(
        owner_id=owner,
        knowledge_base_id=kb.id,
        file_name="内部手册.md",
        file_size=120,
        content_hash="a" * 64,
        embedding_model="demo",
        extracted_content="手册正文",
        processing_status="completed",
    )
    db.add(doc)
    row = await screening.create_evaluation(
        db,
        owner,
        job_description_id=uuid4(),
        job_title="数据模型师",
        jd_content="岗位原文",
        criteria_content="评分原文",
        filename="合成.txt",
        resume_text="简历原文",
        candidate_name="林青",
        candidate_position="分析",
        education="本科",
        school="大学",
        metrics=[],
        model_score=75,
        total_score=75,
        mode="demo",
        status="interview",
    )
    plan = await screening.save_plan(db, owner, row.id, "面试方案内容", 15, uuid4())
    return {"document_ids": [str(doc.id)], "plan_id": str(plan.id)}


async def paper_count(db, owner):
    return await db.scalar(select(func.count()).select_from(Exam).where(Exam.author_id == owner))


async def test_exam_after_plan(db, owner, materials, monkeypatch):
    recent = [{"kind": "interview_plan", "id": materials["plan_id"]}]
    card = await training_exam.prepare(db, owner, REQUEST, recent)
    assert card["type"] == "exam" and card["missing_fields"] == ["title", "subject"]
    assert not card["values"]["plan_id"] and not card["values"]["document_ids"]
    assert "本会话最近生成" in str(card) and "内部手册.md" in str(card)
    assert all(text not in str(card) for text in ["手册正文", "简历原文", "面试方案内容"])

    def unexpected(*args):
        pytest.fail("确认后不应再次解析需求")

    monkeypatch.setattr(exam_ai, "intent", unexpected)
    values = merge(card, {**LABELS, **materials}, submit=True)["values"]
    validated = await training_exam.validate(db, owner, card, values)
    assert await paper_count(db, owner) == 0
    assert "手册正文" not in str(validated)
    deltas = []

    async def generate(config, body):
        assert config.question_count == 3 and config.total_score == 100
        assert LABELS["subject"] in config.extra
        assert body == "手册正文\n\n面试方案内容"
        yield "***合规操作|单选|甲;乙|B|20|解析原文**"
        yield "*缺段***"
        assert any("合规操作" in d for d in deltas)
        yield "判断题干|判断||正确|25|解析原文"

    monkeypatch.setattr(exam_ai, "generate", generate)
    artifacts = []
    async for kind, data in training_exam.execute(db, owner, card, validated):
        if kind == "delta":
            deltas.append(data["text"])
        if kind == "artifact":
            assert await paper_count(db, owner) == 1
            artifacts.append(data)
    [artifact] = artifacts
    assert artifact["kind"] == "exam"
    assert artifact["stats"] == {
        "question_count": 2,
        "total_score": 45,
        "parsed_count": 2,
        "failed_blocks": 1,
        "material_missing": False,
    }
    assert "".join(deltas).count("合规操作") == 1 and "判断题干" in "".join(deltas)
    paper = await exams.get_paper(db, owner, UUID(artifact["id"]))
    assert paper.config.document_ids == [UUID(materials["document_ids"][0])]
    assert paper.total_score == 45 and paper.questions[0].correct_answer == "B"
    assert "解析原文" not in str(deltas) and paper.share_token not in str(artifact)


async def test_optional_material_and_partial_intent(db, owner):
    card = await training_exam.prepare(db, owner, "出一道判断题", [])
    assert {"question_count", "total_score"} <= set(card["missing_fields"])
    values = merge(card, {**LABELS, "question_count": 1, "total_score": 20}, submit=True)["values"]
    checked = await training_exam.validate(db, owner, card, values)
    events = [event async for event in training_exam.execute(db, owner, card, checked)]
    stats = dict(events)["artifact"]["stats"]
    assert stats["material_missing"] and stats["total_score"] == 20


async def test_material_scope_and_revalidation(db, owner, materials, other_client, monkeypatch):
    other = UUID((await other_client.get("/api/v1/auth/me")).json()["id"])
    other_card = await training_exam.prepare(db, other, REQUEST, [])
    assert "内部手册.md" not in str(other_card) and "林青" not in str(other_card)
    card = await training_exam.prepare(db, owner, REQUEST, [])
    base = {**card["values"], **LABELS}
    for name, value in materials.items():
        with pytest.raises(AppError) as denied:
            await training_exam.validate(db, other, other_card, {**base, name: value})
        assert denied.value.status == 404
    with monkeypatch.context() as patch:
        patch.setattr(exam_ai, "LIMIT", 6)
        with pytest.raises(AppError) as long:
            await training_exam.validate(db, owner, card, {**base, **materials})
        assert long.value.code == "MATERIAL_TOO_LONG"
    checked = await training_exam.validate(db, owner, card, {**base, **materials})
    plan = await screening.get_plan(db, owner, UUID(materials["plan_id"]))
    await screening.save_plan(db, owner, plan.resume_evaluation_id, "修订版", 15, uuid4())
    with pytest.raises(AppError) as changed:
        await training_exam.validate(db, owner, card, {**base, **materials})
    assert changed.value.code == "PLAN_CHANGED"
    await screening.delete_plan(db, owner, UUID(materials["plan_id"]))
    with pytest.raises(AppError) as removed:
        async for _ in training_exam.execute(db, owner, card, checked):
            pytest.fail("所选材料失效应在生成前终止")
    assert removed.value.status == 404 and await paper_count(db, owner) == 0


async def test_exam_validation_and_failed_generation(db, owner, monkeypatch):
    card = await training_exam.prepare(db, owner, REQUEST, [])
    values = {**card["values"], **LABELS}
    for invalid in [
        {"title": ""},
        {"subject": "x" * 101},
        {"question_count": 1},
        {"question_count": "10道"},
        {"total_score": True},
        {"question_types": []},
        {"plan_id": "bad"},
        {"duration_minutes": 30},
        {"extra": "x" * 2001},
        {"document_ids": [str(uuid4()) for _ in range(11)]},
    ]:
        with pytest.raises(AppError) as error:
            await training_exam.validate(db, owner, card, {**values, **invalid})
        assert error.value.status == 422

    checked = await training_exam.validate(db, owner, card, values)
    bad_outputs = iter(["***坏题块", "***题|判断||对|1|说明" * 101, "x" * 50001])

    async def generate(config, body):
        yield next(bad_outputs)

    monkeypatch.setattr(exam_ai, "generate", generate)
    for code in ["CONTENT_BELOW_THRESHOLD", "GENERATION_FAILED", "GENERATION_FAILED"]:
        with pytest.raises(AppError) as error:
            async for kind, _ in training_exam.execute(db, owner, card, checked):
                assert kind != "artifact"
        assert error.value.code == code and await paper_count(db, owner) == 0
