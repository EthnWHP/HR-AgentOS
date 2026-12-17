"""M12 只读汇总。业务事件按上海自然日分桶，所有者取自登录态。"""

import csv
import logging
from datetime import date, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

from sqlalchemy import Date, case, cast, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation, Message
from app.models.exam import ExamResult
from app.models.identity import User
from app.models.interview import Interview
from app.models.knowledge import Document
from app.models.mail import MailSubmission
from app.models.recruitment import JobDescription
from app.models.screening import ResumeEvaluation as Resume
from app.schemas.stats import Band, Dashboard, Day, Distribution, Metric, Ratio

logger = logging.getLogger(__name__)
ZONE = ZoneInfo("Asia/Shanghai")
HIGH, MIDDLE = 80, 60
METRICS = {
    "jobs": (JobDescription, "新增岗位", "按岗位创建时间计数，含草稿和已归档"),
    "resumes": (Resume, "简历评价", "按评价创建时间计数，同一人多次评价分别统计"),
    "interviews": (Interview, "安排面试", "按排期创建时间计场次，排除已取消，不代表出席"),
    "conversations": (Conversation, "新增会话", "按智能助手与制度问答的会话创建时间计数，含归档"),
}


def percent(value: int, base: int) -> float | None:
    return round(100 * value / base, 1) if base else None


def ratio(key, label, definition, counts):
    n, d = counts if counts is not None else (None, None)
    return Ratio(
        key=key,
        label=label,
        definition=definition,
        numerator=n,
        denominator=d,
        percent=percent(n, d) if d else None,
    )


def distribution(total: int, high: int, middle: int) -> Distribution:
    bands = (
        ("high", f"高分 · ≥ {HIGH}", high),
        ("middle", f"中分 · {MIDDLE} 至 < {HIGH}", middle),
        ("low", f"低分 · < {MIDDLE}", total - high - middle),
    )
    return Distribution(
        total=total,
        bands=[
            Band(key=key, label=label, count=n, percent=percent(n, total))
            for key, label, n in bands
        ],
    )


async def dashboard(db: AsyncSession, user: User, days: int) -> Dashboard:
    owner = user.id
    # 结束鉴权的读事务。所有指标共享同一个 PostgreSQL 快照，并发写入不会使分母漂移。
    await db.rollback()
    await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    now = (await db.scalar(select(func.statement_timestamp()))).astimezone(ZONE)
    today = now.date()
    first = today - timedelta(days=days - 1)
    start = datetime.combine(first, time.min, ZONE)
    prior = start - timedelta(days=days)
    unavailable = []

    async def rows(label, statement):
        # 查询级故障回滚到保存点。断连等不可恢复故障交给统一异常处理。
        try:
            async with db.begin_nested():
                return (await db.execute(statement)).all()
        except SQLAlchemyError as exc:
            if not db.is_active or getattr(exc, "connection_invalidated", False):
                raise
            logger.warning("stats source=%s error=%s", label, type(exc).__name__)
            unavailable.append(label)
            return None

    metrics = {}
    daily: dict[str, dict[date, int] | None] = {}
    for key, (model, label, definition) in METRICS.items():
        created = model.created_at
        # 更早的存量只占一个 NULL 桶，前一周期合并为一个桶，跨年也无需拉取历史明细。
        bucket = case(
            (created >= start, cast(func.timezone(ZONE.key, created), Date)),
            (created >= prior, prior.date()),
        ).label("bucket")
        stmt = select(bucket, func.count()).where(model.owner_id == owner, created <= now)
        if model is Interview:
            stmt = stmt.where(~Interview.cancelled)
        data = await rows(label, stmt.group_by(bucket))
        if data is None:
            metrics[key] = daily[key] = None
            continue
        counts = {day: n for day, n in data}
        total = sum(counts.values())
        previous = counts.pop(prior.date(), 0)
        counts.pop(None, None)
        current = sum(counts.values())
        daily[key] = counts
        metrics[key] = Metric(
            label=label,
            definition=definition,
            current=current,
            total=total,
            previous=previous,
            change_pct=percent(current - previous, previous),
        )

    def day_count(key, day):
        series = daily[key]
        return series.get(day, 0) if series is not None else None

    trend = [
        Day(date=d, **{key: day_count(key, d) for key in METRICS})
        for d in (first + timedelta(days=i) for i in range(days))
    ]

    cohort = (Resume.owner_id == owner, Resume.created_at.between(start, now))
    score = Resume.total_score
    grouped = await rows(
        "评分分布",
        select(
            func.count(),
            func.count().filter(score >= HIGH),
            func.count().filter(score >= MIDDLE, score < HIGH),
        ).where(*cohort),
    )
    scores = distribution(*grouped[0]) if grouped else None

    # 以评价为漏斗单位。EXISTS 保证同一份评价即使多轮面试也只计一次。
    scheduled = select(Interview.id).where(
        Interview.owner_id == Resume.owner_id,
        Interview.resume_evaluation_id == Resume.id,
        ~Interview.cancelled,
        Interview.created_at <= now,
    )
    stages = await rows(
        "招聘漏斗",
        select(
            func.count(),
            func.count().filter(or_(Resume.status == "interview", scheduled.exists())),
            func.count().filter(scheduled.exists()),
            func.count().filter(scheduled.where(Interview.analysis_status == "completed").exists()),
        ).where(*cohort),
    )
    funnel = None
    if stages:
        total, promoted, arranged, analyzed = stages[0]
        funnel = [
            ratio("resumes", "简历评价", "本期新增评价，按评价记录去重", (total, total)),
            ratio("promoted", "通过筛选", "标为面试或已有未取消排期", (promoted, total)),
            ratio("arranged", "已安排面试", "至少一场未取消的面试", (arranged, total)),
            ratio("analyzed", "已完成分析", "至少一场未取消面试的分析已完成", (analyzed, total)),
        ]

    def rate_query(model, success, *conditions):
        return (
            select(func.count().filter(success), func.count())
            .select_from(model)
            .where(model.owner_id == owner, model.created_at.between(start, now), *conditions)
        )

    ctx = Message.context
    answers = (
        select(func.count().filter(ctx["used_kb"].as_string() == "true"), func.count())
        .select_from(Message)
        .join(Conversation)
        .where(
            Conversation.owner_id == owner,
            Message.created_at.between(start, now),
            Message.role == "assistant",
            ctx["status"].as_string() == "complete",
            or_(Conversation.source == "knowledge", ctx["intent"].as_string() == "knowledge"),
        )
    )
    results = select(
        func.count().filter(ExamResult.score * 100 >= ExamResult.full_score * 60), func.count()
    ).where(
        ExamResult.author_id == owner,
        ExamResult.submit_time.between(start, now),
        ExamResult.full_score > 0,
    )
    specs = [
        (
            "interviews",
            "面试分析完成率",
            "已完成分析场次 / 本期创建且未取消的面试场次",
            rate_query(Interview, Interview.analysis_status == "completed", ~Interview.cancelled),
        ),
        (
            "documents",
            "文档入库率",
            "处理完成数 / 本期上传的文档数",
            rate_query(Document, Document.processing_status == "completed"),
        ),
        (
            "answers",
            "知识使用率",
            "使用知识片段的回复数 / 本期已完成的制度问答回复数（含智能助手）",
            answers,
        ),
        (
            "results",
            "考试及格率",
            "得分达到卷面 60% 的答卷数 / 本期提交且满分大于零的答卷数",
            results,
        ),
        (
            "mail",
            "邮件提交率",
            "SMTP 已接收数 / 本期发信记录数（含失败和未知，不代表送达）",
            rate_query(MailSubmission, MailSubmission.status == "submitted"),
        ),
    ]
    ratios = []
    for key, label, definition, query in specs:
        pair = await rows(label, query)
        ratios.append(ratio(key, label, definition, pair[0] if pair else None))

    return Dashboard(
        scope="personal",
        days=days,
        start_date=first,
        end_date=today,
        previous_start=prior.date(),
        previous_end=first - timedelta(days=1),
        as_of=now,
        metrics=metrics,
        trend=trend,
        distribution=scores,
        funnel=funnel,
        ratios=ratios,
        unavailable=unavailable,
    )


def export_csv(report: Dashboard) -> bytes:
    """只导出聚合值与服务端定义，不输出自由文本、标识符或模型生成内容。"""
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    row = writer.writerow
    row(
        [
            "范围",
            "个人",
            "上海时间",
            report.as_of.isoformat(),
        ]
    )
    row(
        [
            "本期",
            report.start_date,
            report.end_date,
            "上期",
            report.previous_start,
            report.previous_end,
        ]
    )
    row(["说明", "仅统计现存记录，变化率 = (本期 - 上期) / 上期。— 表示无基数"])
    row(["分类", "名称", "本期", "上期", "累计", "变化率(%)", "口径"])
    for key, metric in report.metrics.items():
        if metric is None:
            row(["指标", METRICS[key][1], "不可用"])
        else:
            row(
                [
                    "指标",
                    metric.label,
                    metric.current,
                    metric.previous,
                    metric.total,
                    metric.change_pct if metric.change_pct is not None else "—",
                    metric.definition,
                ]
            )
    row(["分类", "日期", "新增岗位", "简历评价"])
    for point in report.trend:
        row(
            [
                "趋势",
                point.date,
                *("不可用" if v is None else v for v in (point.jobs, point.resumes)),
            ]
        )
    row(["分类", "档位", "本期评价最终得分", "数量", "本期评价数", "占比(%)"])
    if report.distribution is None:
        row(["分档", "不可用"])
    else:
        for band in report.distribution.bands:
            row(
                [
                    "分档",
                    band.key,
                    band.label,
                    band.count,
                    report.distribution.total,
                    band.percent if band.percent is not None else "—",
                ]
            )
    row(["分类", "名称", "分子", "分母（漏斗以本期评价数为准）", "占比(%)", "口径"])
    for category, items in (("招聘漏斗", report.funnel), ("业务比率", report.ratios)):
        if items is None:
            row([category, "不可用"])
            continue
        for item in items:
            if item.denominator is None:
                row([category, item.label, "不可用"])
            else:
                row(
                    [
                        category,
                        item.label,
                        item.numerator,
                        item.denominator,
                        item.percent if item.percent is not None else "—",
                        item.definition,
                    ]
                )
    return stream.getvalue().encode("utf-8-sig")
