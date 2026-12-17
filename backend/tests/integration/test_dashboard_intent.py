"""M12 只导航，不生成、写入业务记录或发送邮件。模型使用离线替身。"""

from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.identity import Role, User
from app.models.knowledge import KnowledgeBase
from app.services import intent

URL = "/api/v1/intent/route"
UNKNOWN = {"intent": "unknown", "route": "", "params": {}, "method": "fallback"}
QUESTION = "出差途中垫付的交通费该找谁核销，需要哪些票据？"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "live")
    monkeypatch.setattr(settings, "llm_api_key", "synthetic")

    async def forbidden(*args):
        pytest.fail("不应访问外部模型")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


async def query(client, text):
    response = await client.post(URL, json={"text": text})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()


async def owner(client):
    return UUID((await client.get("/api/v1/auth/me")).json()["id"])


async def test_signin_required_and_input_limits(anonymous, other_client, db):
    assert (await anonymous.post(URL, json={"text": "写JD"})).status_code == 401
    for body in (
        {},
        {"text": " "},
        {"text": "JD\x00"},
        {"text": 5},
        {"text": "JD", "route": "/admin"},
        {"text": "JD" + "工" * 1999},
    ):
        assert (await other_client.post(URL, json=body)).status_code == 422
    assert (await query(other_client, "JD" + "工" * 1998))["intent"] == "jd"
    user = await db.get(User, await owner(other_client))
    user.roles = [await db.scalar(select(Role).filter_by(name="admin"))]
    await db.commit()
    assert (await query(other_client, "写JD"))["intent"] == "jd"


async def test_navigation_contract(client, monkeypatch):
    for text, label, path, prefill in [
        ("生成前端工程师 JD，\n要求三年经验", "jd", "/recruitment/new", True),
        ("查看岗位列表", "jobs", "/recruitment", False),
        ("筛选简历", "resume_screening", "/recruitment/resumes", False),
        ("制定面试方案", "interview_plan", "/recruitment/interview-plans", False),
        ("安排面试", "interview", "/recruitment/interviews", False),
        ("创建Java基础试卷", "exam_generate", "/exams/new", True),
        ("打开试卷管理", "exams", "/exams", False),
        ("查看成绩管理", "results", "/exams/results", False),
        ("查询薪酬制度", "kb_qa", "/knowledge/ask", True),
        ("打开邮箱管理", "mailbox", "/mailboxes", False),
        ("打开知识库", "knowledge", "/knowledge", False),
        ("起草面试邀请邮件给 example@example.com", "email_notification", "/agent", True),
        ("使用智能助手", "agent", "/agent", True),
    ]:
        assert await query(client, f"  {text}\n") == {
            "intent": label,
            "route": path,
            "params": {"q": text} if prefill else {},
            "method": "rule",
        }
    assert await query(client, "打开系统设置，管理用户权限") == UNKNOWN
    monkeypatch.setattr(settings, "knowledge_mode", "demo")
    assert await query(client, QUESTION) == UNKNOWN


async def test_select_only_own_searchable_unambiguous_library(client, other_client, db):
    mine = await owner(client)
    foreign = await owner(other_client)
    eligible = KnowledgeBase(owner_id=mine, name="行政手册")
    public = KnowledgeBase(owner_id=foreign, name="行政手册", is_public=True)
    db.add_all(
        [
            eligible,
            public,
            KnowledgeBase(owner_id=foreign, name="研发手册"),
            KnowledgeBase(owner_id=mine, name="考勤手册", is_searchable=False),
            KnowledgeBase(owner_id=mine, name="培训手册"),
        ]
    )
    await db.commit()

    direct = "按行政手册，调休能跨月吗？"
    assert (await query(client, direct))["params"] == {"q": direct, "kb_id": str(eligible.id)}
    for text in ("按研发手册，如何请假？", "考勤手册的请假规定", "查行政手册和培训手册的请假规定"):
        assert (await query(client, text))["params"] == {"q": text}
    await db.delete(public)
    await db.commit()


async def test_model_only_selects_allowed_labels(client, monkeypatch, caplog):
    async def reply(text):
        assert text == QUESTION
        return decision

    monkeypatch.setattr(intent, "_classify", reply)
    decision = "kb_qa"
    assert await query(client, QUESTION) == {
        "intent": "kb_qa",
        "route": "/knowledge/ask",
        "params": {"q": QUESTION},
        "method": "model",
    }
    for decision in ("unknown", "mailboxes", "https://example.com", "/admin"):
        assert await query(client, QUESTION) == UNKNOWN

    async def failure(text):
        raise httpx.TimeoutException("synthetic-sensitive-data " + text)

    monkeypatch.setattr(intent, "_classify", failure)
    assert await query(client, QUESTION) == UNKNOWN
    assert "synthetic-sensitive-data" not in caplog.text and QUESTION not in caplog.text


async def test_check_user_again_after_model(client, db, monkeypatch):
    user = await db.get(User, await owner(client))

    async def disable_while_waiting(text):
        user.is_active = False
        await db.commit()
        return "kb_qa"

    monkeypatch.setattr(intent, "_classify", disable_while_waiting)
    response = await client.post(URL, json={"text": QUESTION})
    assert response.status_code == 401
