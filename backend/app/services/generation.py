"""需求解析、岗位描述、评分标准三个动作均不写库。"""

import json
from collections.abc import AsyncGenerator

from pydantic import BaseModel

from app.adapters import dify_demo
from app.adapters.dify import DifyClient
from app.core.config import settings
from app.core.errors import AppError

MAX_CONTENT = 50_000
FIELDS = ("job_title", "location", "salary", "experience", "education")


class ParsedRequirements(BaseModel):
    job_title: str
    location: str
    salary: str
    experience: str
    education: str
    empty_fields: list[str]


def _reject_constant(value: str) -> None:
    # json.loads 默认接受 NaN、Infinity，严格 JSON 不接受这两类值。
    raise ValueError(value)


def parse_fields(answer: str) -> ParsedRequirements:
    try:
        data = json.loads(answer.strip(), parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or not data.keys() >= set(FIELDS):
        raise AppError(422, "PARSE_INCOMPLETE", "需求解析不完整，请重试或手工填写")
    values = {key: data[key].strip() if isinstance(data[key], str) else "" for key in FIELDS}
    return ParsedRequirements(**values, empty_fields=[k for k, v in values.items() if not v])


async def parse_requirements(text: str) -> ParsedRequirements:
    if settings.dify_mode == "demo":
        return parse_fields(dify_demo.parse(text))

    query = (
        "请从岗位需求中提取字段，仅输出一个 JSON 对象。"
        "键名依次为 job_title（岗位名称）、location（地点）、salary（薪资）、"
        "experience（工作经验）、education（学历）。值为字符串，未提及的留空，"
        "不得省略键，不要添加说明或 Markdown 围栏。\n岗位需求：\n" + text
    )
    # 解析和生成 JD 同属 type=1，解析只接受整份 JSON，不尝试从原文猜测缺键。
    answers = [item async for item in DifyClient().generate(1, query, stream=False)]
    return parse_fields("".join(answers))


def generate_jd(text: str) -> AsyncGenerator[str, None]:
    if settings.dify_mode == "demo":
        return dify_demo.stream(dify_demo.job_description(text))
    query = (
        "请根据以下要求生成职位描述，保留岗位名称，列出岗位职责和任职要求。"
        "若其他要求与表单字段冲突，优先采用表单中的值。\n" + text
    )
    return DifyClient().generate(1, query)


def generate_criteria(content: str, extra: str) -> AsyncGenerator[str, None]:
    if settings.dify_mode == "demo":
        return dify_demo.stream(dify_demo.criteria(content, extra))
    query = (
        "请为以下 JD 编写简历评分标准，明确写出总分 100 分，至少包含四个维度。"
        "默认技能 40%、工作经验 30%、教育 15%、项目 15%。"
        "每个维度独立列出名称、权重、可核实的评分细则及分数区间。"
        f"\nJD 正文：\n{content}"
    )
    if extra:
        query += f"\n补充要求：\n{extra}"
    return DifyClient().generate(2, query)
