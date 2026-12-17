"""简历评分与面试方案。模型调用及结果校验均不写库。"""

import json
import math
import re
import unicodedata
from collections.abc import AsyncGenerator

from app.adapters import dify_demo
from app.adapters.dify import DifyClient
from app.core.config import settings
from app.core.errors import AppError

DEFAULT_CRITERIA = """通用评分标准（总分 100 分）
1. 学历匹配度（20 分）：核实与岗位相关的教育和专业学习经历。
2. 工作经验匹配度（25 分）：核实相关工作年限、职责范围与实际贡献。
3. 技能匹配度（25 分）：核实岗位所需技能的实际应用和熟练程度。
4. 项目经验匹配度（20 分）：核实具体任务、个人角色与交付结果。
5. 综合素质（10 分）：仅根据简历中可核实的团队协作及问题解决案例评分。
逐项给出得分、满分和可核查的理由。缺少证据请标明待核实，不按年龄、性别等无关信息评分。"""


def _field(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError
    number = float(value)
    if not math.isfinite(number):
        raise ValueError
    return number


def _work_years(data: dict) -> float | None:
    for key in ("workYears", "work_years", "work_experience", "工作年限", "工作经验"):
        value = data.get(key)
        match = re.fullmatch(r"\s*(\d{1,3}(?:\.\d+)?)\s*年?\s*", str(value))
        if match:
            return float(match[1])
    return None


def parse_evaluation(answer: str) -> dict:
    """只接受一份 JSON。允许模型输出包含推理前缀、代码围栏和字段别名。"""
    try:
        text = re.sub(
            r"^<think\s*>.*?</think\s*>", "", answer.strip(), flags=re.IGNORECASE | re.DOTALL
        )
        text = text.strip()
        if text.startswith("```") and text.endswith("```"):
            text = re.sub(r"^```(?:json)?", "", text[:-3], flags=re.IGNORECASE)
        data = json.loads(text)
        if not isinstance(data, dict):
            raise TypeError
        # PG text/JSONB 不能保存 NUL。拒绝非法代理字符，不让异常进入提交阶段。
        decoded = json.dumps(data, ensure_ascii=False)
        if r"\u0000" in decoded:
            raise ValueError
        decoded.encode()
        model_score = _number(data.get("total_score"))
        rows = data.get("evaluation_metrics")
        if not isinstance(rows, list) or not rows:
            raise ValueError
        metrics = []
        for row in rows:
            if not isinstance(row, dict):
                raise TypeError
            name = _field(row, "name", "评价指标", "维度", "dimension")
            maximum = _number(row.get("max", 100))
            if not name or maximum < 0:
                raise ValueError
            metrics.append(
                {
                    "name": name[:200],
                    "score": _number(row.get("score", 0)),
                    "max": maximum,
                    "reason": _field(row, "reason", "理由"),
                }
            )
        # 以各项满分之和为分母。总分可能受淘汰项影响，不能用各分项相加覆盖模型给出的 0。
        scale = math.fsum(row["max"] for row in metrics)
        total = model_score
        if scale > 0 and abs(scale - 100) > 0.01 and total > 0:
            total = total * 100 / scale
        return {
            "candidate_name": _field(data, "name", "姓名")[:200],
            "candidate_position": _field(data, "position", "应聘岗位")[:200],
            "education": _field(data, "education", "education_level", "学历", "教育水平")[:200],
            "school": _field(data, "school", "毕业院校", "院校", "学校")[:200],
            "work_years": _work_years(data),
            "metrics": metrics,
            "model_score": model_score,
            "total_score": max(0.0, min(100.0, round(total, 1))),
        }
    except (ValueError, TypeError, RecursionError, OverflowError):
        # 不向浏览器或日志暴露简历、模型回复和原始解析异常。
        raise AppError(502, "EVALUATION_INVALID", "评分服务返回的结果不完整，请重新评分") from None


async def evaluate_resume(resume_text: str, job_title: str, criteria_content: str) -> dict:
    if settings.dify_mode == "demo":
        return parse_evaluation(_demo_evaluation(resume_text, criteria_content))
    chunks = DifyClient().generate(
        3, criteria_content, stream=False, inputs={"jianli": resume_text, "jobName": job_title}
    )
    return parse_evaluation("".join([part async for part in chunks]))


def generate_plan(resume_text: str, jd_content: str) -> AsyncGenerator[str, None]:
    if settings.dify_mode == "demo":
        return dify_demo.stream(_demo_plan(jd_content))
    return DifyClient().generate(
        4, "请根据简历和 JD 生成面试方案", inputs={"jianli": resume_text, "jd": jd_content}
    )


def _structured_count(content: str) -> int | None:
    """识别正文中的独立 JSON 片段。若同时给出列表和声明的数量，以列表为准。"""
    decoder = json.JSONDecoder()
    declared = None
    for start in re.finditer(r'{(?=\s*")', content):
        try:
            obj, _ = decoder.raw_decode(content, start.start())
        except (ValueError, RecursionError):
            continue
        for key in ("questions", "interview_questions", "面试题", "面试问题", "题目", "问题"):
            items = obj.get(key)
            if isinstance(items, list):
                return sum(
                    bool(item.strip())
                    if isinstance(item, str)
                    else isinstance(item, dict)
                    and bool(_field(item, "question", "text", "content", "title", "题目", "问题"))
                    for item in items
                )
        for key in ("question_count", "total_questions", "题目数", "问题数量"):
            value = str(obj.get(key))
            if re.fullmatch(r"\d{1,5}", value):
                declared = int(value)
    return declared


_NUMBERED = re.compile(r"^(?:[Qq]\s*\d+|(?:第\s*)?\d+\s*题|问题\s*\d+|\d+[.)、:]|[-+*])\s*")
_NOTE = re.compile(
    r"^(?:考[察查](?:点|目的|要点)|观察点|参考答案|参考要点|评分标准|评分要点|提示|答案|"
    r"面试目标|面试时长|面试流程|待核实事项|评价方法|建议时长|时长|岗位|候选人)\s*:"
)


def _text_count(content: str) -> int:
    count = 0
    for raw in unicodedata.normalize("NFKC", content).splitlines():
        line = raw.strip().replace("**", "")
        # 带序号的小节标题和每道题下面的评分提示不算独立问题。
        if line.startswith("#") and "?" not in line:
            continue
        line = line.lstrip("# ")
        label = _NUMBERED.match(line)
        body = line[label.end() :].lstrip(":、. ") if label else line
        if not body or body.endswith(":") or _NOTE.match(body) or not re.search(r"\w", body):
            continue
        if label or "?" in body:
            count += 1
    return count


def check_plan(content: str) -> dict:
    count = _structured_count(content)
    method = "structured" if count is not None else "heuristic"
    if count is None:
        count = _text_count(content)
    stats = {"question_count": count, "method": method}
    if count < 15:
        raise AppError(
            422,
            "CONTENT_BELOW_THRESHOLD",
            f"面试方案至少需要 15 道题，当前识别到 {count} 道。请补充题目或重新生成。",
            stats,
        )
    return stats


def _demo_evaluation(resume: str, criteria: str) -> str:
    def labeled(label: str) -> str:
        match = re.search(rf"(?:^|[\n，,；;])\s*(?:{label})\s*[:：]\s*([^\n，,；;。]+)", resume)
        return match[1].strip() if match else ""

    dimensions = [("技能", 40), ("工作经验", 30), ("教育", 15), ("项目", 15)]
    if criteria == DEFAULT_CRITERIA:
        dimensions = [("学历", 20), ("工作经验", 25), ("技能", 25), ("项目", 20), ("综合素质", 10)]
    return json.dumps(
        {
            "name": labeled("姓名") or "演示候选人",
            "position": labeled("岗位|职位|应聘岗位|求职意向"),
            "education": labeled("学历|教育水平"),
            "school": labeled("学校|毕业院校"),
            "workYears": labeled("工龄|工作年限|工作经验"),
            "total_score": 80,
            "evaluation_metrics": [
                {
                    "name": name,
                    "score": maximum * 0.8,
                    "max": maximum,
                    "reason": "离线示例，分数固定，仅用于演示流程，不能用于招聘决策。",
                }
                for name, maximum in dimensions
            ],
        }
    )


def _demo_plan(jd: str) -> str:
    title = jd.splitlines()[0].strip("# ")[:60] if jd.strip() else "岗位"
    questions = [
        "请介绍与这个岗位最接近的一段经历。",
        "项目最初需要解决什么问题？",
        "你在团队中承担哪些具体工作？",
        "你如何确认需求方的真实目标？",
        "哪些工作最能体现你的专业技能？",
        "为什么选用当时的工具和方法？",
        "还有哪些备选方案，各自有什么限制？",
        "你如何发现并解决实施过程中的关键问题？",
        "你的交付物如何验收？",
        "你如何核实简历中提到的项目成果？",
        "请描述一次跨团队协作中出现的分歧。",
        "工期缩短时你如何调整优先级？",
        "你会如何向非专业同事说明项目风险？",
        "如果重新开展这个项目，你会调整哪些环节？",
        "你入职后最希望先了解哪些业务情况？",
    ]
    lines = [f"# {title} · 面试方案（离线示例）", "", "请结合岗位要求与简历逐项核实。", ""]
    lines.extend(f"{i}. {q}" for i, q in enumerate(questions, 1))
    return "\n".join(lines)
