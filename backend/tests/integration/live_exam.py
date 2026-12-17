"""M09 真模型验收。隔离材料和业务数据，不产生可供真实考生访问的试卷。"""

import csv
import io
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.main import app
from app.models.exam import Exam, ExamResult
from app.services import exam_ai

pytestmark = pytest.mark.skipif(os.getenv("LIVE_EXAM") != "1", reason="会调用 Dify 与百炼")
ROOT = "/api/v1/exam-management"
P = ROOT + "/papers"
R = ROOT + "/results"


def events(response):
    assert response.status_code == 200
    frames = []
    for block in response.text.strip().split("\n\n"):
        if not block.startswith("event:"):
            continue
        event, data = block.splitlines()
        item = json.loads(data.removeprefix("data: "))
        assert event != "event: error", item["code"]
        frames.append((event[7:], item))
    assert frames[0][0] == "meta" and frames[-1][0] == "done"
    assert frames[-2][0] == "final" and not frames[-2][1]["saved"]
    assert "<think>" not in response.text
    return frames


async def test_live_exam(client, other_client, db, tmp_path, monkeypatch):
    # 公共 sessions fixture 强制离线，只有本文件显式 LIVE_EXAM=1 才允许真实调用。
    assert (
        settings.embedding_mode == "live" and settings.dify_api_key and settings.embedding_api_key
    )
    monkeypatch.setattr(settings, "dify_mode", "live")
    monkeypatch.setattr(settings, "knowledge_dir", tmp_path)
    kb = (
        await client.post(
            "/api/v1/knowledge-bases",
            json={"name": "模拟培训库", "is_public": True},
            headers={"Idempotency-Key": str(uuid4())},
        )
    ).json()["id"]
    sample = Path(__file__).resolve().parents[3] / "docs/examples/knowledge/员工手册.md"
    uploaded = await client.post(
        "/api/v1/documents/upload",
        data={"knowledge_base_id": kb},
        files={"file": (sample.name, sample.read_bytes(), "text/markdown")},
    )
    doc = uploaded.json()["id"]
    request = {"requirement_text": "请出单选、多选、判断、简答各1题，共4题，总分100分。"}
    intent = json.loads(
        events(
            await client.post(
                P + "/parse-intent", json=request, headers={"Accept": "text/event-stream"}
            )
        )[-2][1]["response"]
    )
    print("type=5 intent", intent, flush=True)
    assert not intent.pop("empty_fields")
    assert set(intent["question_types"]) == set(exam_ai.LABELS)
    assert intent["question_count"] == 4 and intent["total_score"] == 100
    config = {
        **intent,
        "document_ids": [doc],
        "extra": "考查报到、转正、设备借用。请为每种题型各出一道可从材料中核实的题。",
    }
    assert (await other_client.post(P + "/generate", json=config)).status_code == 404
    frames = events(await client.post(P + "/generate", json=config))
    stats = frames[-2][1]["stats"]
    questions = stats["questions"]
    assert (
        stats["parsed_count"] == 4 and not stats["failed_blocks"] and not stats["material_missing"]
    )
    assert {q["question_type"] for q in questions} == set(exam_ai.LABELS)
    assert sum(q["score"] for q in questions) == 100
    assert await db.scalar(select(func.count()).select_from(Exam)) == 0
    print(
        "type=5 generated",
        [(q["question_type"], q["score"], q["question_text"][:45]) for q in questions],
        "deltas",
        len(frames) - 4,
        "unsaved",
        flush=True,
    )
    data = {
        "title": "合成员工手册测验",
        "subject": "新员工培训",
        "config": config,
        "questions": questions,
    }
    headers = {"Idempotency-Key": str(uuid4())}
    saved = await client.post(P, json=data, headers=headers)
    assert saved.status_code == 201
    paper = saved.json()
    assert (await client.post(P, json=data, headers=headers)).json()["id"] == paper["id"]
    path = P + "/" + paper["id"]
    assert (await client.get(path)).json() == paper
    share = "/api/v1/share/exams/" + paper["share_token"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as guest:
        public = (await guest.get(share)).json()
        assert public["exam"]["duration_minutes"] == 60
        assert all(
            set(q) == {"id", "question_type", "question_text", "options", "score"}
            for q in public["questions"]
        )
        answers = []
        expected = 100
        for q in paper["questions"]:
            answer = q["correct_answer"]
            if q["question_type"] == "multiple_choice":
                assert len(answer) > 1
                answer = answer[0].lower()
                expected -= q["score"] / 2
            answers.append({"question_id": q["id"], "answer": answer})
        payload = {"student_name": "合成考生", "department": "培训组", "answers": answers}
        submitted = await guest.post(share + "/submit", json=payload)
        assert submitted.status_code == 200
        receipt = submitted.json()
        result_path = R + "/" + receipt["result_id"]
        assert (await guest.get(result_path)).status_code == 401
        assert (await guest.get(R + "/export")).status_code == 401
        duplicate = await guest.post(share + "/submit", json=payload)
        assert duplicate.status_code == 409
    row = await db.get(ExamResult, UUID(receipt["result_id"]))
    details = row.snapshot["questions"]
    print(
        "snapshot",
        [(q["question_type"], q["scoring_method"], q["score"], q["zero_reason"]) for q in details],
        "score",
        receipt["score"],
        "expected",
        expected,
        "duplicate",
        duplicate.status_code,
        flush=True,
    )
    assert all(q["zero_reason"] is None for q in details)
    assert len([q for q in details if q["scoring_method"] == "阅卷分支"]) == 2
    assert receipt["score"] == expected == sum(q["score"] for q in details)
    assert (await other_client.get(result_path)).status_code == 404
    result = (await client.get(result_path)).json()
    assert result["score"] == expected and "scoring_method" not in str(result)
    assert (
        await client.get(
            R, params={"exam_id": paper["id"], "department": "培训组", "search": "合成"}
        )
    ).json()["total"] == 1
    data.update(title="修订版", questions=questions[:1])
    assert (await client.put(path, json=data)).status_code == 200
    assert (await client.get(result_path)).json() == result
    csv_data = (await client.get(R + "/export", params={"exam_id": paper["id"]})).content
    rows = list(csv.reader(io.StringIO(csv_data.decode("utf-8-sig"))))
    assert len(rows) == 2 and float(rows[1][5]) == sum(map(float, rows[1][6:])) == expected
    print("snapshot unchanged after update. CSV", rows[1][4:], flush=True)
    assert (await client.delete(path)).status_code == 200
    assert (await guest_status(share)) == 404
    assert (await client.get(result_path)).json() == result
    assert (await client.delete(result_path)).status_code == 200
    assert (await client.delete("/api/v1/knowledge-bases/" + kb)).status_code == 204
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


async def guest_status(path):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as guest:
        return (await guest.get(path)).status_code
