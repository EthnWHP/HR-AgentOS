import json

import pytest

from app.core.errors import AppError
from app.services.criteria import check_criteria, inspect_criteria


@pytest.mark.parametrize(
    "body",
    [
        "总分 100\n技能 40%\n经验 30%\n教育 15%\n项目 15%",
        "总分 100 技能40% 经验30% 学历15% 项目15%",
        "100分制\n技能40%\n经验30%\n学历15%\n项目15%",
        (
            "总分100 分。\n## 技能\n- 权重：40%\n## 经验\n- 权重：30%\n"
            "## 教育\n- 权重：15%\n## 项目\n- 权重：15%"
        ),
        (
            "总分 100\n- 技能（40分）\n  - 熟练 35 分\n  - 基本 15 分\n"
            "- 经验（30分）\n- 教育（15分）\n- 项目（15分）"
        ),
        "满分为 100 分，技能 40%，经验 30%，教育 15%，项目 15%",
        "总分：100分\n1. 技能（40分）\n2. 经验（30分）\n3. 教育（15分）\n4. 项目（15分）",
        "总分100；技能 权重40；经验 权重30；教育 权重15；项目 权重15",
        (
            "# 评分标准（总分 100）\n## 一、技能（40 分）\n- 案例 20 分\n- 证书 10 分\n"
            "## 二、经验（30 分）\n## 三、教育（15 分）\n## 四、项目（15 分）\n"
            "# 评分汇总\n- 满分 100 分，按以上维度累加。"
        ),
        (
            "总分为 100\n一、技能（40分）\n- 熟练 40 分\n- 了解 10 分\n"
            "二、经验（30分）\n三、教育（15分）\n四、项目（15分）"
        ),
        (
            "| 维度 | 权重 |\n| --- | --- |\n| 技能 | 40 |\n| 经验 | 30 |\n"
            "| 教育 | 15 |\n| 项目 | 15 |\n| 合计 | 100 |"
        ),
        '{"unrelated": true}\n总分100，技能40％、经验30％、教育15％、项目15％',
    ],
)
def test_count_independent_dimensions(body):
    assert check_criteria(body) == {
        "detected_total": 100,
        "detected_dimensions": 4,
        "method": "heuristic",
    }


@pytest.mark.parametrize(
    "rubric",
    [
        {"total_score": 100, "dimensions": [{"weight": x} for x in [40, 30, 15, 15]]},
        {"总分": "100 分", "维度": {"技能": "40%", "经验": "30%", "教育": 15, "项目": 15}},
        {"data": {"total": 100, "weights": [40, 30, 15, 15]}},
    ],
)
def test_extract_fragment_even_with_surrounding_text(rubric):
    body = '说明 {"broken"\n```json\n' + json.dumps(rubric) + "\n```\n以上为评分标准"
    assert check_criteria(body) == {
        "detected_total": 100,
        "detected_dimensions": 4,
        "method": "structured",
    }


@pytest.mark.parametrize(
    ("body", "total", "count"),
    [
        ("总分80分\n技能40%\n经验30%\n教育10%", 80, 3),
        ("技能40%\n经验30%\n教育15%\n项目15%", None, 4),
        ("总分 100\n技能 40%\n经验 30%\n教育 15%\n教育 15%", 100, 3),
        ("总分100\n技能40分\n经验30分\n教育15分\n项目0分", 100, 3),
        ("总分100.1分\n技能40分\n经验30分\n教育15分\n项目15分", 100.1, 4),
        ("总分100\n## 技能（40分）\n- 熟练30分\n- 了解10分\n- 证书5分", 100, 1),
        ('{"total":100, "dimensions":[20,30,50,{"weight":null},{"name":"证书"}]}', 100, 3),
        (
            '总分100：\n技能40%\n经验30%\n教育15%\n项目15%\n{"total":80, "weights":[40,30,10]}',
            80,
            3,
        ),
    ],
)
def test_reject_invalid_content_with_detected_counts(body, total, count):
    with pytest.raises(AppError) as exc:
        check_criteria(body)
    assert exc.value.code == "CONTENT_BELOW_THRESHOLD"
    assert exc.value.details == inspect_criteria(body)
    assert exc.value.details["detected_total"] == total
    assert exc.value.details["detected_dimensions"] == count
