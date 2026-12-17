import json

import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services import generation

FIELDS = {
    "job_title": "数据分析师",
    "location": "上海",
    "salary": "20K-30K",
    "experience": "3年",
    "education": "本科",
}
JSON = json.dumps(FIELDS)


@pytest.mark.parametrize(
    "answer",
    [
        "这是岗位描述",
        "[]",
        JSON.replace("job_title", "岗位名"),
        JSON.replace("job_title", "title"),
        "说明" + JSON,
        JSON + "后记",
        "\x60\x60\x60json\n" + JSON + "\n\x60\x60\x60",
        json.dumps({"job_title": "数据分析师"}),
        json.dumps({**FIELDS, "salary": float("nan")}),
    ],
)
def test_parse_is_strict(answer):
    with pytest.raises(AppError) as error:
        generation.parse_fields(answer)
    assert error.value.code == "PARSE_INCOMPLETE"


def test_discard_extra_keys_and_highlight_non_text():
    response = {"job_title": "", "salary": {}, "location": None, "extra": True}
    parsed = generation.parse_fields("  " + json.dumps({**FIELDS, **response}) + "\n")
    assert parsed.model_dump() == {
        **FIELDS,
        "job_title": "",
        "location": "",
        "salary": "",
        "empty_fields": ["job_title", "location", "salary"],
    }


async def test_demo_is_input_dependent(monkeypatch):
    monkeypatch.setattr(settings, "dify_mode", "demo")
    raw = "上海招聘数据分析师，月薪20K-30K，3年经验，本科，熟悉 SQL 与 Python。"
    parsed = await generation.parse_requirements(raw)
    assert parsed.model_dump() == {**FIELDS, "empty_fields": []}
    missing = await generation.parse_requirements("JAVA开发工程师、3-5年工作经验、工作地点北京")
    assert missing.job_title == "JAVA开发工程师"
    assert missing.empty_fields == ["salary", "education"]
    jd = "".join([part async for part in generation.generate_jd(raw)])
    assert "数据分析师" in jd and "SQL" in jd and "20K-30K" in jd
    corrected = "职位：数据分析师\n薪资范围：30K-40K\n其他要求：" + raw
    edited = "".join([part async for part in generation.generate_jd(corrected)])
    assert "30K-40K" in edited and "20K-30K" not in edited and "SQL" in edited
