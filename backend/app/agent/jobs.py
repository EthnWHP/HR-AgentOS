"""复用招聘专页的 Dify 和保存服务。两次提交分别提供成功凭证。"""

import re
from uuid import uuid4

from app.agent.cards import field, make_card
from app.core.errors import AppError
from app.schemas.recruitment import CriteriaCreate, JobCreate
from app.services import generation, recruitment

LABELS = {
    "job_title": "岗位名称",
    "location": "工作地点",
    "salary": "薪资范围",
    "experience": "工作经验",
    "education": "学历要求",
}


async def prepare(text: str) -> dict:
    parsed = await generation.parse_requirements(text)
    values = parsed.model_dump(exclude={"empty_fields"})
    values["extra"] = text
    return make_card(
        "jd",
        "确认招聘需求",
        "确认后将依次生成并保存岗位 JD 和评分标准。若原始要求与表单有冲突，以五项确认值为准。",
        [field(k, v) for k, v in LABELS.items()]
        + [field("extra", "其他要求", "textarea", required=False)],
        values,
    )


def supplement(text: str, card: dict) -> dict:
    """仅识别明确给出的空缺字段。修改已有值需直接编辑卡片，不能靠追问覆盖。"""
    if re.search(r"[?？]|多少|怎么|如何|是否|可以吗|合适吗|不要", text):
        return {}
    labels = {
        "job_title": "岗位名称|职位名称",
        "location": "工作地点|地点|城市",
        "salary": "薪资范围|薪资|月薪|工资|薪酬",
        "experience": "工作经验|经验要求|经验",
        "education": "学历要求|学历",
    }
    result = {}
    for part in re.split(r"[,，;；。\n]", text):
        part = re.sub(r"^补充(?:说明)?[：:，, ]*", "", part.strip())
        for name in card["missing_fields"]:
            match = re.fullmatch(rf"(?:{labels[name]})\s*(?:是|为|填|定为|[：:])?\s*(.+)", part)
            value = match[1].strip() if match else part
            if name == "salary":
                if not re.fullmatch(
                    r"面议|保密|\d+(?:\.\d+)?[kK万]?(?:\s*[-–~至到]\s*\d+(?:\.\d+)?)?"
                    r"(?:[kK万]|元)(?:元|/月|/年)?",
                    value,
                ):
                    continue
            elif not match:
                continue
            if 0 < len(value) <= 200 and any(ch.isalnum() for ch in value):
                result[name] = value
    return result


def validate(values: dict) -> dict:
    for key, label in LABELS.items():
        value = values.get(key)
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 200
            or re.search(r"[\x00-\x1f]", value)
            or not any(ch.isalnum() for ch in value)
        ):
            raise AppError(422, "INVALID_INPUT", f"请填写有效的{label}", {"fields": [key]})
    return values


async def execute(db, owner, values):
    lines = [f"{label}：{values[name]}" for name, label in LABELS.items()]
    if values.get("extra"):
        lines.append("其他要求：" + values["extra"])
    prompt = "\n".join(lines)
    yield "progress", {"node": "jd_execute", "step": "生成岗位 JD", "status": "running"}
    jd = ""
    async for piece in generation.generate_jd(prompt):
        jd += piece
        if len(jd) > generation.MAX_CONTENT:
            raise AppError(502, "GENERATION_FAILED", "岗位描述超过长度限制，请精简要求")
        yield "delta", {"text": piece}
    if not jd.strip():
        raise AppError(502, "EMPTY_CONTENT", "未收到岗位描述，请重新发起")
    payload = JobCreate(
        title=values["job_title"], content=jd, **{k: values[k] for k in LABELS if k != "job_title"}
    )
    job, _ = await recruitment.create_job(db, owner, payload, uuid4())
    yield "artifact", {"kind": "jd", "id": str(job.id), "title": job.title, "stats": {}}
    yield "progress", {"node": "jd_execute", "step": "岗位已保存", "status": "done"}
    yield "progress", {"node": "criteria", "step": "生成评分标准", "status": "running"}
    yield "delta", {"text": "\n\n---\n\n"}
    content = ""
    async for piece in generation.generate_criteria(job.content, ""):
        content += piece
        if len(content) > generation.MAX_CONTENT:
            raise AppError(502, "GENERATION_FAILED", "评分标准超过长度限制")
        yield "delta", {"text": piece}
    if not content.strip():
        raise AppError(502, "EMPTY_CONTENT", "未收到评分标准")
    criteria, _ = await recruitment.save_criteria(
        db, owner, CriteriaCreate(job_description_id=job.id, content=content), uuid4()
    )
    yield (
        "artifact",
        {
            "kind": "scoring_criteria",
            "id": str(criteria.id),
            "title": job.title + " · 评分标准",
            "stats": {"job_id": str(job.id), "version": criteria.version},
        },
    )
    yield "progress", {"node": "criteria", "step": "评分标准已保存", "status": "done"}
