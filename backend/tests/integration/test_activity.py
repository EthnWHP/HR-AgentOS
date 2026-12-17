"""M12 活动和待办基于临时 PostgreSQL。复用业务入口，全程不调用外部模型和邮箱。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import test_exams as exams
import test_interviews as interviews
import test_knowledge as knowledge
import test_mailboxes as mail
import test_screening as screening
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation
from app.models.identity import Role, User
from app.models.interview import Interview
from app.models.knowledge import Document
from app.models.mail import MailAttachment, Mailbox, MailSubmission
from app.models.recruitment import JobDescription
from app.services import activity

candidate = interviews.candidate
path = interviews.path
job_id = screening.job_id
criteria = screening.criteria
pending = screening.pending
grade = exams.grade
visitor = exams.visitor
offline = knowledge.offline

FEED = "/api/v1/stats/recent-activities"
TASKS = "/api/v1/stats/notifications"


async def get(client, url=FEED, **params):
    response = await client.get(url, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def owner_id(client):
    return UUID((await get(client, "/api/v1/auth/me"))["id"])


async def test_login_required(anonymous):
    for url in (FEED, TASKS):
        assert (await anonymous.get(url)).status_code == 401


async def test_empty_and_invalid(client):
    assert await get(client) == {"items": [], "total": 0, "page": 1, "size": 4, "unavailable": []}
    assert await get(client, TASKS) == {"items": [], "total": 0, "unavailable": []}
    for params in ({"page": 0}, {"size": 0}, {"size": 101}, {"kind": "other"}):
        assert (await client.get(FEED, params=params)).status_code == 422


async def test_merge_nine_sources_with_owner_and_target_checks(
    client,
    other_client,
    candidate,
    path,
    visitor,
    db,
):
    plan = await client.post(
        interviews.PLANS,
        json={"resume_evaluation_id": candidate, "content": interviews.PLAN},
        headers=interviews.key(),
    )
    assert plan.status_code == 201
    kb = await knowledge.create(client, name="M12 活动流测试", is_public=True)
    await knowledge.index(client, kb["id"])
    paper = await exams.create(client)
    result = await exams.submit(visitor, paper)

    owner = await owner_id(client)
    conversation, foreign = uuid4(), uuid4()
    for key, who, source in (
        (conversation, owner, "workbench"),
        (uuid4(), owner, "knowledge"),
        (foreign, await owner_id(other_client), "workbench"),
    ):
        db.add(Conversation(id=key, owner_id=who, source=source, create_key=uuid4(), title="会话"))
    for key, status in (
        (conversation, "submitted"),
        (conversation, "unknown"),
        (conversation, "failed"),
        (foreign, "submitted"),
        (uuid4(), "submitted"),
    ):
        db.add(
            MailSubmission(
                owner_id=owner,
                conversation_id=key,
                digest=uuid4().hex,
                status=status,
                message="不应暴露的投递信息",
            )
        )
    await db.commit()

    pages = [await get(client, page=i) for i in range(1, 5)]
    assert all(p["total"] == 10 and not p["unavailable"] for p in pages)
    assert [len(p["items"]) for p in pages] == [4, 4, 2, 0]
    rows = [row for page in pages for row in page["items"]]
    assert rows == (await get(client, size=100))["items"]
    assert len({row["id"] for row in rows}) == 10
    assert rows == sorted(
        rows, key=lambda row: (-datetime.fromisoformat(row["created_at"]).timestamp(), row["id"])
    )
    events = {row["kind"]: row for row in rows}
    assert set(events) == {
        "jd",
        "resume",
        "plan",
        "interview",
        "document",
        "exam",
        "result",
        "conversation",
        "email",
    }
    assert {row["route"] for row in rows if row["kind"] == "conversation"} == {
        "/agent",
        "/knowledge/ask",
    }
    assert events["jd"]["route"] == "/recruitment/jd/" + events["resume"]["params"]["job"]
    assert events["resume"]["params"]["evaluation"] == candidate
    assert events["plan"]["params"] == {"evaluation": candidate}
    assert events["interview"]["params"] == {"id": path.rsplit("/", 1)[1]}
    assert events["document"]["params"] == {"kb_id": kb["id"]}
    assert events["exam"]["route"] == f"/exams/{paper['id']}/edit"
    assert events["result"]["id"] == "result:" + result["result_id"]
    assert events["result"]["params"] == {"exam_id": paper["id"], "result_id": result["result_id"]}
    assert events["email"]["params"] == {"conversation_id": str(conversation)}
    assert paper["share_token"] not in str(rows) and "不应暴露" not in str(rows)
    assert (await get(other_client))["total"] == 1
    assert (await get(other_client, kind="document"))["items"] == []
    assert (await get(client, kind="email"))["items"] == [events["email"]]
    # 整套集成测试共享同一临时库，移除对其他用例也可见的目录和文档。
    assert (await client.delete(f"{knowledge.BASES}/{kb['id']}")).status_code == 204
    # 拒绝后保留方案正文，但面试方案页不再允许打开它。
    status_url = f"{interviews.RESUMES}/{candidate}/status"
    assert (await client.patch(status_url, json={"status": "rejected"})).status_code == 200
    assert (await get(client, kind="plan"))["items"] == []
    assert (await client.patch(status_url, json={"status": "interview"})).status_code == 200
    assert (await get(client, kind="plan"))["total"] == 1


async def test_identical_timestamps_and_cross_table_ids(client, db):
    owner = await owner_id(client)
    when = datetime.now(UTC)
    keys = [uuid4() for _ in range(6)]
    db.add_all(
        JobDescription(id=key, owner_id=owner, title="岗位", content="正文", created_at=when)
        for key in keys
    )
    db.add(
        Conversation(
            id=keys[0],
            owner_id=owner,
            title="会话",
            source="workbench",
            create_key=uuid4(),
            created_at=when,
        )
    )
    await db.commit()
    pages = [await get(client, size=2, page=n) for n in range(1, 5)]
    assert [r["id"] for page in pages for r in page["items"]] == [
        f"conversation:{keys[0]}",
        *(f"jd:{key}" for key in sorted(keys)),
    ]
    assert (await get(client, kind="jd", size=2, page=4))["total"] == len(keys)


async def test_notifications_follow_material_and_decision_changes(
    client,
    other_client,
    db,
    pending,
    path,
    candidate,
):
    row = await db.get(Interview, UUID(path.rsplit("/", 1)[1]))
    row.draft = {"id": str(uuid4()), "text": "不能向待办暴露"}
    row.analysis_status, row.transcript = "failed", "此前的逐字稿"
    retry = Interview(
        owner_id=row.owner_id,
        resume_evaluation_id=UUID(candidate),
        candidate_name=row.candidate_name,
        job_title=row.job_title,
        job_source=row.job_source,
        start_at=row.start_at + timedelta(days=1),
        end_at=row.end_at + timedelta(days=1),
        transcript="另一次逐字稿",
        analysis_status="failed",
    )
    db.add(retry)
    kb = await knowledge.create(client)
    doc = await knowledge.index(client, kb["id"])
    failure = await db.get(Document, UUID(doc["id"]))
    failure.processing_status = "failed"
    await db.commit()

    data = await get(client, TASKS)
    assert data["total"] == 4 and not data["unavailable"]
    assert "不能向待办暴露" not in str(data) and "此前的逐字稿" not in str(data)
    params = {item["kind"]: item["params"] for item in data["items"]}
    assert params == {
        "pending_resume": {"status": "pending"},
        "review_interview": {"id": str(row.id)},
        "analyze_interview": {"id": str(retry.id)},
        "failed_document": {"kb_id": kb["id"]},
    }
    assert (await get(other_client, TASKS))["total"] == 0
    row.draft = None
    await db.commit()
    tasks = await get(client, TASKS)
    assert (
        next(item for item in tasks["items"] if item["kind"] == "analyze_interview")["count"] == 2
    )
    row.cancelled = True
    retry.analysis_status = "completed"
    failure.processing_status = "completed"
    await db.commit()
    assert (
        await client.patch(f"{screening.REVIEWS}/{pending}/status", json={"status": "rejected"})
    ).status_code == 200
    assert (await get(client, TASKS))["total"] == 0
    assert (await get(client, kind="interview"))["total"] == 1


async def test_recruitment_and_mail_tasks_share_owner_scope(client, other_client, db, pending):
    owner = await owner_id(client)
    # 即使另一账户带有历史管理员标记，也无法读取这里的私人待办。
    other = await db.get(User, await owner_id(other_client))
    other.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
    await db.commit()
    assert (await get(client))["total"] == 2
    assert (await get(client, TASKS))["total"] == 1
    live = UUID((await mail.create(client)).rsplit("/", 1)[1])
    disabled = UUID(
        (await mail.create(client, email="disabled@example.com", enabled=False)).rsplit("/", 1)[1]
    )
    for key in (live, disabled):
        (await db.get(Mailbox, key)).connection_status = "error"
        for status in ("pending", "failed"):
            db.add(
                MailAttachment(
                    owner_id=owner,
                    config_id=key,
                    message_key=uuid4().hex,
                    attachment_set="x",
                    part=1,
                    filename="合成简历",
                    subject="测试",
                    status=status,
                )
            )
    await db.commit()
    tasks = await get(client, TASKS)
    assert tasks["total"] == 4 and not tasks["unavailable"]
    assert {item["kind"] for item in tasks["items"]} == {
        "pending_resume",
        "pending_attachment",
        "failed_attachment",
        "failed_mailbox",
    }
    assert all(
        item["route"] == "/mailboxes" and item["params"] == {"config_id": str(live)}
        for item in tasks["items"]
        if item["kind"] != "pending_resume"
    )
    assert (await get(other_client, TASKS))["total"] == 0
    assert (await client.delete(f"{mail.BASE}/{live}")).status_code == 204
    assert [item["kind"] for item in (await get(client, TASKS))["items"]] == ["pending_resume"]
    user = await db.get(User, owner)
    user.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
    await db.commit()
    assert (await get(client, TASKS))["total"] == 1
    assert (await get(client))["total"] == 2


async def test_failed_sql_source_is_excluded_without_fabricating_data(client, pending, monkeypatch):
    # 使用临时库的真实 SQL 错误，验证 PostgreSQL 事务在异常后可以继续读其他来源。
    for name, broken in (("_activities", "jd"), ("_tasks", "failed_document")):
        original = getattr(activity, name)

        def inject(*args, base=original, key=broken):
            sources = base(*args)
            sources[key] = sources[key].where(text("missing_synthetic_column = 1"))
            return sources

        monkeypatch.setattr(activity, name, inject)
    data = await get(client)
    assert data["unavailable"] == ["岗位"] and data["total"] == 1
    assert data["items"][0]["id"] == "resume:" + pending
    failed = await get(client, kind="jd")
    assert failed["unavailable"] == ["岗位"] and failed["total"] == 0 and not failed["items"]
    assert not (await get(client, kind="resume"))["unavailable"]
    tasks = await get(client, TASKS)
    assert tasks["unavailable"] == ["知识库文档处理失败"]
    assert tasks["total"] == 1 and tasks["items"][0]["kind"] == "pending_resume"


async def test_lost_connection_returns_service_error(client, monkeypatch):
    original = AsyncSession.execute

    async def disconnect(session, statement, *args, **kwargs):
        if session.in_nested_transaction():
            raise DBAPIError(
                None, None, OSError("synthetic-disconnect"), connection_invalidated=True
            )
        return await original(session, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", disconnect)
    for url in (FEED, TASKS):
        response = await client.get(url)
        assert response.status_code == 503
        assert response.json()["code"] == "DATABASE_ERROR"
        assert "synthetic-disconnect" not in response.text
