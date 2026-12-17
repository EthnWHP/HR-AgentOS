"""M12 个人活动与待办。只投影列表所需的名称和跳转标识，不读取正文、附件或令牌。"""

import logging
from typing import Literal
from uuid import UUID

from sqlalchemy import String, cast, func, literal, select, union_all
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation
from app.models.exam import Exam, ExamResult
from app.models.interview import Interview
from app.models.knowledge import Document
from app.models.mail import MailAttachment, Mailbox, MailSubmission
from app.models.recruitment import JobDescription
from app.models.screening import InterviewPlan, ResumeEvaluation

logger = logging.getLogger(__name__)
Kind = Literal[
    "jd", "resume", "conversation", "plan", "interview", "document", "exam", "result", "email"
]

# 来源名称同时用于降级提示，动作描述对应记录首次创建（成绩取提交时间）。
EVENTS = {
    "jd": ("岗位", "创建岗位"),
    "resume": ("简历", "完成简历评价"),
    "conversation": ("会话", "新建会话"),
    "plan": ("面试方案", "生成面试方案"),
    "interview": ("面试", "安排面试"),
    "document": ("文档", "上传知识库文档"),
    "exam": ("试卷", "创建试卷"),
    "result": ("成绩", "收到考试答卷"),
    "email": ("邮件", "邮件已提交至发送服务器"),
}


def _activities(owner: UUID):
    def records(model, description, target=None):
        user = model.author_id if model in (Exam, ExamResult) else model.owner_id
        created = ExamResult.submit_time if model is ExamResult else model.created_at
        return select(
            model.id,
            created.label("created_at"),
            description.label("description"),
            cast(target, String).label("target"),
        ).where(user == owner)

    candidate = func.concat(ResumeEvaluation.candidate_name, " · ", ResumeEvaluation.job_title)
    return {
        "jd": records(JobDescription, JobDescription.title),
        "resume": records(ResumeEvaluation, candidate, ResumeEvaluation.job_description_id),
        "conversation": records(Conversation, Conversation.title, Conversation.source),
        "plan": records(InterviewPlan, candidate, InterviewPlan.resume_evaluation_id)
        .join(ResumeEvaluation, ResumeEvaluation.id == InterviewPlan.resume_evaluation_id)
        .where(ResumeEvaluation.owner_id == owner, ResumeEvaluation.status == "interview"),
        "interview": records(
            Interview, func.concat(Interview.candidate_name, " · ", Interview.job_title)
        ).where(~Interview.cancelled),
        "document": records(Document, Document.file_name, Document.knowledge_base_id),
        "exam": records(Exam, Exam.title),
        "result": records(
            ExamResult,
            func.concat(ExamResult.student_name, " · ", ExamResult.exam_name),
            ExamResult.exam_id,
        ),
        # 投递凭据可能比会话保留更久。会话已删除或不属于本人时不提供跳转。
        "email": records(MailSubmission, Conversation.title, MailSubmission.conversation_id)
        .join(Conversation, Conversation.id == MailSubmission.conversation_id)
        .where(
            MailSubmission.status == "submitted",
            Conversation.owner_id == owner,
            Conversation.source == "workbench",
        ),
    }


def _event(row):
    key = str(row.id)
    # 路径由服务端白名单决定，业务文本不参与路径或查询参数拼接。
    route, params = {
        "jd": (f"/recruitment/jd/{key}", {}),
        "resume": ("/recruitment/resumes", {"job": row.target, "evaluation": key}),
        "conversation": (
            "/knowledge/ask" if row.target == "knowledge" else "/agent",
            {"conversation_id": key},
        ),
        "plan": ("/recruitment/interview-plans", {"evaluation": row.target}),
        "interview": ("/recruitment/interviews", {"id": key}),
        "document": ("/knowledge", {"kb_id": row.target}),
        "exam": (f"/exams/{key}/edit", {}),
        "result": ("/exams/results", {"exam_id": row.target, "result_id": key}),
        "email": ("/agent", {"conversation_id": row.target}),
    }[row.kind]
    return {
        "id": f"{row.kind}:{key}",
        "kind": row.kind,
        "title": EVENTS[row.kind][1],
        "description": row.description,
        "created_at": row.created_at,
        "route": route,
        "params": params,
    }


async def _read(db: AsyncSession, sources: dict, *, page: int = 1, size: int | None = None):
    """正常时一次 UNION ALL。失败时用保存点隔离异常源，再对可用集合整体分页。"""

    async def query(parts):
        rows = union_all(
            *(stmt.add_columns(literal(kind).label("kind")) for kind, stmt in parts.items())
        ).subquery()
        if size is None:  # 待办每类最多返回一行，数量由 SQL 统计。
            data = (await db.execute(select(rows))).all()
            return data, sum(row.quantity for row in data)
        stmt = (
            select(rows, func.count().over().label("total"))
            .order_by(rows.c.created_at.desc(), rows.c.kind, rows.c.id)
            .offset((page - 1) * size)
            .limit(size)
        )
        data = (await db.execute(stmt)).all()
        if data:
            return data, data[0].total
        total = await db.scalar(select(func.count()).select_from(rows)) if page > 1 else 0
        return data, total

    async def attempt(parts):
        try:
            async with db.begin_nested():
                return await query(parts)
        except SQLAlchemyError as exc:
            # 失联无法靠保存点恢复，交给统一异常处理返回 503。
            if not db.is_active or getattr(exc, "connection_invalidated", False):
                raise
            logger.warning("activity sources=%s error=%s", ",".join(parts), type(exc).__name__)
            return None

    result = await attempt(sources)
    if result is not None:
        return *result, []
    available, failed = {}, []
    for kind, stmt in sources.items():
        if len(sources) == 1 or await attempt({kind: stmt}) is None:
            failed.append(kind)
        else:
            available[kind] = stmt
    data, total = await query(available) if available else ([], 0)
    return data, total, failed


async def recent_activities(db: AsyncSession, owner: UUID, page: int, size: int, kind: Kind | None):
    sources = _activities(owner)
    if kind:
        sources = {kind: sources[kind]}
    rows, total, failed = await _read(db, sources, page=page, size=size)
    return {
        "items": [_event(row) for row in rows],
        "total": total,
        "page": page,
        "size": size,
        "unavailable": [EVENTS[key][0] for key in failed],
    }


def _tasks(owner: UUID):
    # 同一类别只传最早一条的定位参数。窗口计数在 LIMIT 之前计算。
    def count(model, target, *conditions):
        return (
            select(target.label("target"), func.count().over().label("quantity"))
            .where(model.owner_id == owner, *conditions)
            .order_by(model.created_at, model.id)
            .limit(1)
        )

    def attachments(status):
        return count(
            MailAttachment,
            MailAttachment.config_id,
            MailAttachment.status == status,
            MailAttachment.evaluation_id.is_(None),
            Mailbox.owner_id == owner,
            Mailbox.enabled,
            ~Mailbox.removed,
        ).join(Mailbox, MailAttachment.config_id == Mailbox.id)

    return {
        "failed_mailbox": count(
            Mailbox,
            Mailbox.id,
            Mailbox.enabled,
            ~Mailbox.removed,
            Mailbox.connection_status == "error",
        ),
        "pending_attachment": attachments("pending"),
        "failed_attachment": attachments("failed"),
        "pending_resume": count(
            ResumeEvaluation, ResumeEvaluation.id, ResumeEvaluation.status == "pending"
        ),
        "review_interview": count(
            Interview, Interview.id, ~Interview.cancelled, Interview.draft.is_not(None)
        ),
        "analyze_interview": count(
            Interview,
            Interview.id,
            ~Interview.cancelled,
            Interview.draft.is_(None),
            Interview.transcript.is_not(None),
            Interview.analysis_status.in_(("transcript_ready", "failed")),
        ),
        "failed_document": count(
            Document, Document.knowledge_base_id, Document.processing_status == "failed"
        ),
    }


TASKS = {
    "pending_resume": ("简历待定", "/recruitment/resumes", "status"),
    "review_interview": ("面试转写草稿待复核", "/recruitment/interviews", "id"),
    "analyze_interview": ("面试逐字稿待分析或重试", "/recruitment/interviews", "id"),
    "failed_document": ("知识库文档处理失败", "/knowledge", "kb_id"),
    "failed_mailbox": ("邮箱连接失败", "/mailboxes", "config_id"),
    "pending_attachment": ("简历附件待评分", "/mailboxes", "config_id"),
    "failed_attachment": ("简历附件评分失败", "/mailboxes", "config_id"),
}


async def notifications(db: AsyncSession, owner: UUID):
    rows, total, failed = await _read(db, _tasks(owner))
    items = []
    for row in rows:
        title, route, param = TASKS[row.kind]
        value = "pending" if row.kind == "pending_resume" else str(row.target)
        items.append(
            {
                "kind": row.kind,
                "title": title,
                "count": row.quantity,
                "route": route,
                "params": {param: value},
            }
        )
    return {"items": items, "total": total, "unavailable": [TASKS[key][0] for key in failed]}
