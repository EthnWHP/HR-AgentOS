"""M11 草稿与确认前校验。仅提供合成输入，禁止模型网络和 SMTP 提交。"""

import json
from uuid import uuid4

import httpx
import pytest

from app.adapters import knowledge_chat
from app.agent import email_skill
from app.core.config import settings
from app.core.errors import AppError

OWNER = uuid4()
SENDER = "recruiting@example.com"
RECIPIENT = "lin+candidate@example.com"
CONTENT = {"subject": "数据分析师面试邀请", "body": "您好，\n\n请回复可参加的时间。\n招聘团队"}
VALUES = {"recipient_email": RECIPIENT, **CONTENT}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(settings, "knowledge_mode", "demo")

    def sender(owner):
        assert owner == OWNER
        return SENDER

    def forbidden(*args, **kwargs):
        pytest.fail("草稿和字段校验不得发送邮件、连接外部服务或调用未替换的模型")

    monkeypatch.setattr(email_skill.mail_sender, "sender_for", sender)
    monkeypatch.setattr(email_skill.mail_sender, "submit", forbidden)
    monkeypatch.setattr(knowledge_chat, "stream_reply", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)


def model_reply(monkeypatch, output):
    prompts = []

    async def reply(system, data, *, agent):
        assert agent
        prompts.append(json.dumps([system, data], ensure_ascii=False))
        yield output[:5]
        yield output[5:]

    monkeypatch.setattr(settings, "knowledge_mode", "live")
    monkeypatch.setattr(knowledge_chat, "stream_reply", reply)
    return prompts


async def test_model_writes_only_subject_and_body(monkeypatch):
    prompts = model_reply(monkeypatch, json.dumps(CONTENT, ensure_ascii=False))
    card = await email_skill.prepare(OWNER, f"给 {RECIPIENT} 写一封数据分析师面试邀请邮件。")
    assert len(prompts) == 1 and "数据分析师" in prompts[0]
    assert RECIPIENT not in prompts[0] and SENDER not in prompts[0]
    assert card["type"] == "email"
    assert {f["name"] for f in card["fields"]} == set(VALUES)
    assert card["values"] == VALUES and not card["missing_fields"]
    assert email_skill.validate(OWNER, card["values"]) == VALUES


@pytest.mark.parametrize(
    "target", ["候选人", f"{RECIPIENT} 和 second@example.com", "lin..broken@example.com"]
)
async def test_absent_or_ambiguous_recipient_requires_manual_entry(monkeypatch, target):
    prompts = model_reply(monkeypatch, json.dumps(CONTENT))
    card = await email_skill.prepare(OWNER, f"请给 {target} 写面试邀请邮件。")
    assert "@example.com" not in prompts[0]
    assert not card["values"]["recipient_email"]
    assert "recipient_email" in card["missing_fields"]


@pytest.mark.parametrize(
    "target,expected",
    [
        ("收件人=offer@example.com", "offer@example.com"),
        ("请给yu@example.com起草", "yu@example.com"),
        ("给 éyu@example.com", ""),
        ("给 yu@example.comé", ""),
        ("给 yu@example.com.", "yu@example.com"),
    ],
)
async def test_recipient_boundaries(target, expected):
    card = await email_skill.prepare(OWNER, f"{target} 一封面试邀请邮件")
    assert card["values"]["recipient_email"] == expected
    assert card["values"]["subject"] == "面试邀请"


@pytest.mark.parametrize(
    "purpose,subject",
    [("婉拒", "应聘结果反馈"), ("offer", "录用通知"), ("笔试", "笔试邀请"), ("面试", "面试邀请")],
)
async def test_demo_can_draft_offline(purpose, subject):
    card = await email_skill.prepare(OWNER, f"起草一封{purpose}邮件，收件人 {RECIPIENT}")
    assert card["values"]["recipient_email"] == RECIPIENT
    assert card["values"]["subject"] == subject
    if purpose == "婉拒":
        assert "很遗憾" in card["values"]["body"]
    else:
        assert "【待补充】" in card["values"]["body"]


@pytest.mark.parametrize("status,code", [(409, "MAIL_NOT_CONFIGURED"), (403, "MAIL_FORBIDDEN")])
async def test_sender_checked_before_submission_not_required_for_draft(monkeypatch, status, code):
    def denied(owner):
        raise AppError(status, code, "发件邮箱不可用")

    monkeypatch.setattr(email_skill.mail_sender, "sender_for", denied)
    card = await email_skill.prepare(OWNER, f"给 {RECIPIENT} 写一封录用邮件。")
    assert card["values"]["recipient_email"] == RECIPIENT
    with pytest.raises(AppError) as exc:
        email_skill.validate(OWNER, VALUES.copy())
    assert (exc.value.status, exc.value.code) == (status, code)


@pytest.mark.parametrize(
    "field,value",
    [
        ("recipient_email", ""),
        ("recipient_email", "no-mailbox"),
        ("recipient_email", f"{RECIPIENT},second@example.com"),
        ("recipient_email", f"{RECIPIENT}\r\nCc: second@example.com"),
        ("subject", "  "),
        ("subject", "面试邀请\r\nBcc: second@example.com"),
        ("subject", "【待补充岗位】面试通知"),
        ("subject", "邀" * 201),
        ("body", "\n\t"),
        ("body", "面试时间为【待补充】"),
        ("body", "面试地点为[待确认]"),
        ("body", "甲" * 10001),
    ],
)
def test_invalid_fields_rejected_before_submission(field, value):
    with pytest.raises(AppError) as exc:
        email_skill.validate(OWNER, {**VALUES, field: value})
    assert exc.value.status == 422


@pytest.mark.parametrize(
    "output",
    [
        "private malformed reply",
        json.dumps({"subject": "private"}),
        json.dumps({"body": "private", "subject": 42}),
        json.dumps({**CONTENT, "recipient_email": "private@example.com"}),
        json.dumps({**CONTENT, "body": "请抄送 private@example.com"}),
        json.dumps({**CONTENT, "subject": "面试\r\nBcc: private@example.com"}),
    ],
)
async def test_reject_untrusted_draft(monkeypatch, output, caplog):
    model_reply(monkeypatch, output)
    with pytest.raises(AppError) as exc:
        await email_skill.prepare(OWNER, f"写邮件邀请 {RECIPIENT} 面试。")
    assert (exc.value.status, exc.value.code) == (502, "INVALID_MAIL_DRAFT")
    assert "private" not in str(exc.value) and "private" not in caplog.text
