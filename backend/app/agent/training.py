"""M05 的简历、面试方案和出题确认。业务写入均在 execute 中完成。"""

import re
from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import training_exam
from app.agent.cards import field, make_card
from app.core.errors import AppError
from app.models.recruitment import JobDescription as Job
from app.models.recruitment import ScoringCriteria as Criteria
from app.models.screening import InterviewPlan as Plan
from app.models.screening import ResumeEvaluation as Evaluation
from app.schemas.recruitment import CriteriaRead
from app.services import recruitment, resume_files, screening, screening_ai
from app.services.generation import MAX_CONTENT


def _suggest(rows, text: str, recent: list[dict], kind: str) -> str:
    # 只预选唯一命中的目标，重名时交给 HR 根据标签和标识选择。
    matches = [str(r.id) for r in rows if r.name and r.name in text]
    if matches:
        return matches[0] if len(matches) == 1 else ""
    if re.search("刚才|刚刚|上一|这位|这个|该岗位|这份", text):
        latest = next((a["id"] for a in reversed(recent) if a["kind"] == kind), None)
        return latest if latest in {str(row.id) for row in rows} else ""
    return str(rows[0].id) if len(rows) == 1 else ""


async def prepare(
    db: AsyncSession, owner: UUID, intent: str, text: str, recent: list[dict]
) -> dict:
    if intent == "exam":
        return await training_exam.prepare(db, owner, text, recent)
    if intent == "resume":
        rows = (
            await db.execute(
                select(
                    Job.id,
                    Job.title.label("name"),
                    Job.updated_at,
                    Criteria.id.label("criteria_id"),
                    Criteria.version,
                )
                .join(Criteria, Criteria.job_description_id == Job.id)
                .where(
                    Job.owner_id == owner,
                    Job.status != "archived",
                    Criteria.owner_id == owner,
                    Criteria.status == "active",
                )
                .order_by(Job.updated_at.desc(), Job.id)
                .limit(100)
            )
        ).all()
        if not rows:
            raise AppError(409, "CRITERIA_REQUIRED", "请先创建岗位，并为该岗位保存评分标准。")
        options = [
            {"value": str(row.id), "label": f"{row.name} · 标准 v{row.version} · {str(row.id)[:8]}"}
            for row in rows
        ]
        return make_card(
            intent,
            "确认简历评分",
            "请选择有启用标准的岗位（最近 100 个）并上传一份简历，最大 10 MiB。"
            "确认后保存原件与评分。真实模式会向 Dify 发送简历正文、岗位名和标准，请先确认已获授权。",
            [
                field("job_description_id", "目标岗位", "select", options=options),
                field("file", "简历文件", "file"),
            ],
            {"job_description_id": _suggest(rows, text, recent, "jd")},
            {
                "sources": {
                    str(row.id): [str(row.criteria_id), row.updated_at.isoformat()] for row in rows
                }
            },
        )
    if intent != "interview":
        raise AppError(422, "INVALID_INPUT", "不支持的确认类型")
    rows = (
        await db.execute(
            select(
                Evaluation.id,
                Evaluation.candidate_name.label("name"),
                Evaluation.filename,
                Evaluation.job_title,
                Evaluation.total_score,
                Plan.updated_at.label("plan_at"),
            )
            .outerjoin(
                Plan, (Plan.resume_evaluation_id == Evaluation.id) & (Plan.owner_id == owner)
            )
            .where(Evaluation.owner_id == owner, Evaluation.status.in_(("pending", "interview")))
            .order_by(Evaluation.created_at.desc(), Evaluation.id)
            .limit(100)
        )
    ).all()
    if not rows:
        raise AppError(409, "EVALUATION_REQUIRED", "请先上传并评分简历，选择待定或面试中的候选人。")
    options = [
        {
            "value": str(row.id),
            "label": f"{row.name or row.filename} · {row.job_title} · {row.total_score:g} 分 · {str(row.id)[:8]}"
            + (" · 将替换已有方案" if row.plan_at else ""),
        }
        for row in rows
    ]
    return make_card(
        intent,
        "确认面试方案",
        "请选择待定或面试中的候选人（最近 100 条）。确认后将其标为面试并保存方案，已有方案将被替换。"
        "真实模式会向 Dify 发送评分时的简历和岗位正文。不会安排会议或发送邀请。",
        [field("resume_evaluation_id", "候选人", "select", options=options)],
        {"resume_evaluation_id": _suggest(rows, text, recent, "resume_evaluation")},
        {
            "sources": {str(r.id): r.plan_at.isoformat() if r.plan_at else None for r in rows},
            "key": str(uuid4()),
        },
    )


def _selected(card: dict, values: dict, name: str) -> UUID:
    value = values.get(name)
    if not isinstance(value, str) or value not in card["_private"]["sources"]:
        raise AppError(422, "INVALID_INPUT", "请选择当前确认卡中的有效选项", {"fields": [name]})
    return UUID(value)


async def _basis(db, owner, card, job_id):
    job = await recruitment.get_job(db, owner, job_id)
    criteria = await recruitment.latest_criteria(db, owner, job_id)
    if (
        job.status == "archived"
        or not isinstance(criteria, CriteriaRead)
        or card["_private"]["sources"][str(job_id)]
        != [str(criteria.id), job.updated_at.isoformat()]
    ):
        raise AppError(409, "CRITERIA_CHANGED", "岗位或评分标准已变更，请重新发起筛选。")
    return job, criteria


async def _candidate(db, owner, card, evaluation_id):
    candidate = await screening.get_evaluation(db, owner, evaluation_id)
    if candidate.status not in {"pending", "interview"}:
        raise AppError(409, "INTERVIEW_REQUIRED", "该候选人已被拒绝，请先在简历筛选页核实状态。")
    plan = await screening.plan_for(db, owner, evaluation_id)
    plan_at = plan.updated_at if plan else None
    if (plan_at.isoformat() if plan_at else None) != card["_private"]["sources"][
        str(evaluation_id)
    ]:
        raise AppError(409, "PLAN_CHANGED", "面试方案已变更，请重新发起确认。")
    return candidate, plan_at


async def validate(
    db: AsyncSession, owner: UUID, card: dict, values: dict, file: UploadFile | None
) -> dict:
    if card["type"] == "exam":
        return await training_exam.validate(db, owner, card, values)
    if card["type"] == "resume":
        job_id = _selected(card, values, "job_description_id")
        await _basis(db, owner, card, job_id)
        if file is None:
            raise AppError(422, "MISSING_FIELDS", "请上传简历文件", {"fields": ["file"]})
        # 本次请求内复用解析结果，附件和正文不进入卡片、检查点或消息。
        file._agent_resume = await resume_files.read_resume(file)
        return {"job_description_id": str(job_id)}
    evaluation_id = _selected(card, values, "resume_evaluation_id")
    await _candidate(db, owner, card, evaluation_id)
    return {"resume_evaluation_id": str(evaluation_id)}


async def execute(
    db: AsyncSession, owner: UUID, card: dict, values: dict, file: UploadFile | None
) -> AsyncGenerator[tuple[str, dict], None]:
    if card["type"] == "exam":
        async for event in training_exam.execute(db, owner, card, values):
            yield event
        return
    if card["type"] == "resume":
        document = getattr(file, "_agent_resume", None)
        if not document:
            raise AppError(422, "MISSING_FIELDS", "请重新上传简历文件")
        yield "progress", {"node": "resume_execute", "step": "按岗位标准评分", "status": "running"}
        job_id = _selected(card, values, "job_description_id")
        job, criteria = await _basis(db, owner, card, job_id)
        await db.rollback()
        row = await screening.evaluate_document(db, owner, job, criteria, document)
        name = row.candidate_name or row.filename
        yield (
            "artifact",
            {
                "kind": "resume_evaluation",
                "id": str(row.id),
                "title": f"{name} · {row.job_title}",
                "stats": {
                    "job_description_id": str(job_id),
                    "criteria_id": str(criteria.id),
                    "criteria_version": criteria.version,
                    "total_score": row.total_score,
                    "mode": row.mode,
                },
            },
        )
        prefix = "离线示例，" if row.mode == "demo" else ""
        yield (
            "delta",
            {
                "text": f"{prefix}{name} 的简历评分为 {row.total_score:g} 分，使用「{row.job_title}」标准 v{criteria.version}。"
                "当前为待定，请核对简历与评分依据后决定是否进入面试。"
            },
        )
        yield "progress", {"node": "resume_execute", "step": "简历评分完成", "status": "done"}
        return

    yield (
        "progress",
        {"node": "interview_execute", "step": "依据简历和岗位生成面试方案", "status": "running"},
    )
    evaluation_id = _selected(card, values, "resume_evaluation_id")
    candidate, expected = await _candidate(db, owner, card, evaluation_id)
    name, resume, jd = (
        candidate.candidate_name or candidate.filename,
        candidate.resume_text,
        candidate.jd_content,
    )
    await db.rollback()
    parts, length = [], 0
    async for chunk in screening_ai.generate_plan(resume, jd):
        length += len(chunk)
        if length > MAX_CONTENT or "\x00" in chunk:
            raise AppError(502, "GENERATION_FAILED", "面试方案超长或格式有误，请重新生成。")
        parts.append(chunk)
        yield "delta", {"text": chunk}
    content = "".join(parts)
    stats = screening_ai.check_plan(content)
    plan = await screening.save_plan(
        db,
        owner,
        evaluation_id,
        content,
        stats["question_count"],
        UUID(card["_private"]["key"]),
        confirm_interview=True,
        expected_plan_at=expected,
    )
    yield (
        "artifact",
        {
            "kind": "interview_plan",
            "id": str(plan.id),
            "title": f"{name} · 面试方案",
            "stats": {"resume_evaluation_id": str(evaluation_id), **stats},
        },
    )
    yield (
        "progress",
        {"node": "interview_execute", "step": "面试方案已保存，候选人已标为面试", "status": "done"},
    )
