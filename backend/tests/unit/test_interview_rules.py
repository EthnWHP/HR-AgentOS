"""面试评价 v1.1 计分阈值与证据不足时的处理。"""

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from app.core.errors import AppError
from app.services.interview_rules import apply_manual_scores, build_evaluation


def pair(verdict="切题", substance="action", followup="none"):
    return {
        "question": "怎样核实订单数？",
        "question_turns": [1],
        "answer": "我会按订单号去重后对账。",
        "answer_turns": [2],
        "verdict": verdict,
        "substance": substance,
        "followup": followup,
    }


REPORT = {
    "total_score": 100,
    "recommendation": "推荐",
    "confidence": "高",
    "dimensions": [
        {"name": "逻辑条理性", "score": 3, "reason": "步骤明确", "evidence": "按订单号去重后对账"},
        {"name": "表达组织能力", "score": 1},
        {"name": "问答一致性", "score": 0},
        {"name": "事实信息量", "score": 4},
        {"name": "追问深度", "score": 4},
    ],
}


@pytest.mark.parametrize(("count", "expected"), [(0, 0), (1, 1), (4, 2), (7, 3), (9, 4)])
def test_consistency_cutoffs(count, expected):
    pairs = [pair()] * count + [pair("答非所问")] * (10 - count)
    result = build_evaluation(pairs, REPORT, 800)
    assert result["dimensions"][0]["score"] == expected
    assert not result["insufficient"]


def test_derived_dimensions_replace_model_estimates_and_preserve_turns():
    # 正面回应率 2.5/4；事实均值 (4+2+2+2)/4=2.5，必须四舍五入至 3。
    pairs = [pair("部分切题", "data"), pair("回避"), pair(), pair()]
    result = build_evaluation(pairs, REPORT, 800, mode="demo", notes=["说话人需核对"])
    assert result["mode"] == "demo"
    assert result["notes"] == ["说话人需核对"]
    assert result["rule_version"] == "v1.1"
    assert result["qa_pairs"] == pairs
    dims = result["dimensions"]
    assert [d["score"] for d in dims] == [2, 3, 3, 1]
    assert [d["derived"] for d in dims] == [True, True, False, False]
    assert "62.5%" in dims[0]["reason"]
    assert "2.50" in dims[1]["reason"]
    assert dims[2]["evidence"] == "按订单号去重后对账"
    assert result["total_score"] == round((35 * 2 + 35 * 3 + 15 * 3 + 15) / 4, 1)


def test_exclude_no_response_and_renormalize_only_available_weights():
    pairs = [pair("未作答", "data"), pair(), pair()]
    result = build_evaluation(pairs, REPORT, 900)
    assert [d["status"] for d in result["dimensions"]] == [
        "scored",
        "insufficient",
        "scored",
        "scored",
    ]
    assert result["qa_pairs"][0]["substance"] == ""
    assert pairs[0]["substance"] == "data"
    assert result["total_score"] == round((35 * 2 + 15 * 3 + 15) / 65 * 25, 1)
    assert not result["insufficient"]
    # 素材足够时可由人工补判原本缺项的维度，原始 AI 分保留为空。
    updated = apply_manual_scores(result, [{"name": "事实信息量", "score": 0}], "核对所有回答")
    assert updated["total_score"] == 32.5
    assert updated["dimensions"][1]["ai_score"] is None
    assert updated["manual_override"]["history"][0]["changes"][0]["before_status"] == "insufficient"


@pytest.mark.parametrize(
    ("pairs", "length"),
    [
        ([pair()] * 4, 799),
        ([pair()] * 2, 800),
        ([], 900),
        ([pair()] * 4 + [pair("无效判定")], 900),
        ([pair()] * 4 + [pair("回避", "不明")], 900),
    ],
)
def test_insufficient_evidence_does_not_create_number_or_allow_override(pairs, length):
    result = build_evaluation(pairs, REPORT, length)
    assert result["total_score"] is None and result["insufficient"]
    assert result["recommendation"] == "待定"
    assert result["confidence"] == "低"
    assert result["notes"]
    with pytest.raises(AppError) as exc:
        apply_manual_scores(result, [{"name": "表达组织能力", "score": 3}], "修改")
    assert exc.value.status == 409


def test_unlabeled_group_under_twenty_percent_is_not_given_default_points():
    result = build_evaluation([pair()] * 5 + [pair("?", "?", "?")], REPORT, 800)
    assert result["qa_pairs"][-1]["verdict"] == ""
    assert result["qa_pairs"][-1]["substance"] == ""
    assert result["qa_pairs"][-1]["followup"] == ""
    assert not result["insufficient"]
    assert result["dimensions"][0]["score"] == 4
    assert result["dimensions"][1]["score"] == 2


def test_null_label_is_missing_and_does_not_count_as_none():
    pairs = [pair()] * 2 + [pair(substance=None, followup=None)]
    result = build_evaluation(pairs, REPORT, 800)
    assert result["qa_pairs"][-1]["substance"] == ""
    assert result["qa_pairs"][-1]["followup"] == ""
    assert result["dimensions"][1]["status"] == "insufficient"
    assert result["execution"]["depth_score"] is None
    assert result["insufficient"]


@pytest.mark.parametrize(
    ("labels", "level", "depth", "deep"),
    [
        (["none"] * 4, "偏浅", 0, 0),
        (["none", "surface", "deep", "none"], "一般", 1.5, 1),
        (["deep", "deep", "surface", "surface"], "充分", 3, 2),
        (["deep", "deep", "", ""], "未知", None, 2),
    ],
)
def test_interviewer_followup_never_changes_candidate_score(labels, level, depth, deep):
    result = build_evaluation([pair(followup=x) for x in labels], REPORT, 900)
    assert result["total_score"] == 67.5
    stats = result["execution"]
    assert stats["depth_level"] == level and stats["depth_score"] == depth
    assert stats["deep_count"] == deep
    assert stats["followup_count"] == deep + labels.count("surface")
    assert stats["followup_rate"] == stats["followup_count"] / 4


@pytest.mark.parametrize(
    "dims",
    [
        "无效",
        [None],
        [{"name": "逻辑条理性", "score": False}],
        [{"name": "逻辑条理性", "score": 2.5}],
        [{"name": "逻辑条理性", "score": 5}],
        [{"name": "逻辑条理性", "score": 1}] * 2,
    ],
)
def test_reject_invalid_model_scores(dims):
    with pytest.raises(AppError) as exc:
        build_evaluation([pair()] * 3, {"dimensions": dims}, 1000)
    assert exc.value.status == 502


def test_manual_changes_keep_initial_and_previous_scores():
    original = build_evaluation([pair()] * 3, REPORT, 888)
    snapshot = deepcopy(original)
    first = apply_manual_scores(
        original, [{"name": "问答一致性", "score": 2}], "  核对第2题  ", "u1", "待定"
    )
    second = apply_manual_scores(
        first, [{"name": "问答一致性", "score": 0}], "重新核对逐字稿", "u2"
    )
    assert original == snapshot
    assert first["total_score"] == 50 and first["manual_override"]["count"] == 1
    assert second["total_score"] == 32.5 and second["recommendation"] == "待定"
    assert second["dimensions"][0]["manual"] and second["dimensions"][0]["ai_score"] == 4
    manual = second["manual_override"]
    assert manual["count"] == 2 and manual["original_total_score"] == 67.5
    a, b = manual["history"]
    assert a["note"] == "核对第2题" and a["operator"] == "u1"
    assert datetime.fromisoformat(a["at"]).tzinfo == UTC
    assert a["recommendation"] == {"from": "推荐", "to": "待定"}
    assert a["total_after"] == b["total_before"] == 50
    assert b["changes"][0] == {
        "name": "问答一致性",
        "ai_score": 4,
        "before_score": 2,
        "manual_score": 0,
        "before_status": "scored",
    }
    assert apply_manual_scores(second, [{"name": "问答一致性", "score": 0}], "相同分数") == second
    revised = apply_manual_scores(second, [], "补充意见", recommendation="不推荐")
    assert revised["total_score"] == 32.5 and revised["manual_override"]["count"] == 3


@pytest.mark.parametrize(
    ("updates", "note", "decision"),
    [
        ([], "  ", None),
        ([], "x" * 501, None),
        ([], "x", "随便"),
        ([{"name": "追问深度", "score": 2}], "x", None),
        ([{"name": "问答一致性", "score": 3}] * 2, "x", None),
        ([{"name": "逻辑条理性", "score": True}], "x", None),
        ([{"name": "逻辑条理性", "score": 1.5}], "x", None),
        ([{"name": "逻辑条理性", "score": -1}], "x", None),
        ([{"name": "逻辑条理性", "score": 5}], "x", None),
    ],
)
def test_manual_input_rejected_as_a_unit(updates, note, decision):
    result = build_evaluation([pair()] * 3, REPORT, 850)
    with pytest.raises(AppError) as exc:
        apply_manual_scores(result, updates, note, recommendation=decision)
    assert exc.value.status == 422
    assert result["manual_override"] is None
