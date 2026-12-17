"""M05 的三个写入边界。真实 ASGI、业务库和图检查点，模型固定离线。"""

import asyncio
import json
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.adapters import dify_demo
from app.agent import routing
from app.core.config import settings
from app.core.errors import AppError
from app.main import app
from app.models.conversation import Message
from app.models.identity import Role, User
from app.models.recruitment import JobDescription, ScoringCriteria
from app.services import conversations, generation, recruitment

CHAT = "/api/v1/agent/chat"
RESUME = "/api/v1/agent/resume"
CONVS = "/api/v1/conversations"
JOBS = "/api/v1/job-descriptions"
PAPERS = "/api/v1/exam-management/papers"
PROMPT = "上海招聘数据分析师，3年经验，本科，熟悉 SQL"


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    async def forbid_http(*args, **kwargs):
        pytest.fail("M05 离线测试不应调用外部模型")

    async def fast_demo(content):
        for offset in range(0, len(content), 90):
            yield content[offset : offset + 90]

    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "knowledge_mode", "demo")
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    monkeypatch.setattr(settings, "rerank_enabled", False)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "dify_api_key", "")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_http)
    monkeypatch.setattr(dify_demo, "stream", fast_demo)


def frames(response, thread=None):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    result = []
    for chunk in response.text.strip().split("\n\n"):
        if chunk.startswith(":"):
            continue
        event, body = chunk.splitlines()
        item = json.loads(body.removeprefix("data: "))
        assert item["seq"] == len(result) + 1
        if thread is None:
            thread = item["conversation_id"]
        assert item["thread_id"] == thread
        result.append((event.removeprefix("event: "), item))
    assert result[0][0] == "meta" and result[-1][0] == "done"
    meta = result[0][1]
    assert meta["stream"] == "agent" and meta["conversation_id"] == thread
    assert meta["request_id"] == response.headers["x-request-id"]
    assert [k for k, _ in result if k in {"final", "error", "done"}] in (
        ["final", "done"],
        ["error", "done"],
    )
    return result


def card_from(stream, kind="jd"):
    events = dict(stream)
    assert "progress" in events and "artifact" not in events
    assert events["final"]["requires_confirmation"] and not events["final"]["saved"]
    assert not events["final"]["artifacts"]
    card = events["interrupt"]["payload"]["card"]
    assert card["type"] == kind and card["digest"] and "_private" not in card
    return card


async def ask(client, message=PROMPT, thread=None):
    data = {"message": message}
    if thread:
        data["conversation_id"] = thread
    return frames(await client.post(CHAT, json=data), thread)


async def new_job(client, prompt=PROMPT):
    stream = await ask(client, prompt)
    return stream[0][1]["thread_id"], card_from(stream)


def pending(thread):
    return f"{CONVS}/{thread}/pending-confirmation"


def confirm(thread, card, **updates):
    return {"thread_id": thread, "value": {"digest": card["digest"], **updates}}


async def read(client, path):
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return response.json()


async def history(client, thread):
    return (await read(client, f"{CONVS}/{thread}/messages"))["items"]


async def count_jobs(client, db):
    owner = UUID((await read(client, "/api/v1/auth/me"))["id"])
    counts = [
        select(func.count()).select_from(model).filter_by(owner_id=owner).scalar_subquery()
        for model in (JobDescription, ScoringCriteria)
    ]
    return tuple((await db.execute(select(*counts))).one())


def conflict(response, code):
    assert response.status_code == 409 and response.json()["code"] == "CONFIRMATION_" + code
    assert not response.headers["content-type"].startswith("text/event-stream")


async def saved_pair(client, response, thread):
    stream = frames(response, thread)
    events = dict(stream)
    assert "delta" in events and "interrupt" not in events
    final = events["final"]
    assert final["saved"] and not final["requires_confirmation"]
    emitted = [(d["kind"], d["id"]) for name, d in stream if name == "artifact"]
    assert [kind for kind, _ in emitted] == ["jd", "scoring_criteria"]
    assert [(a["kind"], a["id"]) for a in final["artifacts"]] == emitted
    job = await read(client, f"{JOBS}/{emitted[0][1]}")
    standard = await read(client, f"{JOBS}/{job['id']}/scoring-criteria")
    assert standard["job_description_id"] == job["id"] and standard["id"] == emitted[1][1]
    assert standard["version"] == 1 and job["has_criteria"]
    row = (await history(client, thread))[-1]
    assert row["id"] == final["message_id"] and row["content"] == final["response"]
    assert row["context"]["saved"] and row["context"]["artifacts"] == final["artifacts"]
    assert (await read(client, pending(thread)))["card"] is None
    return job


async def test_missing_salary_is_resumable_without_parsing_again(client, db, monkeypatch):
    """AC01、02、07、09。校验失败不能污染检查点或调用生成。"""
    parse = AsyncMock(wraps=generation.parse_requirements)
    generate = Mock(wraps=generation.generate_jd)
    monkeypatch.setattr(generation, "parse_requirements", parse)
    monkeypatch.setattr(generation, "generate_jd", generate)
    thread, card = await new_job(client)
    assert (await read(client, f"{CONVS}/{thread}"))["source"] == "workbench"
    assert card["missing_fields"] == ["salary"]
    assert card["values"]["job_title"] == "数据分析师"
    for value in ({}, {"salary": " "}, {"salary": 42}, {"salary": "X" * 201}, {"_private": {}}):
        response = await client.post(RESUME, json=confirm(thread, card, **value))
        assert response.status_code == 422
    generate.assert_not_called()
    assert await count_jobs(client, db) == (0, 0)
    assert (await read(client, pending(thread)))["card"] == card
    changes = {"digest": card["digest"], "values": {"salary": "25-35K"}}
    assert (await client.patch(pending(thread), json=changes)).status_code == 200
    restored = await read(client, pending(thread))
    assert restored["thread_id"] == thread and restored["missing_fields"] == []
    assert restored["values"]["salary"] == "25-35K"
    assert restored["card"]["values"] == restored["values"]
    # 待确认只能存检查点。直接读取原始消息 JSONB，排除 API 仅在返回时投影隐藏的情况。
    contexts = await db.scalars(select(Message.context).filter_by(conversation_id=UUID(thread)))
    persisted = str(contexts.all())
    assert "25-35K" not in persisted and card["digest"] not in persisted
    assert (await read(client, JOBS))["total"] == 0
    result = await client.post(RESUME, json=confirm(thread, restored["card"]))
    job = await saved_pair(client, result, thread)
    assert job["salary"] == "25-35K" and job["location"] == "上海"
    parse.assert_awaited_once()
    generate.assert_called_once()
    assert await count_jobs(client, db) == (1, 1)


async def test_chat_can_fill_missing_fields_but_never_submits_or_overwrites(
    client, db, monkeypatch
):
    parse = AsyncMock(wraps=generation.parse_requirements)
    monkeypatch.setattr(generation, "parse_requirements", parse)
    thread, card = await new_job(client, "招聘数据分析师，要求本科，3年经验")
    assert set(card["missing_fields"]) == {"salary", "location"}
    await ask(client, "薪资多少合适？", thread)
    assert (await read(client, pending(thread)))["card"] == card
    reply = dict(await ask(client, "补充说明，地点上海，薪资为20K-30K，学历硕士", thread))
    assert "interrupt" not in reply and not reply["final"]["saved"]
    refreshed = (await read(client, pending(thread)))["card"]
    assert refreshed["digest"] == card["digest"] and not refreshed["missing_fields"]
    assert refreshed["values"]["location"] == "上海"
    assert refreshed["values"]["salary"] == "20K-30K"
    assert refreshed["values"]["education"] == "本科"
    assert await count_jobs(client, db) == (0, 0)
    result = await client.post(RESUME, json=confirm(thread, refreshed))
    assert (await saved_pair(client, result, thread))["salary"] == "20K-30K"
    parse.assert_awaited_once()


async def test_two_threads_and_two_accounts_do_not_share_cards(client, other_client, db):
    """AC03、09、10。错误线程中即使摘要有效，也不能确认。"""
    first, a = await new_job(client)
    second, b = await new_job(client, "北京招聘产品经理，5年经验，硕士，薪资30-40K")
    assert first != second and a["digest"] != b["digest"]
    assert not b["missing_fields"]
    assert (await read(client, pending(first)))["missing_fields"] == ["salary"]
    assert (await read(client, pending(second)))["card"] == b
    first_body = confirm(first, a, salary="22-30K")
    forged = confirm(second, a, salary="55-60K")
    conflict(await client.post(RESUME, json=forged), "MISSING")
    bad_patch = {"digest": b["digest"], "values": {"salary": "不可访问"}}
    for result in (
        await other_client.get(pending(first)),
        await other_client.patch(pending(second), json=bad_patch),
        await other_client.post(CHAT, json={"conversation_id": second, "message": "你好"}),
        await other_client.post(RESUME, json=first_body),
        await other_client.delete(f"{CONVS}/{first}"),
    ):
        assert result.status_code == 404 and a["digest"] not in result.text
    assert await count_jobs(client, db) == (0, 0)
    saved = await saved_pair(client, await client.post(RESUME, json=confirm(second, b)), second)
    assert saved["title"] == "产品经理" and saved["salary"] == "30-40K"
    assert (await read(client, pending(first)))["card"] == a
    original = await saved_pair(client, await client.post(RESUME, json=first_body), first)
    assert original["title"] == "数据分析师" and original["salary"] == "22-30K"
    assert (await read(other_client, JOBS))["total"] == 0


async def test_concurrent_and_sequential_duplicate_confirmation(client, db, monkeypatch):
    """AC05。并发请求只有一次生成与一个确认回执，随后重放仍为 409。"""
    thread, card = await new_job(client)
    body = confirm(thread, card, salary="25-30K")
    generate = Mock(wraps=generation.generate_jd)
    monkeypatch.setattr(generation, "generate_jd", generate)
    replies = await asyncio.gather(client.post(RESUME, json=body), client.post(RESUME, json=body))
    winner, duplicate = sorted(replies, key=lambda r: r.status_code)
    conflict(duplicate, "DUPLICATE")
    await saved_pair(client, winner, thread)
    conflict(await client.post(RESUME, json=body), "DUPLICATE")
    assert len(await history(client, thread)) == 4
    assert await count_jobs(client, db) == (1, 1)
    assert (
        await db.scalar(
            text("SELECT count(*) FROM confirmation_receipts WHERE conversation_id=:id"),
            {"id": UUID(thread)},
        )
        == 1
    )
    generate.assert_called_once()


async def test_followup_retains_draft_and_new_business_invalidates_old_card(client, db):
    """AC08。追问和寒暄保留已填内容，另一个业务使旧卡永久失效。"""
    thread, card = await new_job(client)
    update = {"digest": card["digest"], "values": {"salary": "18-25K"}}
    assert (await client.patch(pending(thread), json=update)).status_code == 200
    for note in ("你好", "补充说明，工作时间是周一到周五", "确认"):
        turn = dict(await ask(client, note, thread))
        assert "interrupt" not in turn and "artifact" not in turn
        assert turn["final"]["requires_confirmation"] and not turn["final"]["saved"]
        draft = await read(client, pending(thread))
        assert draft["values"]["salary"] == "18-25K"
        assert draft["card"]["digest"] == card["digest"]
    new = await ask(client, "请出一道单选题，共1题，总分10分。", thread)
    assert dict(new)["final"]["abandoned"] is True
    exam = card_from(new, "exam")
    conflict(await client.post(RESUME, json=confirm(thread, card)), "ABANDONED")
    assert (await client.patch(pending(thread), json=update)).status_code == 409
    assert (await read(client, pending(thread)))["card"] == exam
    assert (await read(client, PAPERS))["total"] == 0
    exam_body = confirm(thread, exam, title="培训考试", subject="入职")
    result = dict(frames(await client.post(RESUME, json=exam_body), thread))
    assert result["final"]["saved"] and result["artifact"]["kind"] == "exam"
    assert (await read(client, PAPERS))["total"] == 1
    assert await count_jobs(client, db) == (0, 0)
    assert (await read(client, pending(thread)))["card"] is None
    conflict(await client.post(RESUME, json=exam_body), "DUPLICATE")
    conflict(await client.post(RESUME, json=confirm(thread, card)), "ABANDONED")


async def test_read_only_list_and_policy_citations_leave_card_in_place(client):
    """列表和制度问答在待确认期间仍可用，引用从正式消息回读。"""
    library = await client.post(
        "/api/v1/knowledge-bases",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "培训手册"},
    )
    policy = "员工试用期转正申请的最终审批人是部门负责人。"
    uploaded = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": library.json()["id"]},
        files={"file": ("手册.md", policy.encode(), "text/markdown")},
    )
    assert uploaded.status_code == 202
    thread, card = await new_job(client)
    events = dict(await ask(client, "列出我的岗位", thread))
    assert events["final"]["requires_confirmation"] and "interrupt" not in events
    events = dict(await ask(client, "员工试用期转正申请的最终审批人是谁？", thread))
    assert events["final"]["requires_confirmation"] and "interrupt" not in events
    refs = events["sources"]["sources"]
    assert any(ref["document_id"] == uploaded.json()["id"] for ref in refs)
    assert "[1]" in events["final"]["response"]
    assert (await history(client, thread))[-1]["context"]["sources"] == refs
    assert (await read(client, pending(thread)))["card"] == card


async def test_failed_followup_cannot_discard_valid_confirmation(client, monkeypatch):
    """只读追问失败时，用户仍应能恢复并提交已有确认。"""
    thread, card = await new_job(client)

    async def broken(*args):
        yield "部分回答"
        raise AppError(502, "CHAT_INTERRUPTED", "模型已断开")

    monkeypatch.setattr(routing, "chat", broken)
    events = dict(await ask(client, "你好", thread))
    assert "error" in events and "final" not in events
    assert (await read(client, pending(thread)))["card"] == card
    result = await client.post(RESUME, json=confirm(thread, card, salary="面议"))
    await saved_pair(client, result, thread)


async def test_explicit_new_job_with_same_requirements_invalidates_first_card(client):
    thread, card = await new_job(client)
    new = card_from(await ask(client, "另起一个需求，" + PROMPT, thread))
    assert new["digest"] != card["digest"]
    conflict(await client.post(RESUME, json=confirm(thread, card, salary="面议")), "ABANDONED")
    assert (await read(client, pending(thread)))["card"] == new
    assert (await read(client, JOBS))["total"] == 0


async def test_failed_new_business_does_not_restore_superseded_card(client):
    """无可评分岗位导致新需求失败，已放弃的旧需求不能恢复。"""
    thread, card = await new_job(client)
    events = dict(await ask(client, "帮我筛选简历", thread))
    assert events["error"]["code"] == "CRITERIA_REQUIRED" and "final" not in events
    assert (await read(client, pending(thread)))["card"] is None
    conflict(await client.post(RESUME, json=confirm(thread, card, salary="面议")), "ABANDONED")
    assert (await read(client, JOBS))["total"] == 0


async def test_ambiguous_edit_requires_target_and_only_changes_selected_job(client):
    """AC04。同名岗位必须选 ID。另一个会话的最新记录不能作为默认目标。"""
    ids = []
    for city in ("上海", "深圳"):
        created = await client.post(
            JOBS,
            headers={"Idempotency-Key": str(uuid4())},
            json={"title": "数据分析师", "location": city, "content": f"{city}\n薪资：20-25K"},
        )
        assert created.status_code == 201
        ids.append(created.json()["id"])
    stream = await ask(client, "修改数据分析师岗位的薪资为30-40K")
    card = card_from(stream, "edit_jd")
    thread = stream[0][1]["thread_id"]
    target = next(field for field in card["fields"] if field["name"] == "target_id")
    assert {row["value"] for row in target["options"]} == set(ids)
    assert "target_id" in card["missing_fields"]
    for wrong in ("", str(uuid4())):
        assert (
            await client.post(RESUME, json=confirm(thread, card, target_id=wrong))
        ).status_code == 422
    before = await read(client, f"{JOBS}/{ids[1]}")
    value = confirm(thread, card, target_id=ids[0], instruction="把薪资改为30-40K")
    result = dict(frames(await client.post(RESUME, json=value), thread))
    assert result["artifact"]["id"] == ids[0] and result["final"]["saved"]
    assert "30-40K" in (await read(client, f"{JOBS}/{ids[0]}"))["content"]
    assert (await read(client, f"{JOBS}/{ids[1]}")) == before
    again = card_from(await ask(client, "把刚才那个岗位的薪资改为35-45K", thread), "edit_jd")
    assert again["values"]["target_id"] == ids[0]


async def test_batch_delete_requires_confirmation_and_rechecks_selected_ids(client):
    ids = []
    for title in ("数据分析师", "产品经理"):
        created = await client.post(
            JOBS,
            headers={"Idempotency-Key": str(uuid4())},
            json={"title": title, "content": "职责"},
        )
        ids.append(created.json()["id"])
    stream = await ask(client, "删除我的全部岗位")
    thread = stream[0][1]["thread_id"]
    card = card_from(stream, "delete")
    assert set(card["values"]["target_ids"]) == set(ids)
    wrong = confirm(thread, card, target_ids=[*ids, str(uuid4())])
    assert (await client.post(RESUME, json=wrong)).status_code == 422
    assert (await read(client, JOBS))["total"] == 2
    selected = confirm(thread, card, target_ids=ids[:1])
    events = dict(frames(await client.post(RESUME, json=selected), thread))
    assert events["artifact"]["kind"] == "deleted" and events["artifact"]["id"] == ids[0]
    assert [row["id"] for row in (await read(client, JOBS))["items"]] == ids[1:]
    conflict(await client.post(RESUME, json=confirm(thread, card, target_ids=ids)), "DUPLICATE")


async def test_deleting_thread_removes_checkpoint_but_keeps_committed_artifacts(client, db):
    thread, card = await new_job(client)
    response = await client.post(RESUME, json=confirm(thread, card, salary="面议"))
    job = await saved_pair(client, response, thread)
    card_from(await ask(client, PROMPT, thread))
    count = text("SELECT count(*) FROM agent_state.checkpoints WHERE thread_id=:thread")
    assert await db.scalar(count, {"thread": thread})
    assert (await client.delete(f"{CONVS}/{thread}")).status_code == 204
    assert (await client.get(f"{CONVS}/{thread}/messages")).status_code == 404
    assert (await read(client, pending(thread)))["card"] is None
    assert await db.scalar(count, {"thread": thread}) == 0
    for table in ("checkpoint_blobs", "checkpoint_writes"):
        count = text(f"SELECT count(*) FROM agent_state.{table} WHERE thread_id=:thread")
        assert await db.scalar(count, {"thread": thread}) == 0
    assert await db.scalar(select(Message.id).filter_by(conversation_id=UUID(thread))) is None
    assert await read(client, f"{JOBS}/{job['id']}") == job
    assert await count_jobs(client, db) == (1, 1)


async def test_resume_file_is_scored_once_and_plan_requires_new_confirmation(client):
    """文件随确认提交。面试分流在第二张卡提交前不得写入。"""
    thread, jd = await new_job(client)
    result = await client.post(RESUME, json=confirm(thread, jd, salary="面议"))
    job = await saved_pair(client, result, thread)
    card = card_from(await ask(client, "请为刚才的岗位筛选简历", thread), "resume")
    assert card["values"]["job_description_id"] == job["id"]
    assert card["missing_fields"] == ["file"]
    assert (await client.post(RESUME, json=confirm(thread, card))).status_code == 422
    path = "/api/v1/resume-evaluations"
    assert (await read(client, path))["total"] == 0
    data = {"thread_id": thread, "value": json.dumps({"digest": card["digest"]})}
    upload = "姓名：李小山\n这份简历的私密正文只用于离线评分。".encode()
    files = {"file": ("简历.txt", upload, "text/plain")}
    bad = await client.post(RESUME, data={**data, "value": "{"}, files=files)
    assert bad.status_code == 422 and (await read(client, pending(thread)))["card"] == card
    response = await client.post(RESUME, data=data, files=files)
    score = dict(frames(response, thread))["artifact"]
    assert score["kind"] == "resume_evaluation" and score["stats"]["mode"] == "demo"
    conflict(await client.post(RESUME, data=data, files=files), "DUPLICATE")
    assert (await read(client, path))["total"] == 1
    assert "私密正文" not in response.text + str(await history(client, thread))
    evaluation = f"{path}/{score['id']}"
    interview = card_from(await ask(client, "给这位候选人生成面试方案", thread), "interview")
    assert interview["values"]["resume_evaluation_id"] == score["id"]
    assert (await read(client, evaluation))["status"] == "pending"
    result = await client.post(RESUME, json=confirm(thread, interview))
    artifact = dict(frames(result, thread))["artifact"]
    assert artifact["kind"] == "interview_plan" and artifact["stats"]["question_count"] >= 15
    assert (await read(client, evaluation))["status"] == "interview"
    assert (await client.delete(f"{CONVS}/{thread}")).status_code == 204
    assert (await client.get(evaluation + "/file")).content == upload
    plan = await read(client, "/api/v1/interview-plans/" + artifact["id"])
    assert plan["resume_evaluation_id"] == score["id"]


async def test_agent_requires_active_login_and_accepts_legacy_admin(anonymous, other_client, db):
    thread, card = await new_job(other_client)
    patch = {"digest": card["digest"], "values": {"salary": "面议"}}
    owner = UUID((await read(other_client, "/api/v1/auth/me"))["id"])
    user = await db.get(User, owner)
    user.roles = [await db.scalar(select(Role).filter_by(name="admin"))]
    user.is_active = False
    await db.commit()
    for http in (anonymous, other_client):
        assert (await http.get(pending(thread))).status_code == 401
        assert (await http.patch(pending(thread), json=patch)).status_code == 401
        assert (await http.post(CHAT, json={"message": PROMPT})).status_code == 401
        assert (await http.post(RESUME, json=confirm(thread, card))).status_code == 401

    user.is_active = True
    await db.commit()
    assert (await read(other_client, pending(thread)))["card"] == card
    assert (await other_client.patch(pending(thread), json=patch)).status_code == 200
    edited = (await read(other_client, pending(thread)))["card"]
    response = await other_client.post(RESUME, json=confirm(thread, edited))
    assert (await saved_pair(other_client, response, thread))["salary"] == "面议"
    assert (await new_job(other_client))[0] != thread


async def test_reject_direct_execution_and_knowledge_thread(client):
    r = await client.post(
        CONVS, json={"source": "knowledge"}, headers={"Idempotency-Key": str(uuid4())}
    )
    thread = r.json()["id"]
    for extra, code in [
        ({"auto_execute": True}, 422),
        ({"confirmed_requirements": {"salary": "面议"}}, 422),
        ({"conversation_id": thread}, 409),
        ({"conversation_id": str(uuid4())}, 404),
        ({"conversation_id": "非法"}, 422),
        ({"message": " "}, 422),
    ]:
        res = await client.post(CHAT, json={"message": PROMPT, **extra})
        assert res.status_code == code
    assert not await history(client, thread)
    assert (await read(client, CONVS))["total"] == 1
    assert (await read(client, JOBS))["total"] == 0


async def test_second_save_failure_emits_only_committed_job(client, db, monkeypatch):
    """故障注入。JD 已提交，评分标准数据库写入失败，不能报全流程成功。"""
    thread, card = await new_job(client)
    body = confirm(thread, card, salary="面议")
    monkeypatch.setattr(
        recruitment, "save_criteria", AsyncMock(side_effect=SQLAlchemyError("敏感故障原文"))
    )
    response = await client.post(RESUME, json=body)
    events = frames(response, thread)
    assert events[-2][0] == "error" and events[-2][1]["code"] == "PARTIAL_SAVE"
    assert [a["kind"] for kind, a in events if kind == "artifact"] == ["jd"]
    row = (await history(client, thread))[-1]
    assert "敏感故障原文" not in response.text + str(row)
    assert row["context"]["artifacts"][0]["id"] == dict(events)["artifact"]["id"]
    assert not row["context"]["saved"]
    conflict(await client.post(RESUME, json=body), "DUPLICATE")
    assert await count_jobs(client, db) == (1, 0)
    assert (await read(client, pending(thread)))["card"] is None
    assert card_from(await ask(client, PROMPT, thread))["digest"] != card["digest"]


async def test_failed_message_write_does_not_hide_recoverable_card(client, monkeypatch):
    write = conversations.finish_turn
    called = False

    async def once(*args, **kwargs):
        nonlocal called
        if not called:
            called = True
            raise SQLAlchemyError("敏感故障原文")
        await write(*args, **kwargs)

    monkeypatch.setattr(conversations, "finish_turn", once)
    events = dict(await ask(client))
    thread = events["meta"]["thread_id"]
    assert events["error"]["stage"] == "persist" and "final" not in events
    assert "敏感故障原文" not in str(events)
    assert not (await history(client, thread))[-1]["context"]["saved"]
    assert (await read(client, pending(thread)))["card"] == events["interrupt"]["payload"]["card"]


@pytest.mark.parametrize("path", [CHAT, RESUME])
async def test_client_disconnect_while_streaming(client, db, monkeypatch, path):
    """AC06。ASGI 断流后，已提交的卡不再重放，追问中的卡仍能恢复。"""
    thread, card = await new_job(client)
    started = asyncio.Event()

    async def blocked(*args, **kwargs):
        yield "半段内容"
        await asyncio.Event().wait()

    if path == RESUME:
        monkeypatch.setattr(generation, "generate_jd", blocked)
        body = confirm(thread, card, salary="面议")
    else:
        monkeypatch.setattr(routing, "chat", blocked)
        body = {"conversation_id": thread, "message": "你好"}
    req = client.build_request("POST", path, json=body)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "scheme": "https",
        "method": "POST",
        "path": path,
        "query_string": b"",
        "headers": [(k.lower(), v) for k, v in req.headers.raw],
    }
    sent = False
    output = bytearray()

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": req.content}
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        output.extend(message.get("body", b""))
        if b"event: delta" in output:
            started.set()

    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    assert started.is_set() and b"event: done" not in output
    saved = (await history(client, thread))[-1]
    assert saved["context"]["status"] in {"partial", "interrupted"}
    assert not saved["context"].get("saved") and not saved["context"].get("artifacts")
    assert await count_jobs(client, db) == (0, 0)
    restored = await read(client, pending(thread))
    if path == RESUME:
        assert restored["card"] is None
        assert card_from(await ask(client, PROMPT, thread))["digest"] != card["digest"]
    else:
        assert restored["card"] == card
        result = await client.post(RESUME, json=confirm(thread, card, salary="面议"))
        await saved_pair(client, result, thread)
