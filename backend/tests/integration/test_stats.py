"""M12 聚合与导出。所有数据均写入临时 PostgreSQL，无外部模型或发信请求。"""

import csv
from datetime import datetime, timedelta
from io import StringIO
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
import test_screening as screening
from conftest import sign_up
from sqlalchemy import event, select

from app.models.conversation import Conversation, Message
from app.models.exam import ExamResult
from app.models.identity import Role, User
from app.models.interview import Interview
from app.models.knowledge import Document, KnowledgeBase
from app.models.mail import MailSubmission
from app.models.recruitment import JobDescription
from app.models.screening import ResumeEvaluation

DASHBOARD = "/api/v1/stats/dashboard"
EXPORT = "/api/v1/stats/export"
SHANGHAI = ZoneInfo("Asia/Shanghai")
job_id = screening.job_id


async def owner(client):
    return UUID((await client.get("/api/v1/auth/me")).json()["id"])


async def dashboard(client, **params):
    response = await client.get(DASHBOARD, params=params)
    assert response.status_code == 200
    return response.json()


async def exported(client, days=7):
    response = await client.get(EXPORT, params={"days": days})
    assert response.status_code == 200 and response.content.startswith(b"\xef\xbb\xbf")
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    return list(csv.reader(StringIO(response.content.decode("utf-8-sig"))))


@pytest.mark.parametrize("path", [DASHBOARD, EXPORT])
async def test_stats_auth_and_days(path, anonymous, db):
    assert (await anonymous.get(path)).status_code == 401
    await sign_up(anonymous)
    for days in ("", "0", "1", "8", "-30", "91", "week"):
        assert (await anonymous.get(path, params={"days": days})).status_code == 422
    user = await db.get(User, await owner(anonymous))
    user.roles.append(await db.scalar(select(Role).filter_by(name="admin")))
    await db.commit()
    assert (await anonymous.get(path)).status_code == 200
    user.roles = []
    await db.commit()
    assert (await anonymous.get(path)).status_code == 200


async def test_empty_is_not_an_outage_or_a_low_score(client):
    report = await dashboard(client)
    assert report["scope"] == "personal" and report["unavailable"] == []
    assert report["days"] == len(report["trend"]) == 7
    assert all(
        row["jobs"] == row["resumes"] == row["interviews"] == row["conversations"] == 0
        for row in report["trend"]
    )
    for metric in report["metrics"].values():
        assert metric["current"] == metric["previous"] == metric["total"] == 0
        assert metric["change_pct"] is None
    assert report["distribution"]["total"] == 0
    for band in report["distribution"]["bands"]:
        assert band["count"] == 0 and band["percent"] is None
    for item in report["funnel"] + report["ratios"]:
        assert item["numerator"] == item["denominator"] == 0 and item["percent"] is None


@pytest.mark.parametrize("days", [7, 30, 90])
async def test_shanghai_day_boundaries_and_comparison(client, db, days):
    user_id = await owner(client)
    today = datetime.now(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=days - 1)
    previous = start - timedelta(days=days)
    tick = timedelta(microseconds=1)
    future = today + timedelta(days=1)
    for created in (previous - tick, previous, start - tick, start, today - tick, today, future):
        db.add(JobDescription(owner_id=user_id, title="岗位", content="内容", created_at=created))
    await db.commit()

    report = await dashboard(client, days=days)
    assert report["start_date"] == start.date().isoformat()
    assert report["end_date"] == today.date().isoformat()
    assert report["previous_start"] == previous.date().isoformat()
    assert report["previous_end"] == (start - tick).date().isoformat()
    jobs = report["metrics"]["jobs"]
    assert (jobs["current"], jobs["previous"], jobs["total"], jobs["change_pct"]) == (3, 2, 6, 50)
    trend = report["trend"]
    assert [p["date"] for p in trend] == [
        (start + timedelta(days=i)).date().isoformat() for i in range(days)
    ]
    assert [p["jobs"] for p in trend] == [1] + [0] * (days - 3) + [1, 1]
    assert all(p["resumes"] == 0 for p in trend)
    rows = await exported(client, days)
    assert [r for r in rows if r and r[0] == "趋势"] == [
        ["趋势", p["date"], str(p["jobs"]), "0"] for p in trend
    ]
    assert ["指标", jobs["label"], "3", "2", "6", "50.0", jobs["definition"]] in rows


async def test_bands_csv_and_distinct_interview_funnel(client, other_client, db, job_id):
    resumes = []
    for score in (59, 60, 80):
        uploaded = await screening.upload(client, job_id, use_default="true")
        assert uploaded.status_code == 201
        row = await db.get(ResumeEvaluation, UUID(uploaded.json()["id"]))
        row.model_score = 99  # 统一按归一化后的 total_score 分档。
        row.total_score = score
        resumes.append(row)
    resumes[1].status = "interview"
    # 一份简历仅取消过面试，一份仅通过筛选，一份安排两轮、完成一轮。
    for i, (resume, cancelled, status) in enumerate(
        [
            (resumes[0], True, "not_started"),
            (resumes[2], False, "completed"),
            (resumes[2], False, "not_started"),
        ]
    ):
        start = datetime.now(SHANGHAI) - timedelta(hours=5 - i)
        db.add(
            Interview(
                owner_id=resume.owner_id,
                resume_evaluation_id=resume.id,
                job_title=resume.job_title,
                job_source="jd",
                candidate_name=resume.candidate_name,
                start_at=start,
                end_at=start + timedelta(minutes=30),
                cancelled=cancelled,
                analysis_status=status,
            )
        )
    await db.commit()

    report = await dashboard(client)
    assert report["metrics"]["interviews"]["current"] == 2
    assert sum(d["interviews"] for d in report["trend"]) == 2
    assert (
        report["metrics"]["resumes"]["current"] == sum(p["resumes"] for p in report["trend"]) == 3
    )
    assert [s["numerator"] for s in report["funnel"]] == [3, 2, 1, 1]
    assert [s["percent"] for s in report["funnel"]] == [100, 66.7, 33.3, 33.3]
    assert all(s["denominator"] == 3 for s in report["funnel"])
    ratio = next(x for x in report["ratios"] if x["key"] == "interviews")
    assert (ratio["numerator"], ratio["denominator"], ratio["percent"]) == (1, 2, 50)
    assert report["distribution"]["total"] == 3
    bands = report["distribution"]["bands"]
    assert {b["key"]: (b["count"], b["percent"]) for b in bands} == {
        "high": (1, 33.3),
        "middle": (1, 33.3),
        "low": (1, 33.3),
    }
    rows = await exported(client)
    for b in bands:
        assert ["分档", b["key"], b["label"], "1", "3", "33.3"] in rows
    for metric in report["metrics"].values():
        assert [
            "指标",
            metric["label"],
            str(metric["current"]),
            "0",
            str(metric["total"]),
            "—",
            metric["definition"],
        ] in rows
    other = await dashboard(other_client)
    assert other["distribution"]["total"] == 0
    assert all(s["numerator"] == 0 for s in other["funnel"])
    assert all(m["total"] == 0 for m in other["metrics"].values())


async def test_legacy_admin_only_sees_personal_totals(client, other_client, db):
    admin = await db.get(User, await owner(other_client))
    admin.roles = [await db.scalar(select(Role).filter_by(name="admin"))]
    await db.commit()
    before = (await dashboard(other_client))["metrics"]["jobs"]["total"]
    uid = await owner(client)
    db.add(JobDescription(owner_id=uid, title="禁止导出岗位明细", content="仅归属人可见"))
    await db.commit()
    report = await dashboard(other_client)
    assert report["scope"] == "personal"
    assert report["metrics"]["jobs"]["total"] == before == 0
    assert (await dashboard(client))["metrics"]["jobs"]["total"] == 1
    rows = await exported(other_client)
    assert any(r[:2] == ["指标", "新增岗位"] and int(r[4]) == before for r in rows)
    for detail in (str(uid), "禁止导出岗位明细", "仅归属人可见"):
        assert detail not in str(report) and detail not in str(rows)


async def test_domain_rates_use_distinct_denominators(client, other_client, db):
    uid = await owner(client)
    now = datetime.now(SHANGHAI)
    old = now - timedelta(days=8)
    kb = KnowledgeBase(owner_id=uid, name="知识库")
    chat = Conversation(owner_id=uid, title="会话", source="workbench", create_key=uuid4())
    qa = Conversation(
        owner_id=uid, title="问答", source="knowledge", create_key=uuid4(), created_at=old
    )
    db.add_all([kb, chat, qa])
    await db.flush()
    for status in ("completed", "failed", "processing"):
        db.add(
            Document(
                owner_id=uid,
                knowledge_base_id=kb.id,
                file_name="文档.txt",
                file_size=1,
                content_hash=uuid4().hex,
                processing_status=status,
                embedding_model="demo",
            )
        )
    for status in ("submitted", "submitted", "unknown", "failed"):
        db.add(
            MailSubmission(
                owner_id=uid,
                conversation_id=chat.id,
                digest=uuid4().hex,
                status=status,
                message="合成凭据",
            )
        )
    for seq, (thread, status, intent, used) in enumerate(
        [
            (qa, "complete", None, True),
            (chat, "complete", "knowledge", False),
            (chat, "complete", "job", False),
            (qa, "failed", None, False),
        ],
        start=1,
    ):
        db.add(
            Message(
                conversation_id=thread.id,
                role="assistant",
                seq=seq,
                content="内容",
                context={"status": status, "intent": intent, "used_kb": used},
            )
        )
    for score, full, when in ((6, 10, now), (119, 200, now), (0, 0, now), (10, 10, old)):
        db.add(
            ExamResult(
                author_id=uid,
                exam_id=uuid4(),
                exam_name="试卷",
                student_name="测试",
                department="部门",
                submit_time=when,
                full_score=full,
                score=score,
                snapshot={},
            )
        )
    await db.commit()

    report = await dashboard(client)
    metric = report["metrics"]["conversations"]
    assert (metric["current"], metric["previous"], metric["change_pct"]) == (1, 1, 0)
    ratios = {r["key"]: (r["numerator"], r["denominator"], r["percent"]) for r in report["ratios"]}
    assert ratios["documents"] == (1, 3, 33.3)
    assert ratios["mail"] == (2, 4, 50)
    assert ratios["answers"] == (1, 2, 50)
    assert ratios["results"] == (1, 2, 50)
    assert all(r["denominator"] == 0 for r in (await dashboard(other_client))["ratios"])


@pytest.mark.parametrize("source", ["jobs", "resumes"])
async def test_failed_sources_are_unavailable_without_poisoning_other_queries(
    client, db, job_id, source
):
    # 在真实 SQL 中制造缺表错误，验证回滚后其他来源仍可查询。
    table = "job_descriptions" if source == "jobs" else "resume_evaluations"

    def break_sources(conn, cursor, statement, parameters, context, executemany):
        sql = statement.replace(table, "private_missing_source")
        return sql.replace("documents", "private_missing_documents"), parameters

    engine = db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", break_sources, retval=True)
    try:
        report = await dashboard(client)
        rows = await exported(client)
    finally:
        event.remove(engine, "before_cursor_execute", break_sources)
    assert report["unavailable"] and "private_missing" not in str(report) + str(rows)
    assert report["metrics"][source] is None
    assert all(p[source] is None for p in report["trend"])
    if source == "jobs":
        assert report["metrics"]["resumes"]["current"] == 0
        assert all(p["resumes"] == 0 for p in report["trend"])
    else:
        assert report["metrics"]["jobs"]["current"] == 1
        assert report["distribution"] is report["funnel"] is None
        assert ["分档", "不可用"] in rows and ["招聘漏斗", "不可用"] in rows
    docs = next(r for r in report["ratios"] if r["key"] == "documents")
    assert docs["numerator"] is docs["denominator"] is docs["percent"] is None
    assert "不可用" in str(rows)
    assert (await dashboard(client))["metrics"]["jobs"]["current"] == 1
