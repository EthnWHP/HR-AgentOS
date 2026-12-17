"""显式执行的真实 Dify 冒烟测试。仅发合成数据，输出计数和错误码，不写数据库。"""

import asyncio

from app.core.config import settings
from app.core.errors import AppError
from app.services.criteria import check_criteria
from app.services.generation import generate_criteria, generate_jd, parse_requirements

SAMPLE = "招聘数据分析师，工作地点上海，薪资20-30K，本科及以上，3-5年经验，熟悉SQL与Python，负责经营指标分析。"


async def run():
    if settings.dify_mode != "live":
        raise SystemExit("请显式启用 DIFY_MODE=live")
    ok = True
    try:
        parsed = await parse_requirements(SAMPLE)
        print(
            "parse, title_ok=",
            parsed.job_title == "数据分析师",
            "empty_fields=",
            parsed.empty_fields,
        )
        if parsed.job_title != "数据分析师":
            ok = False
    except AppError as exc:
        print("parse", exc.code, exc.message)
        ok = False

    jd = SAMPLE
    try:
        parts = [chunk async for chunk in generate_jd(SAMPLE)]
        if not "".join(parts).strip():
            raise AppError(502, "EMPTY_CONTENT", "JD 空输出")
        generated = "".join(parts)
        print(
            "jd chars=",
            len(generated),
            "chunks=",
            len(parts),
            "contains_title=",
            "数据分析师" in generated,
        )
        if "数据分析师" in generated:
            jd = generated
        else:
            print("JD 未保留测试岗位名，改用合成岗位单独验证 type=2")
            ok = False
    except AppError as exc:
        print("jd", exc.code, exc.message)
        ok = False

    try:
        parts = [chunk async for chunk in generate_criteria(jd, "请按简历中可核验的项目成果评分")]
        print("criteria chars=", sum(map(len, parts)), "chunks=", len(parts))
        print("criteria", check_criteria("".join(parts)))
    except AppError as exc:
        print("criteria", exc.code, exc.message, exc.details)
        ok = False
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(run())
