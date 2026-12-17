"""显式离线演示。只用输入、简单规则与可编辑模板，不调用远程服务。"""

import asyncio
import json
import re
from collections.abc import AsyncGenerator


def _first(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.IGNORECASE)
    return match[1].strip() if match else ""


def _fields(text: str) -> dict[str, str]:
    def labeled(label: str) -> str:
        return _first(rf"(?:^|[\n，,；;])\s*(?:-\s*)?(?:{label})\s*[：:]\s*([^\n，,；;。]+)", text)

    location = labeled("工作地点|地点|城市") or _first(
        r"(北京|上海|深圳|广州|武汉|成都|杭州|重庆|南京|苏州|西安|长沙|天津|青岛|厦门|合肥|香港|远程)",
        text,
    )
    title = labeled("职位|岗位|岗位名称|职位名称")
    if not title:
        candidate = re.split(r"招聘|诚聘|招募|招|寻找", text, maxsplit=1)[-1].strip()
        candidate = re.sub(r"^(?:一名|一位|一个|[0-9]+名)\s*", "", candidate)
        candidate = candidate.removeprefix(location).lstrip()
        title = _first(
            r"^([\w +./-]{1,40}(?:工程师|分析师|设计师|研究员|经理|专员|总监|主管|顾问|助理|运营|开发|实习生|会计))",
            candidate,
        )
    return {
        "job_title": title,
        "location": location,
        "salary": labeled("薪资范围|薪资|月薪")
        or _first(
            r"(\d{1,6}(?:\.\d{1,2})?[k万]?\s*[-~至–]\s*\d{1,6}(?:\.\d{1,2})?\s*[k万元]"
            r"|\d{4,6}\s*[-~至–]\s*\d{4,6}|\d{1,6}\s*[k万]|面议)",
            text,
        ),
        "experience": labeled("工作经验|经验要求|经验")
        or _first(
            r"((?:\d{1,2}\s*[-~至–]\s*)?[\d一二三四五六七八九十]{1,2}\s*年(?:以上|及以上)?|应届生?|经验不限)",
            text,
        ),
        "education": labeled("学历要求|学历")
        or _first(r"((?:本科|大专|专科|硕士|博士|研究生)(?:及以上|以上)?|学历不限)", text),
    }


def parse(text: str) -> str:
    return json.dumps(_fields(text), ensure_ascii=False)


def _notes(text: str) -> str:
    # 解析后用户可能改了薪资等字段。不要把原文中单独的旧薪资又写进 JD。
    _, separator, original = text.partition("\n其他要求：")
    if not separator:
        return "" if re.match(r"^(职位|岗位)[：:]", text) else text
    values = [value for value in _fields(original).values() if value]
    notes = []
    for phrase in re.split(r"[\n，,；;。]", original):
        rest = phrase.strip()
        for value in values:
            rest = rest.replace(value, "")
        if re.sub(r"招聘|招|月薪|薪资|工作|经验|地点|学历|岗位|职位|[：:\s]|[一两]名", "", rest):
            notes.append(phrase.strip())
    return "，".join(notes)


def job_description(text: str) -> str:
    fields = _fields(text)
    title = fields["job_title"] or "待补充岗位名称"
    if "数据" in title or "分析师" in title:
        tasks = [
            "梳理业务问题，明确指标口径与数据来源。",
            "校验数据质量，输出分析报告并跟踪建议的效果。",
        ]
    elif any(word in title for word in ("工程师", "开发", "程序员")):
        tasks = [
            "拆解业务需求，设计与实现负责的功能。",
            "编写自动化测试，跟踪发布效果并排查运行问题。",
        ]
    elif "产品" in title:
        tasks = [
            "访谈用户，梳理使用场景并确定需求优先级。",
            "协调研发与测试，跟踪上线指标并迭代方案。",
        ]
    else:
        tasks = [
            f"围绕{title}的工作目标制定计划，明确交付内容。",
            "与相关团队协调进度，复盘结果并改进工作流程。",
        ]
    lines = [f"# {title}"]
    for field, label in [("location", "工作地点"), ("salary", "薪资范围")]:
        if fields[field]:
            lines.append(f"- {label}：{fields[field]}")
    lines += ["", "## 岗位职责", *[f"- {task}" for task in tasks], "", "## 任职要求"]
    for field, label in [("experience", "工作经验"), ("education", "学历要求")]:
        if fields[field]:
            lines.append(f"- {label}：{fields[field]}")
    other = _notes(text)
    if other:
        lines.append(f"- 需求补充：{other}")
    lines.append("- 请结合过往项目说明本人承担的工作和可核验的成果。")
    return "\n".join(lines)


def criteria(content: str, extra: str) -> str:
    title = content.splitlines()[0].strip("# ")[:60]
    fields = _fields(content)
    skills = _first(r"(?:熟悉|掌握|精通|技能要求[：:])\s*([^，。；\n]{1,80})", content)
    skills = skills or "岗位所需技能"
    experience = fields["experience"] or "岗位经验要求"
    education = fields["education"] or "岗位学历要求"
    lines = [
        f"# {title} · 简历评分标准",
        "总分 100 分。每项以简历中的可核验材料为依据。",
        "",
        "1. 技能匹配度（40 分）",
        f"   对照{skills}，有完整应用实例得 40 分，部分匹配得 20 分，无相关证据得 0 分。",
        "2. 相关工作经验（30 分）",
        f"   满足{experience}且职责相符得 30 分，职责部分相符得 15 分，无相关经验得 0 分。",
        "3. 教育背景（15 分）",
        f"   满足{education}得 15 分，未满足得 0 分。岗位未设学历要求时统一得 15 分。",
        "4. 项目经验（15 分）",
        "   说明本人职责与项目结果得 15 分，仅列相关项目得 8 分，无相关项目得 0 分。",
    ]
    if extra:
        lines.extend(["", "## 补充要求", extra])
    return "\n".join(lines)


async def stream(text: str) -> AsyncGenerator[str, None]:
    for offset in range(0, len(text), 18):
        await asyncio.sleep(0.025)
        yield text[offset : offset + 18]
