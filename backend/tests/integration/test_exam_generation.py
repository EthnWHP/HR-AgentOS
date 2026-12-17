"""通过真实 HTTP 路由与隔离数据库验证模型异常，仅替换外部传输。"""

import json
from uuid import UUID, uuid4

import httpx
import pytest

from app.adapters.dify import DifyClient
from app.core.config import settings
from app.models.exam import ExamResult
from app.services import exam_ai

PAPERS = "/api/v1/exam-management/papers"
PARSE = PAPERS + "/parse-intent"
GENERATE = PAPERS + "/generate"
ACCEPT = {"Accept": "text/event-stream"}
INTENT = {"requirement_text": "请出判断题，共10题，总分100分"}
CONFIG = {"question_types": ["true_false"], "question_count": 10, "total_score": 100}


@pytest.fixture
def model(sessions, monkeypatch):
    calls, replies = [], []

    def handle(req):
        body = json.loads(req.content)
        calls.append(body)
        answer = replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if body["response_mode"] == "blocking":
            return httpx.Response(200, json={"answer": answer})
        content = json.dumps({"event": "message", "answer": answer})
        return httpx.Response(200, text=f"data: {content}\n\ndata: [DONE]\n\n")

    monkeypatch.setattr(settings, "dify_mode", "live")
    monkeypatch.setattr(settings, "dify_base_url", "https://example.invalid/v1")
    monkeypatch.setattr(settings, "dify_api_key", "synthetic")
    monkeypatch.setattr(exam_ai, "DifyClient", lambda: DifyClient(httpx.MockTransport(handle)))
    return calls, replies


def frames(response):
    assert response.status_code == 200
    pairs = [block.splitlines() for block in response.text.strip().split("\n\n")]
    assert pairs[0][0] == "event: meta" and pairs[-1][0] == "event: done"
    return {event[7:]: json.loads(data[6:]) for event, data in pairs}


async def test_parse_only_complete_json(client, model):
    calls, replies = model
    raw = json.dumps(CONFIG)
    replies.extend(
        [
            "说明" + raw,
            "```json\n" + raw + "\n```",
            '{"题型":[]}',
            '{"question_types":[]}',
            raw.replace("question_count", "questionCount"),
            raw.replace("100", "NaN"),
            raw + raw,
            "***题|判断||正确|10|说明",
        ]
    )
    for _ in range(len(replies)):
        events = frames(await client.post(PARSE, headers=ACCEPT, json=INTENT))
        assert list(events) == ["meta", "error", "done"]
        assert events["error"]["code"] == "PARSE_INCOMPLETE"
    replies.append("<think>推理</think>" + json.dumps({**CONFIG, "unrelated": True}))
    assert (await client.post(PARSE, json=INTENT)).json() == {**CONFIG, "empty_fields": []}
    replies.append(json.dumps({**CONFIG, "question_count": "10道", "total_score": True}))
    events = frames(await client.post(PARSE, headers=ACCEPT, json=INTENT))
    parsed = json.loads(events["final"]["response"])
    assert parsed["empty_fields"] == ["question_count", "total_score"]
    assert parsed["total_score"] is parsed["question_count"] is None
    assert parsed["question_types"] == ["true_false"]
    assert all(req["inputs"] == {"type": 5} for req in calls)
    assert (await client.get(PAPERS)).json()["total"] == 0


async def test_generation_valid_blocks_save_after_review(client, model):
    calls, replies = model
    valid = "".join(f"***第{i}题|判断||正确|10|说明" for i in range(1, 8))
    broken = "***缺段***|判断||对|10|空题干***非法分值|判断||对|0|零分"
    replies.extend([json.dumps(CONFIG), broken, "<think>推理</think>" + valid + broken])
    for failed in [1, 3]:
        events = frames(await client.post(GENERATE, json=CONFIG))
        assert "final" not in events
        assert events["error"]["code"] == "CONTENT_BELOW_THRESHOLD"
        assert events["error"]["details"]["failed_blocks"] == failed
    events = frames(await client.post(GENERATE, json=CONFIG))
    stats = events["final"]["stats"]
    assert events["artifact"]["stats"] == stats and not events["final"]["saved"]
    assert stats["material_missing"] and stats["parsed_count"] == 7 and stats["failed_blocks"] == 3
    assert "推理" not in str(events)
    assert calls[-1]["inputs"] == {"type": 5, "fileContent": "未提供文档内容"}
    assert (await client.get(PAPERS)).json()["total"] == 0
    data = {"title": "复核", "subject": "培训", "config": CONFIG, "questions": stats["questions"]}
    saved = await client.post(PAPERS, json=data, headers={"Idempotency-Key": str(uuid4())})
    assert saved.status_code == 201
    detail = (await client.get(PAPERS + "/" + saved.json()["id"])).json()
    assert detail["question_count"] == 7 and detail["total_score"] == 70


async def test_material_authorization_and_size_before_model(
    client, other_client, model, monkeypatch, tmp_path
):
    calls, replies = model
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    monkeypatch.setattr(settings, "embedding_mode", "demo")
    kb = await client.post(
        "/api/v1/knowledge-bases",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "公开问答", "is_public": True},
    )
    doc = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": kb.json()["id"]},
        files={"file": ("流程.md", "仅限授权命题".encode(), "text/markdown")},
    )
    data = {**CONFIG, "document_ids": [doc.json()["id"]]}
    assert (await other_client.post(GENERATE, json=data)).status_code == 404
    assert (await client.post(GENERATE, json={**data, "duration_minutes": 5})).status_code == 422
    with monkeypatch.context() as patch:
        patch.setattr(exam_ai, "LIMIT", 5)
        rejected = await client.post(GENERATE, json=data)
        assert rejected.status_code == 422 and rejected.json()["code"] == "MATERIAL_TOO_LONG"
    assert not calls
    replies.append("***培训|判断||对|1|说明")
    events = frames(await client.post(GENERATE, json=data))
    assert not events["final"]["stats"]["material_missing"]
    assert calls[0]["inputs"] == {"type": 5, "fileContent": "仅限授权命题"}


async def test_grading_failures_logged_and_snapshotted(client, model, db, caplog):
    calls, replies = model
    replies.extend(["<think>推理</think>5", "6分", httpx.ReadTimeout("私密错误"), ""])
    questions = [
        {
            "question_type": "true_false" if i == 0 else "short_answer",
            "question_text": f"第{i}题",
            "correct_answer": "正确",
            "score": 10,
        }
        for i in range(4)
    ]
    questions.append(
        {
            "question_type": "single_choice",
            "question_text": "单选",
            "options": ["是", "否"],
            "correct_answer": "A",
            "score": 10,
        }
    )
    data = {"title": "阅卷", "subject": "培训", "config": CONFIG, "questions": questions}
    saved = (await client.post(PAPERS, json=data, headers={"Idempotency-Key": str(uuid4())})).json()
    answers = [
        {"question_id": q["id"], "answer": "a" if q["options"] else "正确"}
        for q in saved["questions"]
    ]
    submitted = await client.post(
        "/api/v1/share/exams/" + saved["share_token"] + "/submit",
        json={
            "student_name": "合成姓名",
            "department": "合成部门",
            "answers": answers,
        },
    )
    assert submitted.status_code == 200
    assert submitted.json()["score"] == 15 and "zero_reason" not in submitted.text
    row = await db.get(ExamResult, UUID(submitted.json()["result_id"]))
    assert row.status == "completed"
    details = row.snapshot["questions"]
    assert [q["score"] for q in details] == [5, 0, 0, 0, 10]
    assert [q["zero_reason"] for q in details] == [
        None,
        "invalid_output",
        "GENERATION_FAILED",
        "empty_output",
        None,
    ]
    assert len(calls) == 4 and all(req["inputs"] == {"type": 6} for req in calls)
    assert "合成姓名" not in str(calls) and "合成部门" not in str(calls)
    assert "私密错误" not in caplog.text and "invalid_output" in caplog.text


async def test_demo_roundtrip(client):
    assert (await client.post(PARSE, json=INTENT)).json() == {**CONFIG, "empty_fields": []}
    events = frames(
        await client.post(GENERATE, json={**CONFIG, "question_types": list(exam_ai.LABELS)})
    )
    questions = events["final"]["stats"]["questions"]
    assert len(questions) == 10 and sum(q["score"] for q in questions) == 100
