"""M09 可由客户端提交的配置、试卷和作答。时限、归属与成绩均由服务端决定。"""

import json
import re
import unicodedata
from string import ascii_uppercase
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

QuestionType = Literal["single_choice", "multiple_choice", "true_false", "short_answer"]
Count = Annotated[int, Field(strict=True, ge=1, le=100)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$")]
Option = Annotated[str, StringConstraints(min_length=1, max_length=1000, pattern=r"^[^\x00]+$")]
AnswerText = Annotated[str, StringConstraints(max_length=5000, pattern=r"^[^\x00]*$")]


class ExamConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    document_ids: list[UUID] = Field(default_factory=list, max_length=10)
    question_types: list[QuestionType] = Field(min_length=1, max_length=4)
    question_count: Count
    total_score: int = Field(strict=True, ge=1, le=10000)
    question_counts: dict[QuestionType, Count] | None = None
    extra: str = Field(default="", max_length=2000, pattern=r"^[^\x00]*$")

    @model_validator(mode="after")
    def validate_config(self):
        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("材料文档不能重复")
        kinds = set(self.question_types)
        if len(kinds) != len(self.question_types):
            raise ValueError("题型不能重复")
        if not len(kinds) <= self.question_count <= self.total_score:
            raise ValueError("每种题型至少一题，配置分值每题至少一分")
        counts = self.question_counts
        if counts is not None and (
            set(counts) != kinds or sum(counts.values()) != self.question_count
        ):
            raise ValueError("各题型的数量须与已选题型和总题数一致")
        return self


def choice_letters(answer: str | list[str], option_count: int) -> str:
    """选择题的唯一内部表示为排序后的字母集合。非法字符使整个作答无效。"""
    parts = [answer] if isinstance(answer, str) else answer
    # 部分历史题库把列表序列化进了字符串字段。只解一层 JSON 字符串数组。
    if isinstance(answer, str) and answer.strip().startswith("["):
        try:
            parts = json.loads(answer)
        except (ValueError, RecursionError):
            return ""
    valid = set(ascii_uppercase[:option_count])
    letters = set()
    for raw in parts:
        if not isinstance(raw, str):
            return ""
        text = unicodedata.normalize("NFKC", raw).upper()
        for token in re.split(r"\bAND\b|[,、;/|+&和及]", text):
            compact = "".join(token.split())
            if not compact or not set(compact) <= valid:
                return ""
            letters.update(compact)
    return "".join(sorted(letters))


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question_type: QuestionType
    question_text: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]+$")
    options: list[Option] = Field(default_factory=list, max_length=26)
    correct_answer: AnswerText = Field(min_length=1)
    score: float = Field(strict=True, gt=0, le=10000, allow_inf_nan=False)
    explanation: AnswerText = ""

    @model_validator(mode="after")
    def validate_key(self):
        if self.question_type in ("single_choice", "multiple_choice"):
            if len(self.options) < 2 or len(set(self.options)) != len(self.options):
                raise ValueError("选择题至少需要两个互不重复的选项")
            key = choice_letters(self.correct_answer, len(self.options))
            if not key or (self.question_type == "single_choice" and len(key) != 1):
                raise ValueError("选择题标准答案无效")
            self.correct_answer = key
        elif self.options:
            raise ValueError("判断题和简答题不接受选择题选项")
        elif self.question_type == "true_false":
            key = self.correct_answer.lower()
            if key in {"正确", "对", "是", "真", "true", "√", "✓"}:
                self.correct_answer = "正确"
            elif key in {"错误", "错", "否", "假", "false", "×", "✗"}:
                self.correct_answer = "错误"
            else:
                raise ValueError("判断题标准答案应为正确或错误")
        return self


class PaperIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")
    subject: Name
    config: ExamConfig
    # 已解析或手工修订的题目才是卷面依据，不按生成配置强制补题。
    questions: list[QuestionIn] = Field(min_length=1, max_length=100)


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question_id: UUID
    answer: AnswerText | Annotated[list[AnswerText], Field(max_length=26)]


class SubmitIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    student_name: Name
    department: Name
    answers: list[AnswerIn] = Field(max_length=100)

    @model_validator(mode="after")
    def distinct_questions(self):
        if len({row.question_id for row in self.answers}) != len(self.answers):
            raise ValueError("同一道题不能重复作答")
        return self
