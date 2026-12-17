"""M09。真实 PostgreSQL 和 ASGI，评分替身只控制逐题返回值，不替代事务与权限检查。"""

import asyncio
import csv
import io
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.main import app
from app.models.exam import ExamResult, Question
from app.models.identity import Role, User
from app.services import exam_ai, exams
from app.services.exam_rules import choice_score

PAPERS = "/api/v1/exam-management/papers"
RESULTS = "/api/v1/exam-management/results"
EXPORT = RESULTS + "/export"
SHARE = "/api/v1/share/exams"


def key():
    return {"Idempotency-Key": str(uuid4())}


def paper(title="入职培训"):
    questions = [
        ("single_choice", "报到地点？", ["前台", "会议室"], "A", 2),
        ("multiple_choice", "哪些是附件？", ["总结", "发票", "清单"], "AC", 6),
        ("true_false", "最终审批人是部门负责人。", [], "正确", 4),
        ("short_answer", "请描述流程。", [], "内部标准答案", 8),
    ]
    return {
        "title": title,
        "subject": "转正流程",
        # 部分题块解析成功也允许保存，卷面满分应为 20，不能照搬配置 100。
        "config": {
            "question_count": 10,
            "total_score": 100,
            "question_types": [q[0] for q in questions],
            "extra": "仅出题人可见",
        },
        "questions": [
            {
                "question_type": kind,
                "question_text": text,
                "options": options,
                "correct_answer": answer,
                "score": score,
                "explanation": "内部解析",
            }
            for kind, text, options, answer, score in questions
        ],
    }


@pytest.fixture
async def visitor(sessions):
    # conftest 中 client 登录后会给 anonymous 添加 token，另建无身份的浏览器上下文。
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as http:
        yield http


@pytest.fixture(autouse=True)
def grade(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("离线考试测试禁止调用外部服务")

    async def mark(q, answer):
        if q.question_type == "true_false":
            return (2 if answer else 0), "阅卷分支", None
        if q.question_type == "short_answer":
            return 0, "阅卷分支", "合成阅卷超时"
        return choice_score(q, answer), "本地规则", None

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    spy = AsyncMock(side_effect=mark)
    monkeypatch.setattr(exam_ai, "grade", spy)
    return spy


async def read(client, path, **params):
    res = await client.get(path, params=params)
    assert res.status_code == 200, res.text
    return res.json()


async def create(client, title="入职培训"):
    res = await client.post(PAPERS, headers=key(), json=paper(title))
    assert res.status_code == 201, res.text
    return res.json()


def link(exam):
    return f"{SHARE}/{exam['share_token']}"


def submission(exam, name="林一", dept="研发部"):
    return {
        "student_name": name,
        "department": dept,
        "answers": [
            {"question_id": q["id"], "answer": value}
            for q, value in zip(exam["questions"], ["A", ["C"], "正确", "个人答卷"], strict=True)
        ],
    }


async def submit(visitor, exam, *args):
    res = await visitor.post(link(exam) + "/submit", json=submission(exam, *args))
    assert res.status_code == 200, res.text
    return res.json()


async def test_save_retry_and_partial_paper(client, other_client):
    headers = key()
    responses = await asyncio.gather(
        *(client.post(PAPERS, json=paper(), headers=headers) for _ in range(2))
    )
    assert sorted(r.status_code for r in responses) == [200, 201]
    first = responses[0].json()
    assert first == responses[1].json() == await read(client, f"{PAPERS}/{first['id']}")
    assert first["total_score"] == 20 and first["config"]["total_score"] == 100
    assert first["question_count"] == len(first["questions"]) == 4
    assert first["questions"][-1]["correct_answer"] == "内部标准答案"
    other = await other_client.post(PAPERS, headers=headers, json=paper())
    assert other.status_code == 201 and other.json()["id"] != first["id"]
    await create(client, "岗位技能")
    page = await read(client, PAPERS, size=1, page=2)
    assert page["total"] == 2 and page["items"][0]["id"] == first["id"]
    assert "questions" not in page["items"][0]
    assert (await read(client, PAPERS, search="岗位"))["total"] == 1
    assert (await read(client, PAPERS, search="%"))["total"] == 0


async def test_invalid_paper_or_duration_never_writes(client):
    data = paper()
    assert (await client.post(PAPERS, json=data)).status_code == 422
    for invalid in (
        {"duration_minutes": 30},
        {"config": {**data["config"], "duration_minutes": 60}},
        {"title": "  "},
        {"questions": []},
        {"questions": [{**data["questions"][0], "correct_answer": "Z"}]},
        {"questions": [{**data["questions"][0], "options": []}]},
        {"questions": [{**data["questions"][0], "score": 0}]},
    ):
        res = await client.post(PAPERS, headers=key(), json={**data, **invalid})
        assert res.status_code == 422, res.text
    assert (await read(client, PAPERS))["total"] == 0
    for path in (RESULTS, PAPERS):
        for params in ({"page": 0}, {"size": 101}):
            assert (await client.get(path, params=params)).status_code == 422


async def test_public_knowledge_not_a_material_grant(client, other_client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    kb = await client.post(
        "/api/v1/knowledge-bases", headers=key(), json={"name": "制度", "is_public": True}
    )
    doc = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": kb.json()["id"]},
        files={"file": ("入职.md", "内部合成正文".encode(), "text/markdown")},
    )
    assert doc.status_code == 202
    data = paper()
    data["config"]["document_ids"] = [doc.json()["id"]]
    denied = await other_client.post(PAPERS, headers=key(), json=data)
    assert denied.status_code == 404 and "内部合成正文" not in denied.text
    saved = await client.post(PAPERS, headers=key(), json=data)
    assert saved.status_code == 201 and saved.json()["config"]["document_ids"] == [doc.json()["id"]]
    assert "内部合成正文" not in saved.text


async def test_failure_after_question_insert_rolls_back_whole_paper(client, db):
    old = await create(client)
    path = f"{PAPERS}/{old['id']}"
    headers = key()
    engine = db.bind.sync_engine

    def fail(conn, cursor, statement, params, ctx, many):
        if statement.lower().startswith("insert into questions"):
            raise SQLAlchemyError("synthetic insert failure")

    event.listen(engine, "after_cursor_execute", fail)
    try:
        failed_create = await client.post(PAPERS, headers=headers, json=paper("失败的创建"))
        failed_update = await client.put(path, json=paper("失败的修改"))
    finally:
        event.remove(engine, "after_cursor_execute", fail)
    for failure in (failed_create, failed_update):
        assert failure.status_code == 503 and "synthetic" not in failure.text
    assert (await read(client, PAPERS))["total"] == 1
    assert await read(client, path) == old
    assert (await client.post(PAPERS, headers=headers, json=paper("再次保存"))).status_code == 201


async def test_public_whitelist_and_snapshot(client, visitor, db, grade):
    exam = await create(client)
    share = await read(visitor, link(exam))
    assert set(share) == {"exam", "questions"}
    assert share["exam"] == {"title": "入职培训", "subject": "转正流程", "duration_minutes": 60}
    fields = {"id", "question_type", "question_text", "options", "score"}
    assert share["questions"] == [{k: q[k] for k in fields} for q in exam["questions"]]
    assert (await visitor.get(f"{SHARE}/{exam['id']}")).status_code == 404
    result = await submit(visitor, exam)
    assert set(result) == {"result_id", "questions", "score", "full_score"}
    assert result["questions"] == [
        {"id": q["id"], "score": s} for q, s in zip(exam["questions"], [2, 3, 2, 0], strict=True)
    ]
    assert result["full_score"] == 20 and result["score"] == 7
    assert grade.await_count == 4
    row = await db.get(ExamResult, UUID(result["result_id"]))
    assert row.status == "completed"
    snap = row.snapshot
    assert snap["exam"]["id"] == exam["id"] and snap["exam"]["title"] == exam["title"]
    assert snap["duration_minutes"] == 60 and snap["submitted_at"]
    assert snap["score"] == sum(q["score"] for q in snap["questions"]) == result["score"]
    assert snap["full_score"] == 20
    assert snap["questions"][2]["scoring_method"] == "阅卷分支"
    assert snap["questions"][-1]["zero_reason"] == "合成阅卷超时"
    detail = await read(client, f"{RESULTS}/{row.id}")
    assert detail["questions"][-1]["student_answer"] == "个人答卷"
    assert detail["questions"][1]["student_answer"] == ["C"]
    assert detail["questions"][-1]["correct_answer"] == "内部标准答案"
    assert all("zero_reason" not in q and "scoring_method" not in q for q in detail["questions"])
    assert detail["score"] == sum(q["score"] for q in detail["questions"])


async def test_anonymous_answer_and_tamper_validation(client, visitor, grade):
    exam = await create(client)
    body = submission(exam)
    target = link(exam) + "/submit"
    first = body["answers"][0]
    for invalid in (
        {"department": " "},
        {"student_name": " "},
        {"remaining_time": 400},
        {"answers": [first, first]},
        {"answers": [{**first, "question_id": str(uuid4())}]},
        {"answers": [{**first, "answer": {"forged": 1}}]},
        {"answers": [{**first, "correct_answer": "B"}]},
    ):
        res = await visitor.post(target, json={**body, **invalid})
        assert res.status_code == 422, res.text
    grade.assert_not_awaited()
    assert (await read(client, RESULTS))["total"] == 0
    # 本地计时耗尽时允许空答卷。
    res = await visitor.post(target, json={**body, "answers": []})
    assert res.status_code == 200 and len(res.json()["questions"]) == 4 and res.json()["score"] == 0


@pytest.mark.parametrize("field,bad", [("correct_answer", "Z"), ("options", []), ("score", 5)])
async def test_bad_persisted_question_blocks_grading(client, visitor, db, grade, field, bad):
    exam = await create(client)
    row = await db.get(Question, UUID(exam["questions"][1]["id"]))
    setattr(row, field, bad)
    await db.commit()
    result = await visitor.post(link(exam) + "/submit", json=submission(exam))
    assert result.status_code == 422 and result.json()["code"] == "INVALID_PAPER"
    grade.assert_not_awaited()
    assert (await read(client, RESULTS))["total"] == 0


async def test_concurrent_hand_in_grades_once_and_denies_replay(client, visitor, grade):
    exam = await create(client)
    path = link(exam) + "/submit"
    responses = await asyncio.wait_for(
        asyncio.gather(*(visitor.post(path, json=submission(exam)) for _ in range(2))), timeout=10
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    repeat = await visitor.post(path, json={**submission(exam), "answers": []})
    assert repeat.status_code == 409 and repeat.json()["code"] == "EXAM_ALREADY_SUBMITTED"
    assert grade.await_count == 4
    assert (await read(client, RESULTS))["total"] == 1
    await submit(visitor, exam, "林一", "销售部")
    assert (await read(client, RESULTS))["total"] == 2


async def test_grading_blocks_edits_but_allows_other_students(client, visitor, grade):
    exam = await create(client)
    path = f"{PAPERS}/{exam['id']}"
    entered, release = asyncio.Event(), asyncio.Event()
    mark = grade.side_effect

    async def pause_first(q, answer):
        if not entered.is_set():
            entered.set()
            await release.wait()
        return await mark(q, answer)

    grade.side_effect = pause_first
    first = asyncio.create_task(submit(visitor, exam))
    try:
        # 第一人阅卷未完成。改卷与删卷均须立即拒绝，第二人应能正常提交。
        async with asyncio.timeout(5):
            await entered.wait()
            duplicate = await visitor.post(link(exam) + "/submit", json=submission(exam))
            assert duplicate.status_code == 409 and grade.await_count == 1
            for response in (await client.put(path, json=paper("改卷")), await client.delete(path)):
                assert response.status_code == 409 and response.json()["code"] == "EXAM_BUSY"
            second = await submit(visitor, exam, "林二")
    finally:
        release.set()
        saved = await asyncio.wait_for(first, timeout=5)
    assert saved["result_id"] != second["result_id"]
    assert (await client.delete(f"{RESULTS}/{saved['result_id']}")).status_code == 200
    replacement = await submit(visitor, exam)
    assert replacement["result_id"] != saved["result_id"]
    assert (await read(client, RESULTS))["total"] == 2


async def test_replacement_and_deletion_keep_existing_scores(client, visitor, db, grade):
    exam = await create(client)
    path = f"{PAPERS}/{exam['id']}"
    result = await submit(visitor, exam)
    detail = f"{RESULTS}/{result['result_id']}"
    original = await read(client, detail)
    updated = paper("更新后的制度考试")
    updated["questions"] = updated["questions"][:1]
    saved = await client.put(path, json=updated)
    assert saved.status_code == 200 and saved.json()["total_score"] == 2
    assert link(saved.json()) == link(exam)
    assert (await read(visitor, link(exam)))["exam"]["title"] == updated["title"]
    assert await read(client, detail) == original
    for name, status in (("林一", 409), ("新考生", 422)):
        res = await visitor.post(link(exam) + "/submit", json=submission(exam, name))
        assert res.status_code == status
    assert grade.await_count == 4
    assert (await client.delete(path)).json() == {"deleted": True, "paper_id": exam["id"]}
    assert (await visitor.get(link(exam))).status_code == 404
    assert (await visitor.post(link(exam) + "/submit", json=submission(exam))).status_code == 404
    assert not await db.scalar(
        select(func.count()).select_from(Question).filter_by(exam_id=UUID(exam["id"]))
    )
    assert await read(client, detail) == original
    assert (await client.delete(detail)).json() == {
        "deleted": True,
        "result_id": result["result_id"],
    }
    assert await db.get(ExamResult, UUID(result["result_id"])) is None
    assert (await client.get(detail)).status_code == 404


def csv_rows(response):
    assert response.status_code == 200 and response.content.startswith(b"\xef\xbb\xbf")
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert all(
        secret not in response.text
        for secret in (
            "阅卷分支",
            "合成阅卷超时",
            "内部标准答案",
            "个人答卷",
            "内部解析",
            "评分方式",
            "记零原因",
        )
    )
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


async def test_exam_ownership_independent_of_legacy_roles(client, other_client, visitor, db):
    exam = await create(client)
    paper_url = f"{PAPERS}/{exam['id']}"
    result = await submit(visitor, exam)
    result_url = f"{RESULTS}/{result['result_id']}"
    for path in (PAPERS, paper_url, RESULTS, result_url, EXPORT):
        assert (await visitor.get(path)).status_code == 401
    admin = await db.scalar(select(Role).filter_by(name="admin"))
    stranger = await db.get(User, UUID((await read(other_client, "/api/v1/auth/me"))["id"]))
    stranger.roles = [admin]
    await db.commit()
    for path in (paper_url, result_url):
        assert (await other_client.get(path)).status_code == 404
        assert (await other_client.delete(path)).status_code == 404
    assert (await other_client.put(paper_url, json=paper())).status_code == 404
    assert (await read(other_client, PAPERS))["total"] == 0
    assert (await read(other_client, RESULTS, exam_id=exam["id"]))["total"] == 0
    assert csv_rows(await other_client.get(EXPORT, params={"exam_id": exam["id"]})) == [
        ["姓名", "部门", "考试", "提交时间", "满分", "总分"]
    ]
    owner = await db.get(User, UUID((await read(client, "/api/v1/auth/me"))["id"]))
    owner.roles = [admin]
    await db.commit()
    assert (await read(client, PAPERS))["total"] == 1
    assert (await read(client, paper_url))["id"] == exam["id"]
    assert (await read(client, RESULTS))["total"] == 1
    assert (await read(client, result_url))["id"] == result["result_id"]
    assert len(csv_rows(await client.get(EXPORT))) == 2
    assert (await client.delete(result_url)).json()["deleted"]


async def test_results_search_csv_safety_and_limits(client, visitor, monkeypatch):
    exam = await create(client, "=1+3")
    second = await create(client, "沟通技能")
    first = await submit(visitor, exam, "+3,4", "@SUM(1)")
    await submit(visitor, exam, "林二", "销售部")
    await submit(visitor, second, "林三", "研发部")
    paged = await read(client, RESULTS, page=2, size=1)
    assert paged["total"] == 3 and len(paged["items"]) == 1
    assert "questions" not in paged["items"][0] and "snapshot" not in paged["items"][0]
    filters = {"exam_id": exam["id"], "search": "3,4", "department": "@SUM(1)"}
    assert (await read(client, RESULTS, **filters))["items"][0]["id"] == first["result_id"]
    for params, total in (
        ({"exam_id": exam["id"]}, 2),
        ({"department": "销售部"}, 1),
        ({"search": "林"}, 2),
        ({"search": "%"}, 0),
        ({"search": "_"}, 0),
    ):
        assert (await read(client, RESULTS, **params))["total"] == total
    assert exams.EXPORT_LIMIT == 5000
    monkeypatch.setattr(exams, "EXPORT_LIMIT", 1)
    denied = await client.get(EXPORT)
    assert denied.status_code == 429 and denied.json()["code"] == "EXPORT_TOO_LARGE"
    header, row = csv_rows(await client.get(EXPORT, params=filters))
    assert header == [
        "姓名",
        "部门",
        "考试",
        "提交时间",
        "满分",
        "总分",
        *[f"第{i}题得分" for i in range(1, 5)],
    ]
    assert row[:3] == ["'+3,4", "'@SUM(1)", "'=1+3"]
    assert float(row[4]) == first["full_score"]
    assert float(row[5]) == sum(float(value) for value in row[6:]) == first["score"]
    assert [float(value) for value in row[6:]] == [q["score"] for q in first["questions"]]


async def test_decimal_totals_and_export_across_versions(client, visitor):
    exam = await create(client)
    await submit(visitor, exam)
    update = paper("新版")
    update["questions"] = update["questions"][:2]
    update["questions"][0]["score"] = 0.1
    update["questions"][1]["score"] = 0.4
    second = (await client.put(f"{PAPERS}/{exam['id']}", json=update)).json()
    body = submission(exam, "林二")
    body["answers"] = [
        {**a, "question_id": q["id"]}
        for a, q in zip(body["answers"][:2], second["questions"], strict=True)
    ]
    receipt = (await visitor.post(link(exam) + "/submit", json=body)).json()
    assert receipt["score"] == 0.3 and receipt["full_score"] == 0.5
    header, latest, old = csv_rows(await client.get(EXPORT))
    assert len(header) == len(latest) == len(old) == 10
    assert latest[2] == "新版" and latest[-2:] == ["", ""]
    assert old[2] == exam["title"] and float(old[5]) == 7
