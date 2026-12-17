import pytest

from app.services.interview_dialogue import Turn, pair_turns, parse_turns, resolve_candidate


def test_merge_following_lines_and_pair_two_interviewers_with_unanswered_tail():
    transcript = """# 面试逐字稿
会议主题：数据分析师面试
林清禾：大家好。
面试官甲：请介绍这个项目。
面试官乙：你负责的部分是什么？
林清禾：我做了两件事。
第一步统一数据口径。

林清禾：第二步做 SQL 回归检查。
[笑声]
面试官甲：如何核验结果？"""
    turns = parse_turns(transcript)
    assert resolve_candidate(turns, "林 清禾") == "林清禾"
    assert pair_turns(turns, "林清禾") == [
        {
            "index": 1,
            "question": "请介绍这个项目。\n你负责的部分是什么？",
            "answer": "我做了两件事。\n第一步统一数据口径。\n第二步做 SQL 回归检查。",
            "question_turns": [2, 3],
            "answer_turns": [4],
            "answer_speaker": "林清禾",
        },
        {
            "index": 2,
            "question": "如何核验结果？",
            "answer": "",
            "question_turns": [5],
            "answer_turns": [],
            "answer_speaker": "",
        },
    ]


def test_tencent_speaker_date_and_time_formats():
    transcript = """Jeff 2026-11-09 21:01:42
为什么延迟？
小夏（00:01:00）：接口超时。
原因：缺一个索引。
小夏 00:01:03
已修复。
[00:01:10] Jeff: 怎么定位的？
小夏(00:01:24):
我查了执行计划。"""
    turns = parse_turns(transcript)
    assert turns == [
        Turn(1, "Jeff", "为什么延迟？"),
        Turn(2, "小夏", "接口超时。\n原因：缺一个索引。\n已修复。"),
        Turn(3, "Jeff", "怎么定位的？"),
        Turn(4, "小夏", "我查了执行计划。"),
    ]


@pytest.mark.parametrize(
    "question,answer",
    [
        ("面试官", "候选人"),
        ("HR", "应聘者"),
        ("问", "答"),
        ("Q", "A"),
        ("Question", "Answer"),
        ("Interviewer", "Candidate"),
        ("考官", "候选人（小夏）"),
    ],
)
def test_explicit_role_prevents_body_fields_becoming_new_speakers(question, answer):
    transcript = f"- **{question}：** 如何校验？\n**{answer}**：人工抽查。\n结果：全部通过。"
    turns = parse_turns(transcript)
    assert resolve_candidate(turns, "") == answer
    assert turns == [
        Turn(1, question, "如何校验？"),
        Turn(2, answer, "人工抽查。\n结果：全部通过。"),
    ]


def test_unknown_asr_speakers_require_explicit_selection():
    turns = parse_turns("[00:01] [说话人0] 如何验证？\n【说话人1】两边核对。")
    assert resolve_candidate(turns, "李明") is None
    assert pair_turns(turns, "李明") == []
    assert pair_turns(turns, "") == []
    assert pair_turns(turns, "说话人1")[0]["answer"] == "两边核对。"


def test_spelling_variations_do_not_split_one_person_into_two_roles():
    turns = parse_turns("Q: Why?\nA: 缺一个索引。\nq: How?\na: 查执行计划。")
    assert resolve_candidate(turns, "") == "A"
    pairs = pair_turns(turns, "A")
    assert [pair["answer"] for pair in pairs] == ["缺一个索引。", "查执行计划。"]


def test_candidate_name_or_alias_must_be_unique():
    turns = parse_turns("HR：你好。\n小李-王芳：你好。")
    assert resolve_candidate(turns, "王芳") == "小李-王芳"
    assert resolve_candidate(turns + [Turn(3, "王芳1", "您好")], "王芳") is None
    assert resolve_candidate(parse_turns("候选人1：我。\n候选人2：我。"), "") is None
    assert resolve_candidate(parse_turns("张明：我。\n张鸣：我。"), "张铭") is None


def test_untagged_text_or_monologue_produces_no_synthetic_pairs():
    assert parse_turns("会议号：1234\n2026-12-15 17:00:00\n这是一段缺少发言人标记的文本。") == []
    assert pair_turns(parse_turns("候选人：只有开场自述。"), "候选人") == []
