"""智能体出题。待确认卡只保存材料选项与 ID，确认后才读取正文、生成和保存。"""

from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

from pydantic import Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.cards import field, make_card
from app.core.errors import AppError
from app.models.knowledge import Document, KnowledgeBase
from app.models.screening import InterviewPlan, ResumeEvaluation
from app.schemas.exam import ExamConfig, Name, PaperIn
from app.services import exam_ai, exams, screening
from app.services.exam_rules import parse_questions
from app.services.generation import MAX_CONTENT


class ExamOrder(ExamConfig):
    title: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")
    subject: Name
    plan_id: UUID | None = None


async def prepare(db: AsyncSession, owner: UUID, text: str, recent: list[dict]) -> dict:
    parsed = await exam_ai.intent(text)
    docs = await db.execute(
        select(Document.id, Document.file_name, KnowledgeBase.name)
        .join(KnowledgeBase)
        .where(
            Document.owner_id == owner,
            Document.processing_status == "completed",
            Document.extracted_content != "",
        )
        .order_by(Document.created_at.desc(), Document.id)
        .limit(100)
    )
    documents = [
        {"value": str(i), "label": f"{kb} · {name} · {str(i)[:8]}"} for i, name, kb in docs
    ]
    plans = await db.execute(
        select(
            InterviewPlan.id,
            InterviewPlan.updated_at,
            ResumeEvaluation.candidate_name,
            ResumeEvaluation.job_title,
        )
        .join(ResumeEvaluation)
        .where(InterviewPlan.owner_id == owner, ResumeEvaluation.owner_id == owner)
        .order_by(InterviewPlan.updated_at.desc(), InterviewPlan.id)
        .limit(100)
    )
    last = next((a["id"] for a in reversed(recent) if a["kind"] == "interview_plan"), None)
    choices, versions = [], {}
    for i, updated, candidate, job in plans:
        key = str(i)
        versions[key] = updated.isoformat()
        label = f"{job} · {candidate} · {key[:8]}"
        if key == last:
            choices.insert(0, {"value": key, "label": "本会话最近生成 · " + label})
        else:
            choices.append({"value": key, "label": label})
    fields = [
        field("title", "试卷名称"),
        field("subject", "考试科目"),
        field(
            "question_types",
            "题型",
            "multiselect",
            options=[{"value": k, "label": v + "题"} for k, v in exam_ai.LABELS.items()],
        ),
        field("question_count", "总题数", "number"),
        field("total_score", "总分", "number"),
        field("document_ids", "出题材料", "multiselect", required=False, options=documents),
        field("plan_id", "参考面试方案", "select", required=False, options=choices),
        field(
            "extra",
            "出题要求",
            "textarea",
            required=False,
            placeholder="例如，重点考查入职报到流程",
        ),
    ]
    return make_card(
        "exam",
        "确认出题并保存试卷",
        "可选最多 10 份知识库文档和 1 份面试方案（各列出最近 100 条）。真实模式会将所选正文发送给模型。"
        "不选材料则按科目和出题要求生成。保存后请核对题目再分享。",
        fields,
        {
            "title": "",
            "subject": "",
            "document_ids": [],
            "plan_id": "",
            "extra": "",
            **{k: parsed[k] for k in exam_ai.FIELDS},
        },
        private={"key": str(uuid4()), "plans": versions},
    )


async def _material(db: AsyncSession, owner: UUID, card: dict, order: ExamOrder) -> str:
    body = await exam_ai.material(db, owner, order.document_ids)
    if order.plan_id:
        plan = await screening.get_plan(db, owner, order.plan_id)
        if plan.updated_at.isoformat() != card["_private"]["plans"].get(str(plan.id)):
            raise AppError(409, "PLAN_CHANGED", "所选面试方案已变更，请重新发起出题。")
        body = "\n\n".join(filter(None, (body, plan.content)))
        if len(body) > exam_ai.LIMIT:
            raise AppError(422, "MATERIAL_TOO_LONG", "所选文档与面试方案合计超过 50,000 字符")
    return body


async def validate(db: AsyncSession, owner: UUID, card: dict, values: dict) -> dict:
    data = dict(values)
    if data.get("plan_id") == "":
        data["plan_id"] = None
    if data.keys() - {f["name"] for f in card["fields"]}:
        raise AppError(422, "INVALID_INPUT", "确认内容包含未声明的字段")
    try:
        order = ExamOrder.model_validate(data)
    except ValidationError:
        raise AppError(
            422,
            "INVALID_INPUT",
            "请核对试卷名称、科目、题型和材料。总题数须为 1 至 100，至少每种题型一题，总分不低于题数且不超过 10000。",
        ) from None
    await _material(db, owner, card, order)
    return order.model_dump(mode="json", exclude={"question_counts"})


async def execute(
    db: AsyncSession, owner: UUID, card: dict, values: dict
) -> AsyncGenerator[tuple[str, dict], None]:
    order = ExamOrder.model_validate(values)
    body = await _material(db, owner, card, order)
    await db.rollback()
    config = ExamConfig.model_validate(order.model_dump(exclude={"title", "subject", "plan_id"}))
    prompt = f"考试科目为{order.subject}。{order.extra}"
    if order.plan_id:
        prompt += "\n只参考面试方案中的能力要求，不在题面中披露候选人信息。"
    progress = {"node": "exam_execute", "step": "生成并校验试卷"}
    yield "progress", {**progress, "status": "running"}
    content = ""
    offset = shown = 0
    async for chunk in exam_ai.generate(config.model_copy(update={"extra": prompt}), body):
        content += chunk
        if len(content) > MAX_CONTENT or "\x00" in chunk:
            raise AppError(502, "GENERATION_FAILED", "生成内容超长或格式有误，请重新生成。")
        # 不把六段原文、答案或解析写进聊天历史。遇到下一道分隔符才展示上一道完整题干。
        while (end := content.find("***", offset)) != -1:
            ready, _ = parse_questions(content[offset:end])
            offset = end + 3
            if ready and shown < 100:
                shown += 1
                yield "delta", {"text": f"{shown}. {ready[0].question_text[:180]}\n"}
    stats = exam_ai.preview(content, not body)
    questions = stats.pop("questions")
    if len(questions) > 100:
        raise AppError(422, "GENERATION_FAILED", "模型返回超过 100 道题，请减少题目后重试")
    paper = PaperIn(title=order.title, subject=order.subject, config=config, questions=questions)
    yield "progress", {**progress, "status": "done"}
    for i, q in enumerate(paper.questions[shown:], shown + 1):
        yield "delta", {"text": f"{i}. {q.question_text[:180]}\n"}
    saved, _ = await exams.save_paper(db, owner, paper, key=UUID(card["_private"]["key"]))
    stats.update(question_count=saved.question_count, total_score=saved.total_score)
    yield "artifact", {"kind": "exam", "id": str(saved.id), "title": saved.title, "stats": stats}
    yield (
        "delta",
        {
            "text": f"\n试卷已保存，共 {saved.question_count} 题，满分 {saved.total_score:g} 分。解析失败 {stats['failed_blocks']} 块。请核对内容后再分享。"
        },
    )
