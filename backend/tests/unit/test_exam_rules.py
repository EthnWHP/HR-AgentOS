"""合成题库覆盖试卷校验、配置分值、六段题块、客观题与阅卷输出边界。"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.exam import ExamConfig, PaperIn, QuestionIn, SubmitIn
from app.services.exam_rules import allocate_scores, choice_score, parse_grade, parse_questions

TYPES = ["single_choice", "multiple_choice", "true_false", "short_answer"]
CONFIG = {"question_types": TYPES, "question_count": 10, "total_score": 100}
MULTIPLE = {
    "question_type": "multiple_choice",
    "question_text": "哪些材料必须提交？",
    "options": ["工作总结", "体检报告", "目标完成清单", "考勤记录"],
    "correct_answer": "AC",
    "score": 6,
}


def test_original_weighted_order_including_last_questions():
    counts = {"single_choice": 5, "multiple_choice": 3, "short_answer": 2}
    config = ExamConfig(
        question_types=list(counts), question_count=10, total_score=100, question_counts=counts
    )
    # 权重合计29，基础分单位3，余13分每题先补一分，最后两道简答和最后一道多选各补一分。
    assert allocate_scores(config) == {
        "single_choice": [7, 7, 7, 7, 7],
        "multiple_choice": [10, 10, 11],
        "short_answer": [17, 17],
    }


def test_even_counts_and_remainders():
    for count in (4, 10, 23, 100):
        for total in (count, count + 1, 237, 10000):
            config = ExamConfig(question_types=TYPES, question_count=count, total_score=total)
            scores = allocate_scores(config)
            points = [v for values in scores.values() for v in values]
            assert len(points) == count and min(points) >= 1 and sum(points) == total
            assert len(scores[TYPES[0]]) - len(scores[TYPES[-1]]) in (0, 1)
    one_each = ExamConfig(question_types=TYPES, question_count=4, total_score=15)
    assert allocate_scores(one_each) == {
        "single_choice": [2],
        "multiple_choice": [4],
        "true_false": [3],
        "short_answer": [6],
    }


@pytest.mark.parametrize(
    "change",
    [
        {"question_count": 3},
        {"question_count": "10"},
        {"question_count": 101},
        {"total_score": 9},
        {"total_score": 10001},
        {"total_score": True},
        {"question_types": []},
        {"question_types": ["essay"]},
        {"question_types": ["short_answer"] * 2},
        {"question_counts": {kind: 1 for kind in TYPES}},
        {"question_counts": {"short_answer": 10}},
        {"question_counts": {"single_choice": 0}},
        {"duration_minutes": 12},
        {"document_ids": [uuid4()] * 2},
        {"document_ids": [uuid4() for _ in range(11)]},
        {"extra": "x" * 2001},
    ],
)
def test_invalid_config(change):
    with pytest.raises(ValidationError):
        ExamConfig(**(CONFIG | change))


def test_seven_valid_three_invalid_partial_paper():
    source = """***单选|single_choice|A.人事；B.主管|b|1.50|从文档
        ***多选|多选题|Ａ．甲;Ｂ．乙;Ｃ．丙|丙；甲|2|选项原文
        ***判断|判断题||否|3|说明
        ***简答|主观题||总结|4|说明
        ***单选|单项选择题|总监;经理|总监|5|说明
        ***判断|true_false||TRUE|6|说明
        ***多选|multiple|A、一个;B、两个;C、三个|Ａ，ｃ|7|
        ***缺段|单选题|甲;乙|A|1
        ***错选|多选|甲;乙|AC|2|说明
        ***非法|简答||甲|-1|说明"""
    questions, failed = parse_questions(source)
    assert (len(questions), failed) == (7, 3)
    assert [q.correct_answer for q in questions] == ["B", "AC", "错误", "总结", "A", "正确", "AC"]
    assert [q.question_type for q in questions[:4]] == TYPES
    assert questions[0].options == ["人事", "主管"]
    partial = PaperIn(title="培训考试", subject="制度", config=CONFIG, questions=questions)
    assert sum(q.score for q in partial.questions) == 28.5
    assert partial.config.total_score == 100
    with pytest.raises(ValidationError):
        PaperIn(**partial.model_dump(), duration_minutes=60)


@pytest.mark.parametrize(
    "block",
    [
        "|判断||正确|1|说明",
        "题目|填空题||甲|1|说明",
        "题目|主观题||甲|0|说明",
        "题目|主观题||甲|NaN|说明",
        "题目|简答题||甲|1|多|段",
        "题目|单选|甲;乙|AB|2|说明",
        "题目|单选|甲;乙|不存在|1|说明",
        "题目|单选|A.甲;C.乙|A|1|说明",
        "题目|单选|" + ";".join(f"选项{i}" for i in range(27)) + "|A|1|说明",
        "题目|单选|甲;甲|A|1|说明",
        "题目|多选|甲;;丙|AC|1|说明",
        "题目|多选|甲|A|1|说明",
        "题目|多选|甲;乙||1|说明",
        "```text\n***题目|判断||正确|1|说明\n```",
    ],
)
def test_malformed_block_is_counted(block):
    assert parse_questions(block) == ([], 1)


@pytest.mark.parametrize(
    ("answer", "points"),
    [
        ("AC", 6),
        ("a, c", 6),
        ("C、A", 6),
        ("Ａ；Ｃ", 6),
        ("C and A", 6),
        ('["a","C"]', 6),
        ('["A",42]', 0),
        ('["C",', 0),
        ("AAND", 0),
        ("A,", 0),
        (["c", "a"], 6),
        (["C", "C"], 3),
        ("C", 3),
        ("AB", 0),
        ("A;Z", 0),
        ("A1", 0),
        ([], 0),
        ("", 0),
        (["C", "非法"], 0),
    ],
)
def test_multiple_choice(answer, points):
    assert choice_score(QuestionIn(**MULTIPLE), answer) == points


def test_single_and_true_false_are_separate():
    single = QuestionIn(**(MULTIPLE | {"question_type": "single_choice", "correct_answer": "C"}))
    assert choice_score(single, "c") == 6
    assert choice_score(single, "AC") == 0
    tf = QuestionIn(question_type="true_false", question_text="判断", correct_answer="对", score=6)
    with pytest.raises(ValueError, match="阅卷分支"):
        choice_score(tf, "正确")
    assert parse_grade("3", tf.score) == (3, None)


@pytest.mark.parametrize(
    "change",
    [
        {"options": []},
        {"options": ["甲", "  "]},
        {"correct_answer": "未知"},
        {"question_type": "single_choice"},
        {"question_type": "true_false", "options": [], "correct_answer": "也许"},
        {"question_type": "short_answer"},
        {"score": True},
        {"score": float("inf")},
        {"score": 0},
    ],
)
def test_invalid_question(change):
    with pytest.raises(ValidationError):
        QuestionIn(**(MULTIPLE | change))


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", 0), ("+2.25", 2.25), (" .5\n", 0.5), ("-1", 0), ("7.1", 6), (" 6 ", 6)],
)
def test_grade_bounded(value, expected):
    assert parse_grade(value, 6) == (expected, None)


@pytest.mark.parametrize(
    "value", ["6/10", "3,4", "3 4", "4分", "得分：5", "NaN", "Infinity", "2e1", "6，合格"]
)
def test_grade_must_be_one_plain_number(value):
    assert parse_grade(value, 6) == (0, "invalid_output")
    assert parse_grade(" \n", 6) == (0, "empty_output")


def test_submission_forbids_duplicate_questions_or_untrusted_score():
    row = {"question_id": uuid4(), "answer": ["A", "C"]}
    data = {"student_name": " 小李 ", "department": " 人事 ", "answers": [row]}
    parsed = SubmitIn(**data)
    assert (parsed.student_name, parsed.department) == ("小李", "人事")
    assert SubmitIn(**(data | {"answers": []})).answers == []
    for extra in [
        {"answers": [row, row]},
        {"answers": [dict(row, score=6)]},
        {"answers": [dict(row, answer={"value": 1})]},
        {"answers": [dict(row, correct_answer="C")]},
        {"student_name": "  "},
        {"department": "x\x00y"},
        {"remaining": 30},
    ]:
        with pytest.raises(ValidationError):
            SubmitIn(**(data | extra))
