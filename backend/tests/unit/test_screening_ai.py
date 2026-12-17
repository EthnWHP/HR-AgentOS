"""合成响应与本地模板。网络分支使用替身，不访问 Dify。"""

import json

import httpx
import pytest

from app.core.errors import AppError
from app.services import screening_ai as ai


def _result(total=88, **fields):
    data = {
        "evaluation_metrics": [
            {"name": "技能", "score": 40, "max": 50},
            {"评价指标": "项目", "score": "48", "max": 60, "reason": "报告与看板"},
        ],
        "total_score": total,
        **fields,
    }
    return json.dumps(data, ensure_ascii=False)


def test_original_score_conversion_and_aliases():
    data = _result(
        "88",
        name=" 姓名甲 ",
        position="分析师",
        评价人="无关",
        工作年限="3.5年",
        教育水平="本科",
        毕业院校="示例大学",
    )
    reply = "<think>不应保留</think>\n```json\n" + data + "\n```"
    assert ai.parse_evaluation(reply) == {
        "candidate_name": "姓名甲",
        "candidate_position": "分析师",
        "work_years": 3.5,
        "education": "本科",
        "school": "示例大学",
        "model_score": 88.0,
        "total_score": 80.0,
        "metrics": [
            {"name": "技能", "score": 40, "max": 50, "reason": ""},
            {"name": "项目", "score": 48, "max": 60, "reason": "报告与看板"},
        ],
    }


def test_final_score_zero_is_not_recalculated_from_components():
    result = ai.parse_evaluation(
        _result(
            0,
            workYears=0,
            evaluation_metrics=[
                {"dimension": "技能", "score": 52, "max": 100},
                {"维度": "淘汰检查", "score": 0, "max": 0, "reason": "未满足必要条件"},
            ],
        )
    )
    assert result["work_years"] == 0
    assert result["total_score"] == result["model_score"] == 0
    assert result["metrics"][0]["score"] == 52
    assert result["metrics"][1]["max"] == 0


@pytest.mark.parametrize(("total", "expected"), [(120, 100), (-5, 0), (72.345, 72.3)])
def test_percent_clipping_and_optional_fields(total, expected):
    result = ai.parse_evaluation(_result(total, evaluation_metrics=[{"name": "项目"}]))
    assert result["model_score"] == total
    assert result["total_score"] == expected
    assert result["candidate_position"] == ""
    assert result["work_years"] is None
    assert result["metrics"] == [{"name": "项目", "score": 0, "max": 100, "reason": ""}]


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "[]",
        "{}",
        "说明：" + _result(),
        "<think>未闭合" + _result(),
        '{"evaluation_metrics": [{"name": "技能"}]}',
        _result(None),
        _result("八十"),
        _result(True),
        _result("NaN"),
        _result("1e500"),
        _result(evaluation_metrics=[]),
        _result(evaluation_metrics="无"),
        _result(evaluation_metrics=[22]),
        _result(evaluation_metrics=[{}]),
        _result(evaluation_metrics=[{"name": "技能", "max": -1}]),
        _result(evaluation_metrics=[{"name": "技能", "score": False}]),
        _result(evaluation_metrics=[{"name": "技能", "score": "NaN"}]),
        _result(name="不应泄漏\x00"),
        _result(school="\ud800"),
    ],
)
def test_reject_invalid_result_without_echoing_content(answer):
    with pytest.raises(AppError) as exc:
        ai.parse_evaluation(answer)
    assert exc.value.code == "EVALUATION_INVALID"
    assert exc.value.status == 502
    assert "不应泄漏" not in exc.value.message
    assert not exc.value.details


def _lines(n):
    return "\n".join(f"{i}. 如何核对第 {i} 项数据？" for i in range(1, n + 1))


def test_unambiguous_count_with_markdown_and_notes():
    plan = [
        "# 面试方案",
        "## 面试题",
        _lines(10),
        "Q11 如何判断分析方法有效",
        "- 请说明模型选择依据。",
        "第13题：请举例说明如何划分测试集。",
        "如何选择评价指标？如何确定阈值？",
        "**15、** 请复盘一次失败的项目。",
        "- 参考答案：提供可验证的事实。",
        "考察点：沟通是否清晰？",
    ]
    assert ai.check_plan("\n".join(plan)) == {"question_count": 15, "method": "heuristic"}


@pytest.mark.parametrize(
    "payload",
    [
        {"questions": [f"题目 {i}" for i in range(15)]},
        {"data": {"interview_questions": [{"question": f"题目 {i}"} for i in range(15)]}},
        {"question_count": 15},
    ],
)
def test_structured_fragments_before_heuristic(payload):
    content = '说明 {"bad"\n```json\n' + json.dumps(payload) + "\n```\n" + _lines(2)
    assert ai.check_plan(content) == {"question_count": 15, "method": "structured"}


@pytest.mark.parametrize(
    ("content", "count", "method"),
    [
        ("有十五道题", 0, "heuristic"),
        (_lines(14), 14, "heuristic"),
        (
            "## 1. 项目经验\n- 时长：10 分钟\n---\n"
            + _lines(14)
            + "\n- **考察要点**：是否能举例？",
            14,
            "heuristic",
        ),
        ('{"questions":[null, {}, " "], "question_count": 20}' + _lines(15), 0, "structured"),
        (_lines(15) + '{"question_count":14}', 14, "structured"),
    ],
)
def test_plan_below_threshold(content, count, method):
    with pytest.raises(AppError) as exc:
        ai.check_plan(content)
    assert exc.value.status == 422
    assert exc.value.code == "CONTENT_BELOW_THRESHOLD"
    assert exc.value.details == {"question_count": count, "method": method}


async def test_request_contract_with_mock_transport(monkeypatch):
    calls = []

    def handle(request):
        assert request.url.path == "/v1/chat-messages"
        body = json.loads(request.content)
        calls.append((body["inputs"], body["query"], body["response_mode"]))
        if body["inputs"]["type"] == 3:
            return httpx.Response(200, json={"data": {"answer": _result()}})
        frames = [
            json.dumps({"event": "message", "answer": part}) for part in ["面试方案\n", _lines(15)]
        ]
        return httpx.Response(
            200,
            text="".join("data: " + frame + "\n\n" for frame in frames)
            + 'data: {"event":"message_end"}\n\n',
        )

    monkeypatch.setattr(ai.settings, "dify_mode", "live")
    monkeypatch.setattr(ai.settings, "dify_api_key", "test")
    monkeypatch.setattr(ai.settings, "dify_base_url", "https://example.invalid/v1")
    client = ai.DifyClient(httpx.MockTransport(handle))
    monkeypatch.setattr(ai, "DifyClient", lambda: client)
    assert (await ai.evaluate_resume("简历原文", "岗位名称", "标准 v2"))["total_score"] == 80
    stream = ai.generate_plan("简历原文", "岗位正文")
    assert [part async for part in stream] == ["面试方案\n", _lines(15)]
    assert calls == [
        ({"type": 3, "jianli": "简历原文", "jobName": "岗位名称"}, "标准 v2", "blocking"),
        (
            {"type": 4, "jianli": "简历原文", "jd": "岗位正文"},
            "请根据简历和 JD 生成面试方案",
            "streaming",
        ),
    ]


async def test_offline_clear_labels_and_no_external_requests(monkeypatch):
    monkeypatch.setattr(ai.settings, "dify_mode", "demo")
    monkeypatch.setattr(ai, "DifyClient", lambda: pytest.fail("演示模式不应调用模型"))
    resume = "姓名：林清禾\n应聘岗位：数据分析师\n工作经验：4年\n学历：本科"
    result = await ai.evaluate_resume(resume, "岗位", ai.DEFAULT_CRITERIA)
    assert result["candidate_name"] == "林清禾"
    assert result["candidate_position"] == "数据分析师"
    assert result["work_years"] == 4
    assert [m["max"] for m in result["metrics"]] == [20, 25, 25, 20, 10]
    assert all("离线示例" in m["reason"] for m in result["metrics"])
    assert (await ai.evaluate_resume("无标签", "岗位", "自定义"))["candidate_name"] == "演示候选人"

    async def fast_stream(text):
        yield text

    monkeypatch.setattr(ai.dify_demo, "stream", fast_stream)
    plan = "".join([part async for part in ai.generate_plan(resume, "# 数据分析师\n岗位职责")])
    assert "离线示例" in plan and "数据分析师" in plan
    assert ai.check_plan(plan)["question_count"] == 15
