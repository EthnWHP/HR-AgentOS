"""M12-AC-07。使用临时数据库、临时文件目录和各模块的离线 HTTP 夹具。"""

from asyncio import CancelledError
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, call
from uuid import UUID

import pytest
import test_agent as agent
import test_exams as exams
import test_interviews as interviews
import test_knowledge as knowledge
from sqlalchemy import select, text, update

from app.models.conversation import Conversation, Message
from app.models.exam import ExamResult
from app.models.interview import Interview
from app.models.knowledge import KnowledgeAudit, KnowledgeBase
from app.models.screening import ResumeEvaluation
from app.services import audit_retention

offline = agent.offline
grade = exams.grade
visitor = exams.visitor
candidate = interviews.candidate
path = interviews.path


async def test_history_readable_until_owner_deletes(
    client, other_client, db, candidate, path, visitor
):
    assert (await interviews.upload(client, path)).status_code == 202
    exam = await exams.create(client)
    submitted = await exams.submit(visitor, exam)
    resume_url = f"{interviews.RESUMES}/{candidate}"
    score_url = f"{exams.RESULTS}/{submitted['result_id']}"
    resume_id, interview_id, score_id = (
        UUID(url.rsplit("/", 1)[1]) for url in (resume_url, path, score_url)
    )

    now = datetime.now(UTC)
    old = now - timedelta(days=800)
    await db.execute(
        update(ResumeEvaluation)
        .where(ResumeEvaluation.id == resume_id)
        .values(created_at=old, updated_at=old)
    )
    await db.execute(
        update(Interview)
        .where(Interview.id == interview_id)
        .values(created_at=old, updated_at=old, start_at=old, end_at=old + timedelta(hours=1))
    )
    result = await db.get(ExamResult, score_id)
    result.submit_time = old
    result.snapshot = {**result.snapshot, "submitted_at": old.isoformat()}
    await db.commit()

    await audit_retention.purge(db.bind, now)
    resume = await interviews.detail(client, resume_url)
    assert datetime.fromisoformat(resume["created_at"]) == old and resume["metrics"]
    assert (await client.get(resume_url + "/file")).content.decode() == resume["resume_text"]
    interview = await interviews.detail(client, path)
    assert datetime.fromisoformat(interview["created_at"]) == old
    assert interview["transcript"] == interviews.TRANSCRIPT and interview["evaluation"]
    score = await exams.read(client, score_url)
    assert datetime.fromisoformat(score["submit_time"]) == old
    assert (
        score["score"] == submitted["score"]
        and score["questions"][-1]["student_answer"] == "个人答卷"
    )

    for url in (path, resume_url, score_url):
        assert (await other_client.get(url)).status_code == 404
        assert (await other_client.delete(url)).status_code == 404
    assert (await client.delete(resume_url)).status_code == 409  # 先处理关联面试
    assert (await client.delete(path)).status_code == 204
    assert (await client.delete(resume_url)).status_code == 204
    assert (await client.delete(score_url)).json() == {"deleted": True, "result_id": str(score_id)}
    for url in (path, resume_url, resume_url + "/file", score_url):
        assert (await client.get(url)).status_code == 404
    # 原件、转写、成绩快照都在对应业务行中，绕过 ORM 缓存复查。
    for model, row_id in (
        (Interview, interview_id),
        (ResumeEvaluation, resume_id),
        (ExamResult, score_id),
    ):
        assert await db.scalar(select(model.id).where(model.id == row_id)) is None


async def test_manual_delete_covers_files_vectors_and_checkpoints(client, db):
    kb_id = (await knowledge.create(client))["id"]
    await knowledge.index(client, kb_id)
    thread, _ = await agent.new_job(client)
    checkpoint = text("SELECT count(*) FROM agent_state.checkpoints WHERE thread_id=:thread")
    await audit_retention.purge(db.bind, datetime.now(UTC))
    assert await db.scalar(checkpoint, {"thread": thread})
    assert await knowledge.counts(db, kb_id) == (1, 1)
    assert len(knowledge.originals()) == 1

    assert (await client.delete(f"{agent.CONVS}/{thread}")).status_code == 204
    assert await db.get(Conversation, UUID(thread)) is None
    assert await db.scalar(select(Message.id).filter_by(conversation_id=UUID(thread))) is None
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
        query = text(f"SELECT count(*) FROM agent_state.{table} WHERE thread_id=:thread")
        assert await db.scalar(query, {"thread": thread}) == 0
    assert await knowledge.counts(db, kb_id) == (1, 1)
    assert (await client.delete(f"{knowledge.BASES}/{kb_id}")).status_code == 204
    assert await db.get(KnowledgeBase, UUID(kb_id)) is None
    assert await knowledge.counts(db, kb_id) == (0, 0)
    assert not knowledge.originals()


async def test_audits_expire_only_after_ninety_days(client, db):
    kb_id = (await knowledge.create(client))["id"]
    url = f"{knowledge.BASES}/{kb_id}"
    assert (await client.put(url, json={"name": "修订版"})).status_code == 200
    assert (await client.delete(url)).status_code == 204
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=90)
    audits = select(KnowledgeAudit.action).filter_by(knowledge_base_id=UUID(kb_id))
    assert set(await db.scalars(audits)) == {"create", "update", "delete"}
    for offset, action in enumerate(("create", "update", "delete"), start=-1):
        await db.execute(
            update(KnowledgeAudit)
            .filter_by(knowledge_base_id=UUID(kb_id), action=action)
            .values(created_at=cutoff + timedelta(seconds=offset))
        )
    await db.commit()
    assert await audit_retention.purge(db.bind, now) == 1
    assert set(await db.scalars(audits)) == {"update", "delete"}
    assert await audit_retention.purge(db.bind, now) == 0


async def test_cleanup_failure_retries_next_day_without_logging_parameters(monkeypatch, caplog):
    purge = AsyncMock(side_effect=[OSError("private detail"), 1])
    pause = AsyncMock(side_effect=[None, CancelledError()])
    monkeypatch.setattr(audit_retention, "purge", purge)
    monkeypatch.setattr(audit_retention, "sleep", pause)
    with pytest.raises(CancelledError):
        await audit_retention.run(object())
    assert pause.await_args_list == [call(86400), call(86400)]
    assert purge.await_count == 2
    assert "OSError" in caplog.text and "private detail" not in caplog.text
