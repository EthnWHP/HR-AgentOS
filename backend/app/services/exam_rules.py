"""培训考试的确定性规则。解析与评分都不访问数据库或模型。"""

import re
from string import ascii_uppercase
from unicodedata import normalize

from app.schemas.exam import ExamConfig, QuestionIn, QuestionType, choice_letters

# 从末题开始补余分，顺序为简答、多选、判断、单选。判断与单选同权。
WEIGHTS = {"single_choice": 2, "true_false": 2, "multiple_choice": 3, "short_answer": 5}
ALIASES: dict[QuestionType, tuple[str, ...]] = {
    "single_choice": ("单选", "单选题", "单项选择题", "single"),
    "multiple_choice": ("多选", "多选题", "多项选择题", "multiple"),
    "true_false": ("判断", "判断题", "是非题", "true/false"),
    "short_answer": (
        "简答",
        "简答题",
        "主观",
        "主观题",
        "简答-主观",
        "简答-主观题",
        "short",
        "essay",
    ),
}
KINDS = {alias: kind for kind, names in ALIASES.items() for alias in (kind, *names)}
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")
LABEL = re.compile(r"^([a-zA-ZＡ-Ｚａ-ｚ])[.．、:：)）]\s*")


def allocate_scores(config: ExamConfig) -> dict[str, list[int]]:
    counts = config.question_counts
    if counts is None:
        # 未按题型指定数量时按选择顺序均分，多出的题放在前面的题型。
        count, extra = divmod(config.question_count, len(config.question_types))
        counts = {kind: count + (i < extra) for i, kind in enumerate(config.question_types)}
    weighted = sum(WEIGHTS[kind] * count for kind, count in counts.items())
    unit, remainder = divmod(config.total_score, weighted)
    # 整轮每题都补一分，仅最后一个不足整轮的余数需要从尾向前分配。
    rounds, extra = divmod(remainder, config.question_count)
    scores = {kind: [unit * WEIGHTS[kind] + rounds] * count for kind, count in counts.items()}
    for kind in reversed(WEIGHTS):
        points = scores.get(kind, [])
        top_up = min(extra, len(points))
        for index in range(1, top_up + 1):
            points[-index] += 1
        extra -= top_up
    return scores


def _options(text: str) -> list[str]:
    options = []
    for index, value in enumerate(re.split("[;；]", text.rstrip(";；"))):
        if index >= len(ascii_uppercase):
            raise ValueError("选项数量过多")
        value = value.strip()
        if label := LABEL.match(value):
            if normalize("NFKC", label[1]).upper() != ascii_uppercase[index]:
                raise ValueError("选项编号与顺序不符")
            value = value[label.end() :]
        options.append(value)
    return options


def _answer_key(text: str, options: list[str]) -> str:
    # 模型也可能直接返回选项原文。只接受完全匹配，避免猜测。
    if key := choice_letters(text, len(options)):
        return key
    if text in options:
        return ascii_uppercase[options.index(text)]
    return "".join(
        ascii_uppercase[options.index(part.strip())] for part in re.split("[;；,，、]", text)
    )


def parse_questions(text: str) -> tuple[list[QuestionIn], int]:
    """每道题恰好六段。单块错误只计数，不覆盖其他可用题目。"""
    blocks = [part.strip() for part in text.split("***") if part.strip()]
    if text.strip().startswith("```") or text.strip().endswith("```"):
        return [], sum(not b.startswith("```") for b in blocks) or 1
    questions = []
    for block in blocks:
        try:
            stem, raw_type, raw_options, key, score, explanation = (
                part.strip() for part in block.split("|")
            )
            kind = KINDS.get(raw_type.lower())
            if kind is None or not NUMBER.fullmatch(score):
                continue
            options = []
            if kind in ("single_choice", "multiple_choice"):
                options = _options(raw_options)
                key = _answer_key(key, options)
            questions.append(
                QuestionIn(
                    question_type=kind,
                    question_text=stem,
                    options=options,
                    correct_answer=key,
                    score=float(score),
                    explanation=explanation,
                )
            )
        except ValueError:
            continue
    return questions, len(blocks) - len(questions)


def choice_score(q: QuestionIn, answer: str | list[str]) -> float:
    """标准答案在 QuestionIn 已校验。错误、无效、空答案均不得部分分。"""
    if q.question_type not in ("single_choice", "multiple_choice"):
        raise ValueError("该题必须通过阅卷分支评分")
    letters = choice_letters(answer, len(q.options))
    if letters == q.correct_answer:
        return q.score
    if q.question_type == "multiple_choice" and letters and set(letters) < set(q.correct_answer):
        return q.score / 2
    return 0.0


def parse_grade(text: str, full: float) -> tuple[float, str | None]:
    """只接受整串单个十进制数。超界截断，空白和非法输出分别留痕。"""
    value = text.strip()
    if not value:
        return 0.0, "empty_output"
    if not NUMBER.fullmatch(value):
        return 0.0, "invalid_output"
    return min(full, max(0.0, float(value))), None
