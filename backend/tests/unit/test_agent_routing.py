"""M05 明确意图走规则，模糊意图只调用离线的百炼 HTTP 替身。"""

import json

import httpx
import pytest

from app.adapters import knowledge_chat
from app.agent import routing
from app.core.config import settings
from app.core.errors import AppError


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "live")
    monkeypatch.setattr(settings, "llm_model", "qwen4-max")
    monkeypatch.setattr(settings, "llm_api_key", "synthetic")

    async def forbidden(*args):
        pytest.fail("明确意图不调用模型")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


@pytest.mark.parametrize(
    "text,intent",
    [
        (
            "上海招聘数据分析师，要求 3 年经验、本科，熟悉 SQL 和 Python。请生成 JD 和评分标准。",
            "jd",
        ),
        ("我想在北京招一名产品经理", "jd"),
        ("请输出一份数据分析师ＪＤ，工作地点上海，负责优化经营指标口径", "jd"),
        ("写一份岗位说明书，要求有简历筛选经验", "jd"),
        ("招聘测试工程师，不需要出差，本科，3 年经验。", "jd"),
        ("删除全部试卷", "delete"),
        ("清理低分候选人", "delete"),
        ("删除低于 60 分的简历", "delete"),
        ("删掉这个岗位的所有简历", "delete"),
        ("把刚才那个删掉", "delete"),
        ("删除 JD 中的学历要求", "edit_jd"),
        ("把刚才那个改成 20-30K", "edit_jd"),
        ("优化这份招聘 JD", "edit_jd"),
        ("改刚才那个", "edit_jd"),
        ("删除评分标准中的学历要求", "edit_criteria"),
        ("把评分标准的相关工作经验权重提高到40%", "edit_criteria"),
        ("帮我筛选一份简历。", "resume"),
        ("用这个岗位筛简历", "resume"),
        ("按刚才的评分标准筛选候选人", "resume"),
        ("为已进入面试的候选人生成面试方案。", "interview"),
        ("为刚才的候选人出面试题", "interview"),
        ("按这份面试方案出一套笔试题", "exam"),
        ("请根据当前知识库材料出卷", "exam"),
        ("出一份培训试卷，单选、多选、判断、简答各 1 题，共 4 题，总分 100 分。", "exam"),
        ("查看我的岗位列表", "list_jobs"),
        ("列出我的岗位", "list_jobs"),
        ("查一下已有的简历评分记录", "list_resumes"),
        ("看看我有哪些面试方案", "list_interviews"),
        ("查询我创建的考试", "list_exams"),
        ("试用期转正申请要提前多久提交？", "knowledge"),
        ("年假如何申请", "knowledge"),
        ("怎么申请设备借用？", "knowledge"),
        ("发一封面试邀请邮件", "email"),
        ("请起草一封数据分析师岗位面试邀约邮件，给 test@example.com", "email"),
        ("给候选人写拒信", "email"),
        ("请给候选人发一份 Offer", "email"),
        ("给候选人发面试邀请", "email"),
        ("查看我的录用通知", "chat"),
        ("请帮我草拟一封录用通知", "email"),
        ("请生成一封笔试通知邮件", "email"),
        ("如何写拒信？", "chat"),
        ("不要发送邮件", "chat"),
        ("根据简历通知候选人", "chat"),
        ("安排一场腾讯会议", "chat"),
        ("如何筛选简历？", "chat"),
        ("先别删除刚才的岗位", "chat"),
        ("你好！", "chat"),
    ],
)
async def test_local_route(text, intent):
    assert await routing.route(text, []) == (intent, False)


@pytest.mark.parametrize(
    "text,intent,another",
    [
        ("谢谢你", "chat", False),
        ("我还想问问", "chat", False),
        ("追问一下，候选人需要几年工作经验？", "chat", False),
        ("请把月薪改为 20-30K", "chat", False),
        ("薪资范围 20-30K", "chat", False),
        ("另外一个问题，如何筛选简历？", "chat", False),
        ("补充一点，职责包括筛选简历", "chat", False),
        ("另起一个需求，招聘产品经理", "jd", True),
        ("再来一个同样的岗位", "jd", True),
        ("换一个岗位，招聘产品经理", "jd", True),
        ("另起一件，出一份试卷", "exam", True),
        ("给我出一个培训考试", "exam", False),
        ("改一下已有岗位的学历要求", "edit_jd", False),
        ("不要另起一个新任务", "chat", False),
    ],
)
async def test_pending_intent(text, intent, another):
    history = [{"role": "user", "content": "删除全部试卷"}]
    assert await routing.route(text, history, "jd") == (intent, another)


def simulated_reply(monkeypatch, content, finish="stop"):
    async def send(self, request):
        assert str(request.url) == settings.llm_base_url + "/chat/completions"
        assert request.headers["authorization"] == "Bearer synthetic"
        payload = json.loads(request.content)
        assert payload["model"] == settings.llm_model and payload["stream"] is False
        assert payload["enable_thinking"] is False
        response_format = payload["response_format"]
        if payload["model"] == "qwen4-max":
            assert response_format["type"] == "json_schema"
            schema = response_format["json_schema"]["schema"]
            assert not schema["additionalProperties"]
            assert set(schema["properties"]["intent"]["enum"]) == set(routing.INTENTS)
        else:
            assert response_format["type"] == "json_object"
        if isinstance(content, Exception):
            raise content
        choice = {"message": {"content": content}, "finish_reason": finish}
        return httpx.Response(200, json={"choices": [choice]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)


@pytest.mark.parametrize("model", ["qwen4-max", "qwen3.8-flash"])
async def test_bounded_routing_does_not_modify_knowledge_schema(monkeypatch, model):
    monkeypatch.setattr(settings, "llm_model", model)
    simulated_reply(monkeypatch, '{"intent":"resume"}')
    assert await routing.route("帮忙看看这份履历合适吗", []) == ("resume", False)
    assert knowledge_chat.SCHEMAS["intent"]["properties"]["intent"]["enum"] == ["kb", "general"]


@pytest.mark.parametrize(
    "body,finish",
    [
        ('{"intent":"send_email"}', "stop"),
        ('{"intent":"email"}', "stop"),
        ('{"intent":"jd","auto_execute":true}', "stop"),
        ('{"intent":"edit_jd","id":"forged"}', "stop"),
        ('{"intent":["jd"]}', "stop"),
        ('{"intent":"jd"}', "length"),
        ('["delete"]', "stop"),
        ("private upstream response", "stop"),
        (httpx.ReadTimeout("private upstream error"), "stop"),
    ],
)
async def test_unknown_or_malformed_output_has_no_action(monkeypatch, body, finish, caplog):
    simulated_reply(monkeypatch, body, finish)
    assert await routing.route("看看合不合适", []) == ("chat", False)
    assert "private" not in caplog.text and "synthetic" not in caplog.text


async def read(stream):
    return "".join([part async for part in stream])


async def test_chat_and_rewrite(monkeypatch):
    async def reply(system, data, *, agent):
        assert agent
        if "message" in data:
            assert data["history"][0]["role"] == "user"
            yield "建议"
            yield "先沟通"
        else:
            assert data == {"original": "旧内容", "instruction": "去掉学历要求"}
            yield "修订"
            yield "完成"

    monkeypatch.setattr(knowledge_chat, "stream_reply", reply)
    assert "不执行" in await read(routing.chat("发送邮件", []))
    history = [{"role": "user", "content": "准备沟通"}]
    assert await read(routing.chat("先做什么？", history)) == "建议先沟通"
    for kind in ["jd", "scoring_criteria"]:
        assert await routing.rewrite(kind, "旧内容", "去掉学历要求") == "修订完成"
    with pytest.raises(AppError, match="修改要求"):
        await routing.rewrite("resume", "旧内容", "删除")
    monkeypatch.setattr(routing, "MAX_CONTENT", 2)
    with pytest.raises(AppError, match="修订稿"):
        await routing.rewrite("jd", "旧内容", "去掉学历要求")


async def test_demo_mode_does_not_connect(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "demo")
    assert await routing.route("有些疑问", []) == ("chat", False)
    assert "确认" in await read(routing.chat("你可以做什么？", []))
    jd = "# 数据分析师\n- 薪资范围：10-20K\n- 经验：3年"
    result = await routing.rewrite("jd", jd, "把薪资改为 20-30K")
    assert result == jd.replace("10-20K", "20-30K")
    assert await routing.rewrite("jd", jd, "把原来 10-20K 的薪资调整为 20-30K") == result
    assert "面议" in await routing.rewrite("jd", "无薪资", "薪资面议")
    assert "增加技能证据" in await routing.rewrite("scoring_criteria", "评分规则", "增加技能证据")
