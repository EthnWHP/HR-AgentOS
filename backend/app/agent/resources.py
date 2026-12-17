"""Agent 的本人资源查询、编辑和删除。确认时仅接受服务端已列出的 ID。"""

import re
from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import String, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import routing
from app.agent.cards import field, make_card
from app.core.errors import AppError
from app.models.exam import Exam
from app.models.interview import Interview
from app.models.recruitment import JobDescription as Job
from app.models.recruitment import ScoringCriteria as Criteria
from app.models.screening import InterviewPlan as Plan
from app.models.screening import ResumeEvaluation as Evaluation
from app.schemas.recruitment import CriteriaCreate, JobUpdate
from app.services import exams, recruitment, screening

LISTS = {
    "list_jobs": "jd",
    "list_resumes": "resume_evaluation",
    "list_interviews": "interview_plan",
    "list_exams": "exam",
}
TITLES = {
    "jd": "岗位",
    "scoring_criteria": "评分标准",
    "resume_evaluation": "简历评价",
    "interview_plan": "面试方案",
    "exam": "试卷",
}
NOUNS = {
    "interview_plan": r"面试方案|面试计划",
    "exam": r"试卷|考卷|考试|笔试题?|测评题",
    "resume_evaluation": r"简历(?:评价|评估|评分|筛选)?|候选人|应聘者",
    "jd": r"JD|职位描述|岗位说明书|招聘需求|职位|岗位",
}
WARNINGS = {
    "jd": "将一并删除对应岗位的全部评分标准，保留历史简历评价。",
    "resume_evaluation": "将一并删除简历原件与关联面试方案，已创建面试记录的简历不能删除。",
    "interview_plan": "将删除面试方案，保留简历评价和已有面试记录。",
    "exam": "分享链接将失效，保留历史成绩。",
}
DELETE = {
    "jd": recruitment.delete_job,
    "resume_evaluation": screening.delete_evaluation,
    "interview_plan": screening.delete_plan,
    "exam": exams.delete_paper,
}
RECENT = r"刚才|刚刚|刚生成|上次|上一[个条份]|[这那][个份条些]|本次|该岗位|它"
ALL = r"全部|所有|都删|全删|清空"
LOW = r"低分|不合格|没通过|未通过|(?:评分|得分)?低于\s*\d+(?:\.\d+)?\s*分?"
LIMIT = 50


def _catalog(owner: UUID, kind: str):
    """只选列表需要的列。快照签名也包括会被级联删除的当前标准或面试方案。"""
    if kind in ("jd", "scoring_criteria"):
        link = (
            (Criteria.job_description_id == Job.id)
            & (Criteria.status == "active")
            & (Criteria.owner_id == owner)
        )
        criteria = kind == "scoring_criteria"
        model = Criteria if criteria else Job
        stmt = (
            select(
                model.id,
                Job.title.label("name"),
                func.concat_ws(
                    " · ",
                    Job.location,
                    Job.salary,
                    func.concat("V", Criteria.version) if criteria else None,
                ).label("details"),
                Job.updated_at,
                Criteria.id.label("linked"),
                Job.id.label("job_id"),
            )
            .select_from(Job)
            .join(Criteria, link, isouter=not criteria)
            .where(Job.owner_id == owner)
        )
    elif kind == "exam":
        stmt = select(
            Exam.id, Exam.title.label("name"), Exam.subject.label("details"), Exam.updated_at
        ).where(Exam.author_id == owner)
    else:
        plan = kind == "interview_plan"
        model = Plan if plan else Evaluation
        stmt = (
            select(
                model.id,
                func.coalesce(
                    func.nullif(Evaluation.candidate_name, ""), Evaluation.filename
                ).label("name"),
                func.concat_ws(
                    " · ", Evaluation.job_title, func.concat(Evaluation.total_score, " 分")
                ).label("details"),
                model.updated_at,
                Plan.updated_at.label("linked"),
                Evaluation.total_score,
            )
            .select_from(Evaluation)
            .join(
                Plan,
                (Plan.resume_evaluation_id == Evaluation.id) & (Plan.owner_id == owner),
                isouter=not plan,
            )
            .where(Evaluation.owner_id == owner)
        )
    return stmt.subquery()


def _search(owner: UUID, kind: str, keyword: str = "", ids=None, below=None):
    rows = _catalog(owner, kind)
    c = rows.c
    stmt = select(rows)
    if keyword:
        text = func.replace(func.concat_ws(" ", c.name, c.details), " ", "")
        matches = text.icontains(keyword.replace(" ", ""), autoescape=True) | c.id.cast(
            String
        ).istartswith(keyword, autoescape=True)
        if kind == "scoring_criteria":
            # “查看我的岗位”展示的是岗位短码，标准编辑也允许用这一短码定位。
            matches |= c.job_id.cast(String).istartswith(keyword, autoescape=True)
        stmt = stmt.where(matches)
    if ids is not None:
        stmt = stmt.where(c.id.in_(ids))
    if below is not None:
        stmt = stmt.where(c.total_score < below)
    return stmt.order_by(c.updated_at.desc(), c.id).limit(LIMIT + 1)


def _label(row) -> str:
    return " · ".join(filter(None, [row.name[:90], (row.details or "")[:90], str(row.id)[:8]]))


def _keyword(text: str) -> str:
    if match := re.search(r"[「《“\"]([^」》”\"]+)[」》”\"]", text):
        return match[1].strip()
    if match := re.search(
        r"(?<![a-z0-9])[0-9a-f]{8}(?:-[0-9a-f-]{27})?(?![a-z0-9])", text, flags=re.IGNORECASE
    ):
        return match[0]
    # 只移除动作与类型词，未识别的限定词仍参与筛选，防止误扩大批量删除范围。
    clean = re.sub(
        "|".join(
            (
                RECENT,
                ALL,
                *NOUNS.values(),
                r"请|麻烦|帮我|给我|我想|我的?|把|将|名为|名称为|一下|的|一个|一条|一份|生成的?|创建的|记录|已保存|批量",
                r"删除|删掉|删了|删|移除|清理|确认|确定",
            )
        ),
        "",
        text,
        flags=re.IGNORECASE,
    )
    return clean.strip(" ，,。?!！？:：")


def _low_scores(kind, text):
    if kind != "resume_evaluation" or not re.search(LOW, text):
        return None
    threshold = re.search(r"低于\s*(\d+(?:\.\d+)?)", text)
    value = float(threshold[1]) if threshold else 60
    if not 0 < value <= 100:
        raise AppError(422, "INVALID_INPUT", "低分筛选阈值须大于 0 且不超过 100 分")
    return value


async def query(db: AsyncSession, owner: UUID, intent: str, text: str) -> str:
    kind = LISTS[intent]
    below = _low_scores(kind, text)
    request = re.sub(
        r"给我看|列[出举]|显示|查看|看看|查询|查找|查一下|查下|找出|有哪些|有哪几[份个条]?|有多少[份个条]?"
        r"|列表|最近|最新|已有|招聘岗位|目前|现在|创建|保存",
        "",
        re.sub(LOW, "", text) if below else text,
    )
    rows = (await db.execute(_search(owner, kind, _keyword(request), below=below))).all()
    if not rows:
        return f"没有找到符合条件的{TITLES[kind]}。"
    count = f"最近 {LIMIT}" if len(rows) > LIMIT else f"共 {len(rows)}"
    items = "\n".join(f"{n}. {_label(row)}" for n, row in enumerate(rows[:LIMIT], 1))
    return f"你的{TITLES[kind]}{count} 条，末尾是编号前八位。\n{items}"


def _deletion_kind(text, recent):
    # 资源内的删改是编辑请求；删除面试排期也不能映射为删除方案。
    if re.search(r"评分标准|面试记录|面试安排|排期|要求|职责|条件|其中|里面", text):
        raise AppError(422, "INVALID_INPUT", "请明确要删除的整份资源，修改内容请使用编辑指令。")
    for kind, pattern in NOUNS.items():
        if re.search(pattern, text, re.IGNORECASE):
            return kind
    if re.search(RECENT, text):
        kind = next((a["kind"] for a in reversed(recent) if a["kind"] in DELETE), None)
        if kind:
            return kind
    raise AppError(422, "INVALID_INPUT", "请说明要删除的岗位、简历、面试方案或试卷。")


def _edit_request(text: str) -> tuple[str, str]:
    # 修改目标与新值分开取，避免用新薪资或新地点反向查找原岗位。
    target = re.split(
        r"[，,。；;\n]|调为|修?改(?:成|为|到)|换成|补充|新增|增加|加上|添加|强调|提高|下调|突出"
        r"|薪资|月薪|年薪|薪酬|工资|待遇|工作地点|地点|学历|工作经验|权重|技能|岗位名称|职位名称|要求|职责",
        text,
        1,
    )[0]
    generic = re.sub(
        r"修改|调整|编辑|更新|改改?|优化|润色|评分标准|评分规则|打分标准|筛选标准", "", target
    )
    keyword = _keyword(re.sub(r"(?:里面|[中里内])的?\s*$", "", generic))
    instruction = text.strip() if target != text or re.search("优化|润色", text) else ""
    if re.fullmatch(
        r"(薪资|学历|工作经验|地点|工资|月薪|权重)(改改?|修改|调整)?(一下)?[。！]?",
        text[len(target) :].strip(),
    ):
        instruction = ""
    return keyword, instruction


async def prepare(
    db: AsyncSession, owner: UUID, intent: str, text: str, recent: list[dict]
) -> dict:
    deleting = intent == "delete"
    below = None
    if deleting:
        kind = _deletion_kind(text, recent)
        below = _low_scores(kind, text)
        keyword = _keyword(re.sub(LOW, "", text) if below else text)
    else:
        kind = "jd" if intent == "edit_jd" else "scoring_criteria"
        keyword, instruction = _edit_request(text)
    all_matches = deleting and bool(re.search(ALL, text))
    contextual = re.search(RECENT, text) or (below is not None and not all_matches)
    ids = None
    if contextual:
        ids = [UUID(a["id"]) for a in recent if a["kind"] == kind]
        if not ids:
            raise AppError(
                422, "MISSING_CONTEXT", f"本会话中没有可引用的{TITLES[kind]}，请指定名称或编号。"
            )

    rows = (await db.execute(_search(owner, kind, keyword, ids, below))).all()
    if not rows:
        raise AppError(404, "NOT_FOUND", f"未找到匹配的{TITLES[kind]}，请核对名称或编号。")
    if len(rows) > LIMIT:
        raise AppError(422, "TOO_MANY_MATCHES", f"匹配超过 {LIMIT} 条，请用名称或编号缩小范围。")
    batch = all_matches or below is not None or (deleting and "批量" in text)
    if not batch:
        exact = [r for r in rows if r.name.casefold() == keyword.casefold()]
        rows = exact or rows
    label = TITLES[kind]
    options = [{"value": str(r.id), "label": _label(r)} for r in rows]
    stamps = {str(r.id): _stamp(r) for r in rows}
    private = {"kind": kind, "stamps": stamps, "batch": batch}
    values = {}
    if batch:
        target = field("target_ids", "删除对象", "multiselect", options=options)
        values["target_ids"] = list(stamps) if all_matches or below is not None else []
    else:
        target = field(
            "target_id", "删除对象" if deleting else f"目标{label}", "select", options=options
        )
        values["target_id"] = options[0]["value"] if len(rows) == 1 else ""
    fields = [target]
    if deleting:
        scope = "本会话" if contextual else "本人"
        rule = f"得分低于 {below:g} 分的" if below is not None else ""
        description = f"{scope}匹配 {len(rows)} 条{rule}{label}。{WARNINGS[kind]}请核对所选记录，删除后无法撤销。"
        title = f"删除{label}"
    else:
        title = f"修改{label}"
        description = (
            "将更新所选岗位的原记录。" if kind == "jd" else "将保存新版本，原标准自动归档。"
        )
        if len(rows) > 1:
            description = f"匹配 {len(rows)} 条，请根据编号选择目标。" + description
        fields.append(
            field("instruction", "修改要求", "textarea", placeholder="例如，将技能要求改为熟悉 SQL")
        )
        values["instruction"] = instruction
    return make_card(intent, title, description, fields, values, private=private)


def _stamp(row) -> str:
    return f"{row.updated_at.isoformat()}|{getattr(row, 'linked', None)}"


def _selected(card, values):
    state = card["_private"]
    if state["batch"]:
        targets = values.get("target_ids")
    else:
        targets = [values.get("target_id")]
    if (
        not isinstance(targets, list)
        or not targets
        or not all(isinstance(item, str) and item in state["stamps"] for item in targets)
        or len(targets) != len(set(targets))
    ):
        raise AppError(422, "INVALID_INPUT", "请从当前确认卡中选择有效的目标")
    return [UUID(item) for item in targets]


async def _verify(db, owner, card, ids):
    state = card["_private"]
    rows = (await db.execute(_search(owner, state["kind"], ids=ids))).all()
    if len(rows) != len(ids) or any(state["stamps"][str(r.id)] != _stamp(r) for r in rows):
        raise AppError(409, "RESOURCE_CHANGED", "目标已被修改或删除，请重新发起操作")
    if card["type"] == "delete" and state["kind"] == "resume_evaluation":
        linked = select(Interview.id).where(
            Interview.owner_id == owner, Interview.resume_evaluation_id.in_(ids)
        )
        if await db.scalar(linked):
            raise AppError(
                409, "INTERVIEW_EXISTS", "所选简历已关联面试，请先处理面试记录或取消勾选该简历"
            )
    return rows


async def validate(db, owner, card: dict, values: dict, file=None) -> dict:
    if file is not None or values.keys() != card["values"].keys():
        raise AppError(422, "INVALID_INPUT", "确认字段与当前操作不匹配")
    ids = _selected(card, values)
    if card["type"] != "delete":
        text = values.get("instruction")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000 or "\x00" in text:
            raise AppError(422, "INVALID_INPUT", "请填写 1 至 2000 字的具体修改要求")
        values = {**values, "instruction": text.strip()}
    await _verify(db, owner, card, ids)
    return values


def _patch(instruction: str) -> dict:
    """仅同步明确给出的变更，未提及的岗位字段由原记录保留。"""
    changes = {}
    for key, field_name in {
        "title": "岗位名称|职位名称|职称",
        "salary": "薪资范围|薪资|月薪|年薪|薪酬|工资|待遇",
        "location": "工作地点|地点|城市",
        "education": "学历要求|学历",
        "experience": "工作经验|经验要求|经验",
    }.items():
        match = re.search(
            rf"(?:{field_name})\s*(?:从[^，。；,;\n]{{1,80}}?(?=改|调|修改|更改|换|设|提高|降低))?"
            r"(?:修改|调整|更改|改|调|换|设|提高|降低)?\s*(?:成|为|至|到|：|:)\s*([^，。；,;\n]+)",
            instruction,
        )
        if match:
            changes[key] = match[1].strip()
    return changes


async def _delete(db, owner, card, ids):
    kind = card["_private"]["kind"]
    # 现有业务函数逐次 commit。绑定外层事务并以保存点隔离，批量中途失败全部回滚。
    try:
        model = {"jd": Job, "resume_evaluation": Evaluation, "interview_plan": Plan, "exam": Exam}[
            kind
        ]
        user = Exam.author_id if kind == "exam" else model.owner_id
        lock = select(model.id).where(user == owner, model.id.in_(ids)).order_by(model.id)
        if len((await db.scalars(lock.with_for_update(skip_locked=True))).all()) != len(ids):
            raise AppError(409, "RESOURCE_CHANGED", "目标已变更或正在处理中，请刷新后重试")
        rows = await _verify(db, owner, card, ids)
        async with AsyncSession(
            bind=await db.connection(), join_transaction_mode="create_savepoint"
        ) as local:
            for row in rows:
                await DELETE[kind](local, owner, row.id)
        await db.commit()
        return rows
    except Exception:
        await db.rollback()
        raise


async def execute(
    db, owner, card: dict, values: dict, file=None
) -> AsyncGenerator[tuple[str, dict], None]:
    ids = _selected(card, values)
    kind = card["_private"]["kind"]
    if card["type"] == "delete":
        rows = await _delete(db, owner, card, ids)
        for row in rows:
            yield (
                "artifact",
                {
                    "kind": "deleted",
                    "id": str(row.id),
                    "title": row.name,
                    "stats": {"resource_type": kind},
                },
            )
        yield "delta", {"text": f"已删除 {len(rows)} 条{TITLES[kind]}。"}
        return

    target = ids[0]
    criteria = kind == "scoring_criteria"
    current = await (recruitment.get_criteria if criteria else recruitment.get_job)(
        db, owner, target
    )
    job_id = current.job_description_id if criteria else target
    instruction = values["instruction"]
    # get_job / get_criteria 返回脱离会话的只读模型，改写期间释放业务连接。
    await db.rollback()
    yield "progress", {"node": "rewrite", "step": "改写" + TITLES[kind], "status": "running"}
    content = await routing.rewrite(kind, current.content, instruction)
    yield "progress", {"node": "rewrite", "step": "改写" + TITLES[kind], "status": "done"}
    yield "progress", {"node": "save", "step": "核对版本并保存", "status": "running"}
    # 模型返回后重新锁定并检查旧版本，避免覆盖等待期间的人工修改。
    await recruitment._lock_job(db, owner, job_id)
    row = (await _verify(db, owner, card, ids))[0]
    try:
        if criteria:
            data = CriteriaCreate(job_description_id=job_id, content=content)
            saved, _ = await recruitment.save_criteria(db, owner, data, uuid4())
            title = f"{row.name} · 评分标准 V{saved.version}"
        else:
            update = JobUpdate(content=content, **{"title": current.title, **_patch(instruction)})
            saved = await recruitment.update_job(db, owner, target, update)
            title = saved.title
    except ValidationError:
        raise AppError(422, "INVALID_REWRITE", "改写结果不合法，原记录未更改") from None
    stats = {"job_id": str(job_id)}
    if criteria:
        stats["version"] = saved.version
    yield (
        "artifact",
        {"kind": kind, "id": str(saved.id), "title": title, "stats": stats},
    )
    yield "delta", {"text": content}
    yield "progress", {"node": "save", "step": "修改已保存", "status": "done"}
