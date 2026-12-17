"""培训考试。分享和成绩只投影获准字段，阅卷始终使用库内试题。"""

import csv
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from secrets import token_urlsafe
from unicodedata import normalize
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, func, insert, literal_column, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.core.errors import AppError
from app.models.exam import Exam, ExamResult, Question
from app.schemas.exam import ExamConfig, PaperIn, QuestionIn, QuestionType, SubmitIn
from app.schemas.knowledge import Page
from app.services import exam_ai
from app.services.recruitment import _claim_key

EXPORT_LIMIT = 5000


class PaperSummary(BaseModel):
    id: UUID
    title: str
    subject: str
    share_token: str
    total_score: float
    question_count: int
    created_at: datetime
    updated_at: datetime


class PublicQuestion(BaseModel):
    id: UUID
    question_type: QuestionType
    question_text: str
    options: list[str]
    score: float


class AuthorQuestion(PublicQuestion):
    correct_answer: str
    explanation: str


class PaperDetail(PaperSummary):
    config: ExamConfig
    questions: list[AuthorQuestion]


class PublicHeader(BaseModel):
    title: str
    subject: str
    duration_minutes: int


class SharedPaper(BaseModel):
    exam: PublicHeader
    questions: list[PublicQuestion]


class ReceiptItem(BaseModel):
    id: UUID
    score: float


class Receipt(BaseModel):
    result_id: UUID
    score: float
    full_score: float
    questions: list[ReceiptItem]


class ResultSummary(BaseModel):
    id: UUID
    exam_id: UUID
    exam_name: str
    student_name: str
    department: str
    submit_time: datetime
    full_score: float
    score: float


class MarkedQuestion(PublicQuestion):
    correct_answer: str
    student_answer: str | list[str]
    full_score: float


class ResultDetail(ResultSummary):
    questions: list[MarkedQuestion]


async def list_papers(db: AsyncSession, owner: UUID, search: str, page: int, size: int):
    filters = [Exam.author_id == owner]
    if search:
        filters.append(
            or_(
                Exam.title.icontains(search, autoescape=True),
                Exam.subject.icontains(search, autoescape=True),
            )
        )
    total = await db.scalar(select(func.count()).select_from(Exam).where(*filters))
    count = select(func.count()).select_from(Question).where(Question.exam_id == Exam.id)
    rows = await db.execute(
        select(
            Exam.id,
            Exam.title,
            Exam.subject,
            Exam.share_token,
            Exam.total_score,
            Exam.created_at,
            Exam.updated_at,
            count.scalar_subquery().label("question_count"),
        )
        .where(*filters)
        .order_by(Exam.created_at.desc(), Exam.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return Page[PaperSummary](items=rows.mappings().all(), total=total, page=page, size=size)


async def owned_paper(db: AsyncSession, owner: UUID, paper_id: UUID, *, edit: bool = False) -> Exam:
    stmt = select(Exam).filter_by(id=paper_id, author_id=owner)
    # 阅卷使用共享锁；编辑遇到正在提交的考生应立即提示，避免长时间等待。
    if edit:
        row = await db.scalar(stmt.with_for_update(skip_locked=True))
        if not row and await db.scalar(stmt.with_only_columns(Exam.id)):
            raise AppError(409, "EXAM_BUSY", "试卷正在阅卷或更新，请稍后重试")
    else:
        row = await db.scalar(stmt.with_for_update(read=True))
    if not row:
        raise AppError(404, "NOT_FOUND", "未找到试卷")
    return row


def _questions(exam_id: UUID):
    return select(Question).filter_by(exam_id=exam_id).order_by(Question.order_index)


async def get_paper(db: AsyncSession, owner: UUID, paper_id: UUID) -> PaperDetail:
    exam = await owned_paper(db, owner, paper_id)
    rows = (await db.scalars(_questions(exam.id))).all()
    return PaperDetail(
        id=exam.id,
        title=exam.title,
        subject=exam.subject,
        share_token=exam.share_token,
        total_score=exam.total_score,
        question_count=len(rows),
        created_at=exam.created_at,
        updated_at=exam.updated_at,
        config=exam.config,
        questions=[AuthorQuestion.model_validate(q, from_attributes=True) for q in rows],
    )


async def save_paper(
    db: AsyncSession,
    owner: UUID,
    data: PaperIn,
    *,
    key: UUID | None = None,
    paper_id: UUID | None = None,
) -> tuple[PaperDetail, bool]:
    creating = paper_id is None
    if paper_id is None:
        if key is None:
            raise AppError(422, "SAVE_KEY_REQUIRED", "创建试卷需要保存请求标识")
        paper_id, created = await _claim_key(db, owner, "exam", key)
        if not created:
            return await get_paper(db, owner, paper_id), False
    else:
        await owned_paper(db, owner, paper_id, edit=True)

    # 表单可能绕开生成接口直接提交，保存时也检查选材归属。只存文档标识，不复制正文。
    await exam_ai.material(db, owner, data.config.document_ids)
    fields = {
        "title": data.title,
        "subject": data.subject,
        "config": data.config.model_dump(mode="json"),
        "total_score": sum(Decimal(str(q.score)) for q in data.questions),
    }
    if creating:
        await db.execute(
            insert(Exam).values(
                id=paper_id, author_id=owner, share_token=token_urlsafe(32), **fields
            )
        )
    else:
        await db.execute(
            update(Exam)
            .where(Exam.id == paper_id, Exam.author_id == owner)
            .values(version=Exam.version + 1, **fields)
        )
        await db.execute(delete(Question).where(Question.exam_id == paper_id))
    # 卷头、题目及幂等键同一事务。任何写入失败均由请求作用域回滚。
    await db.execute(
        insert(Question),
        [
            {
                **q.model_dump(),
                "exam_id": paper_id,
                "order_index": i,
                "score": Decimal(str(q.score)),
            }
            for i, q in enumerate(data.questions, 1)
        ],
    )
    result = await get_paper(db, owner, paper_id)
    await db.commit()
    return result, creating


async def delete_paper(db: AsyncSession, owner: UUID, paper_id: UUID):
    row = await owned_paper(db, owner, paper_id, edit=True)
    await db.delete(row)
    await db.commit()


async def _shared(db: AsyncSession, token: str) -> Exam:
    exam = await db.scalar(
        select(Exam)
        .options(
            load_only(
                Exam.id,
                Exam.author_id,
                Exam.title,
                Exam.subject,
                Exam.duration_minutes,
                Exam.total_score,
                Exam.version,
            )
        )
        .filter_by(share_token=token)
        .with_for_update(read=True)
    )
    if not exam:
        raise AppError(404, "NOT_FOUND", "分享链接无效或试卷已删除")
    return exam


async def share(db: AsyncSession, token: str) -> SharedPaper:
    exam = await _shared(db, token)
    # 对外展示的查询本身就不取答案、解析和出题配置。
    rows = await db.execute(
        _questions(exam.id).with_only_columns(
            Question.id,
            Question.question_type,
            Question.question_text,
            Question.options,
            Question.score,
        )
    )
    return SharedPaper(
        exam=PublicHeader.model_validate(exam, from_attributes=True),
        questions=rows.mappings().all(),
    )


async def submit(db: AsyncSession, token: str, data: SubmitIn) -> Receipt:
    exam = await _shared(db, token)
    # 同一考生的重复请求在模型调用前拒绝，其他考生可并行。提交或回滚自动释放事务锁。
    identity = {
        "exam_id": exam.id,
        "student_name": data.student_name,
        "department": data.department,
    }
    digest = sha256(f"{exam.id}\0{data.student_name}\0{data.department}".encode()).digest()
    lock = int.from_bytes(digest[:8], "big", signed=True)
    claimed = await db.scalar(select(func.pg_try_advisory_xact_lock(lock)))
    if not claimed or await db.scalar(select(ExamResult.id).filter_by(**identity)):
        raise AppError(409, "EXAM_ALREADY_SUBMITTED", "该姓名和部门已交卷或正在交卷，请勿重复提交")

    rows = (await db.scalars(_questions(exam.id))).all()
    answers = {a.question_id: a.answer for a in data.answers}
    if answers.keys() - {q.id for q in rows}:
        raise AppError(422, "QUESTION_MISMATCH", "题目与当前试卷不一致，请刷新后重新作答")
    # 先检查整卷，再逐题调用阅卷。异常题库数据不能静默计零。
    try:
        questions = [QuestionIn.model_validate(q, from_attributes=True) for q in rows]
    except ValidationError:
        raise AppError(422, "INVALID_PAPER", "试题配置有误，请联系出题人") from None
    if not rows or sum(q.score for q in rows) != exam.total_score:
        raise AppError(422, "INVALID_PAPER", "试卷分值有误，请联系出题人")

    submitted = datetime.now(UTC)
    total = Decimal(0)
    details = []
    for row, q in zip(rows, questions, strict=True):
        answer = answers.get(row.id, "")
        score, method, reason = await exam_ai.grade(q, answer)
        total += Decimal(str(score))
        details.append(
            {
                **q.model_dump(mode="json"),
                "id": str(row.id),
                "student_answer": answer,
                "full_score": q.score,
                "score": score,
                "scoring_method": method,
                "zero_reason": reason,
            }
        )
    snapshot = {
        "exam": {
            "id": str(exam.id),
            "title": exam.title,
            "subject": exam.subject,
            "version": exam.version,
        },
        "duration_minutes": exam.duration_minutes,
        "submitted_at": submitted.isoformat(),
        "score": float(total),
        "full_score": float(exam.total_score),
        "questions": details,
    }
    result = ExamResult(
        **identity,
        author_id=exam.author_id,
        exam_name=exam.title,
        submit_time=submitted,
        score=total,
        full_score=exam.total_score,
        snapshot=snapshot,
    )
    db.add(result)
    await db.flush()
    receipt = Receipt(
        result_id=result.id,
        score=total,
        full_score=exam.total_score,
        questions=[ReceiptItem(id=d["id"], score=d["score"]) for d in details],
    )
    await db.commit()
    return receipt


def _results(owner: UUID, exam_id: UUID | None, department: str, search: str):
    stmt = select(
        ExamResult.id,
        ExamResult.exam_id,
        ExamResult.exam_name,
        ExamResult.student_name,
        ExamResult.department,
        ExamResult.submit_time,
        ExamResult.full_score,
        ExamResult.score,
    ).where(ExamResult.author_id == owner)
    if exam_id:
        stmt = stmt.where(ExamResult.exam_id == exam_id)
    if department:
        stmt = stmt.where(ExamResult.department == department)
    if search:
        stmt = stmt.where(
            or_(
                ExamResult.student_name.icontains(search, autoescape=True),
                ExamResult.exam_name.icontains(search, autoescape=True),
            )
        )
    return stmt.order_by(ExamResult.submit_time.desc(), ExamResult.id)


async def list_results(
    db: AsyncSession,
    owner: UUID,
    exam_id: UUID | None,
    department: str,
    search: str,
    page: int,
    size: int,
):
    stmt = _results(owner, exam_id, department, search)
    total = await db.scalar(stmt.order_by(None).with_only_columns(func.count(ExamResult.id)))
    rows = await db.execute(stmt.offset((page - 1) * size).limit(size))
    return Page[ResultSummary](items=rows.mappings().all(), total=total, page=page, size=size)


async def get_result(db: AsyncSession, owner: UUID, result_id: UUID) -> ResultDetail:
    stmt = (
        _results(owner, None, "", "")
        .where(ExamResult.id == result_id)
        .add_columns(ExamResult.snapshot)
    )
    row = (await db.execute(stmt)).mappings().one_or_none()
    if not row:
        raise AppError(404, "NOT_FOUND", "未找到成绩")
    return ResultDetail(**row, questions=row["snapshot"]["questions"])


async def delete_result(db: AsyncSession, owner: UUID, result_id: UUID):
    deleted = await db.scalar(
        delete(ExamResult).filter_by(id=result_id, author_id=owner).returning(ExamResult.id)
    )
    if not deleted:
        raise AppError(404, "NOT_FOUND", "未找到成绩")
    await db.commit()


def _cell(value: str) -> str:
    # 防止用户输入被表格软件当成公式，保留数据库中的原始值。
    if normalize("NFKC", value).lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


async def export_results(
    db: AsyncSession, owner: UUID, exam_id: UUID | None, department: str, search: str
) -> bytes:
    # PostgreSQL 只取逐题实得分，不把答案、原文及内部评分记录搬入导出内存。
    scores = func.jsonb_path_query_array(
        ExamResult.snapshot, literal_column("'$.questions[*].score'"), type_=JSONB
    )
    stmt = _results(owner, exam_id, department, search).add_columns(scores.label("scores"))
    rows = (await db.execute(stmt.limit(EXPORT_LIMIT + 1))).all()
    if len(rows) > EXPORT_LIMIT:
        raise AppError(
            429, "EXPORT_TOO_LARGE", f"成绩超过 {EXPORT_LIMIT} 条，请按考试或部门筛选后分批导出"
        )
    width = max((len(row.scores) for row in rows), default=0)
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "姓名",
            "部门",
            "考试",
            "提交时间",
            "满分",
            "总分",
            *[f"第{i}题得分" for i in range(1, width + 1)],
        ]
    )
    for row in rows:
        writer.writerow(
            [
                _cell(row.student_name),
                _cell(row.department),
                _cell(row.exam_name),
                row.submit_time.isoformat(),
                row.full_score,
                row.score,
                *row.scores,
                *([""] * (width - len(row.scores))),
            ]
        )
    return output.getvalue().encode("utf-8-sig")
