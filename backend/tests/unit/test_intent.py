"""首页导航不执行任务；确定的请求不调用模型。"""

import json

import httpx
import pytest

from app.adapters import knowledge_chat
from app.core.config import settings
from app.services import intent


@pytest.fixture(autouse=True)
def no_external_calls(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "live")
    monkeypatch.setattr(settings, "llm_api_key", "synthetic")

    async def forbidden(*args):
        pytest.fail("不应调用外部模型")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


@pytest.mark.parametrize(
    "text,label",
    [
        ("生成前端工程师JD", "jd"),
        ("帮我写一份数据库管理员JD", "jd"),
        ("给我生成岗位评分标准", "jd"),
        ("请生成一份招聘专员 ＪＤ，职责含筛选简历", "jd"),
        ("我想招一名数据分析师，试用期三个月", "jd"),
        ("查看我的岗位列表", "jobs"),
        ("给这个岗位批量筛选简历", "resume_screening"),
        ("制定面试方案", "interview_plan"),
        ("为该候选人准备面试题", "interview_plan"),
        ("安排明天的面试", "interview"),
        ("取消腾讯会议", "interview"),
        ("创建Java基础试卷", "exam_generate"),
        ("按这份面试方案出一套笔试题", "exam_generate"),
        ("根据知识库生成考试试卷", "exam_generate"),
        ("列出我的考试", "exams"),
        ("查一下考试成绩", "results"),
        ("上传知识库文档", "knowledge"),
        ("查询薪酬制度", "kb_qa"),
        ("转正申请需要提前多少天？", "kb_qa"),
        ("请给林清禾起草面试邀请邮件", "email_notification"),
        ("发考试通知给候选人", "email_notification"),
        ("通知候选人", "email_notification"),
        ("智能助手帮我招一个客户经理", "agent"),
        ("打开系统设置，管理用户权限", "unknown"),
        ("配置招聘邮箱", "mailbox"),
        ("邮箱管理的授权码", "unknown"),
        ("暂时不要发邮件", "unknown"),
        ("请访问 https://example.com/招聘", "unknown"),
        ("你好！", "unknown"),
        ("明天天气如何", "unknown"),
        ("出差途中垫付的交通费该找谁核销，需要哪些票据？", None),
    ],
)
def test_local_classification(text, label):
    assert intent._rule(text) == label


@pytest.mark.parametrize(
    "model,answer,finish,expected",
    [
        ("qwen4-max", {"intent": "kb_qa"}, "stop", "kb_qa"),
        ("qwen-plus", {"intent": "jd"}, "stop", "jd"),
        ("qwen4-max", {"intent": "jd"}, "length", "unknown"),
        ("qwen4-max", {"intent": "jd", "route": "/mailboxes"}, "stop", "unknown"),
        ("qwen4-max", {"intent": ["jd"]}, "stop", "unknown"),
        ("qwen4-max", "jd", "stop", "unknown"),
    ],
)
async def test_isolated_model_options(monkeypatch, model, answer, finish, expected):
    monkeypatch.setattr(settings, "llm_model", model)
    original = json.dumps(knowledge_chat.SCHEMAS)

    async def respond(self, request):
        assert str(request.url) == settings.llm_base_url + "/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == model and not body["stream"]
        assert json.loads(body["messages"][1]["content"]) == {"text": "合成输入"}
        fmt = body["response_format"]
        if model == "qwen4-max":
            schema = fmt["json_schema"]["schema"]
            assert not schema["additionalProperties"]
            assert set(schema["properties"]["intent"]["enum"]) == set(intent.PAGES) | {"unknown"}
        else:
            assert fmt == {"type": "json_object"}
        choice = {"message": {"content": json.dumps(answer)}, "finish_reason": finish}
        return httpx.Response(200, json={"choices": [choice]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    assert await intent._classify("合成输入") == expected
    assert json.dumps(knowledge_chat.SCHEMAS) == original
