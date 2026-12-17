"""M11 收件侧。临时 PostgreSQL、合成 MIME、离线评分，不连接任何邮箱。"""

import asyncio
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.adapters import mail
from app.core.config import settings
from app.core.errors import AppError
from app.models.identity import Role, User
from app.models.mail import FetchLog, MailAttachment, Mailbox
from app.models.screening import ResumeEvaluation
from app.services import mail_ingest, mail_poll, screening_ai

BASE = "/api/v1/email-configs"
ATTACHMENTS = BASE + "/attachments"
EVALUATIONS = BASE + "/evaluations"
WEB = "/api/v1/resume-evaluations"
TITLE = "数据分析师"
RUBRIC = "总分 100 分\n技能 40%\n经验 30%\n教育 15%\n项目 15%"
SUBJECT = f"应聘{TITLE}"
CV = "姓名：陈晓禾\n应聘岗位：数据分析师\n掌握 SQL 和 Python。".encode()
SECOND = "姓名：林晓风\n工作经验：3 年。".encode()
SENTINEL = "synthetic-mail-secret-" + uuid4().hex


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "mail_dir", tmp_path)
    monkeypatch.setattr(mail, "test_connection", AsyncMock(return_value=None))
    monkeypatch.setattr(mail, "fetch", AsyncMock(return_value=mail.Batch(0, 0, 0, [])))


async def promote(http, db):
    owner = UUID((await http.get("/api/v1/auth/me")).json()["id"])
    user = await db.get(User, owner)
    user.roles = [await db.scalar(select(Role).where(Role.name == "admin"))]
    await db.commit()
    return owner


@pytest.fixture
async def admin(client, db):
    await promote(client, db)
    return client


def config(**changes):
    return {
        "email": "inbox@example.com",
        "password": SENTINEL,
        "imap_host": "imap.example.com",
        "imap_port": 993,
        "imap_security": "ssl",
        "smtp_host": "",
        "smtp_port": 465,
        "smtp_security": "ssl",
        "enabled": True,
        "auto_fetch": False,
        "interval_minutes": 5,
        "keywords": ["应聘", "简历"],
        "job_titles": [TITLE],
        "use_default": True,
        **changes,
    }


def message(uid="1", *, mid="msg1", subject=SUBJECT, files=(("简历.txt", CV),)):
    msg = EmailMessage(policy=SMTP)
    msg["From"] = "candidate@example.com"
    msg["Subject"] = subject
    msg["Date"] = format_datetime(datetime.now(UTC))
    if mid:
        msg["Message-ID"] = f"<{mid}@example.com>"
    msg.set_content("简历见附件")
    for name, data in files:
        msg.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return mail.Incoming(uid, msg.as_bytes())


def inbox(*messages, found=None):
    count = len(messages)
    mail.fetch.return_value = mail.Batch(
        found if found is not None else count, count, 0, list(messages)
    )


async def request(http, method, path, status=200, **kwargs):
    response = await http.request(method, path, **kwargs)
    assert response.status_code == status, response.status_code
    assert SENTINEL not in response.text
    return response.json()


async def create(admin, **changes):
    data = await request(admin, "POST", BASE, 201, json=config(**changes))
    assert data["connection_status"] == "untested" and "password" not in data
    return f"{BASE}/{data['id']}"


async def attachments(admin, **params):
    return (await request(admin, "GET", ATTACHMENTS, params=params))["items"]


def originals():
    return [p for p in settings.mail_dir.glob("*/*/*") if p.is_file()]


async def prepare_position(http):
    job = await request(
        http,
        "POST",
        "/api/v1/job-descriptions",
        201,
        json={"title": TITLE, "content": "合成岗位内容"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    criteria = await request(
        http,
        "POST",
        "/api/v1/scoring-criteria",
        201,
        json={"job_description_id": job["id"], "content": RUBRIC},
        headers={"Idempotency-Key": str(uuid4())},
    )
    return job, criteria


async def test_requires_login(anonymous):
    for path in (BASE, ATTACHMENTS):
        assert (await anonymous.get(path)).status_code == 401
    assert (await anonymous.post(BASE, json=config())).status_code == 401


async def test_configuration_ownership(admin, other_client):
    path = await create(admin)
    assert await request(other_client, "GET", BASE) == []
    assert await attachments(other_client) == []
    own_path = await create(other_client)
    assert own_path != path
    assert (await admin.get(own_path)).status_code == 404
    assert (await request(other_client, "GET", own_path))["email"] == config()["email"]
    for method, target, kwargs in (
        ("GET", path, {}),
        ("PUT", path, {"json": config()}),
        ("DELETE", path, {}),
        ("GET", path + "/logs", {}),
        ("GET", path + "/latest-email", {}),
        ("POST", path + "/test", {}),
        ("POST", path + "/fetch", {}),
    ):
        assert (await other_client.request(method, target, **kwargs)).status_code == 404
    assert len(await request(other_client, "GET", BASE)) == 1
    assert len(await request(admin, "GET", BASE)) == 1
    mail.fetch.assert_not_called()
    mail.test_connection.assert_not_called()


async def test_validate_before_connecting(admin):
    for invalid in (
        {"password": ""},
        {"imap_security": "plain"},
        {"smtp_security": "none"},
        {"imap_port": 65536},
        {"interval_minutes": 0},
        {"interval_minutes": 1441},
        {"owner_id": str(uuid4())},
        {"enabled": False, "auto_fetch": True},
        {"job_titles": []},
        {"email": "无效地址"},
    ):
        await request(admin, "POST", BASE, 422, json=config(**invalid))
    assert await request(admin, "GET", BASE) == []
    mail.test_connection.assert_not_called()


async def test_disabled_and_duplicate_accounts(admin):
    path = await create(admin, enabled=False)
    await request(admin, "POST", BASE, 409, json=config(email="Inbox@example.com"))
    result = await request(admin, "POST", path + "/fetch", 409)
    assert result["code"] == "MAILBOX_DISABLED"
    mail.fetch.assert_not_called()
    assert (await admin.delete(path)).status_code == 204
    assert await create(admin) != path


async def test_preview_never_writes_files_or_evaluations(admin):
    path = await create(admin)
    assert await request(admin, "GET", path + "/latest-email") is None
    inbox(message())
    latest = await request(admin, "GET", path + "/latest-email")
    assert latest["subject"] == SUBJECT and latest["filenames"] == ["简历.txt"]
    assert latest["sender"] == "candidate@example.com"
    assert mail.fetch.await_args.kwargs["limit"] == 1
    inbox(mail.Incoming("2", b"", "未能下载"))
    assert (await request(admin, "GET", path + "/latest-email", 502))["code"] == "MAIL_READ"
    mail.fetch.side_effect = mail.MailError("MAIL_AUTH", "邮箱认证失败")
    assert (await request(admin, "GET", path + "/latest-email", 502))["code"] == "MAIL_AUTH"
    assert await attachments(admin) == []
    assert not originals()


async def test_credentials_stay_encrypted_and_test_result_persists(admin, db, caplog):
    data = config(smtp_host="smtp.example.com", smtp_security="starttls", smtp_port=587)
    path = await create(admin, **data)
    row = await db.get(Mailbox, UUID(path.split("/")[-1]))
    assert row.encrypted_password and SENTINEL not in row.encrypted_password
    assert (settings.mail_dir / ".inbox.key").stat().st_mode & 0o777 == 0o600
    result = await request(admin, "POST", path + "/test")
    assert result["connection_status"] == "connected" and result["last_test_at"]
    assert (await request(admin, "GET", BASE))[0]["connection_status"] == "connected"
    assert await request(admin, "GET", path) == result
    assert mail.test_connection.await_count == 2
    servers = [call.args[0] for call in mail.test_connection.await_args_list]
    assert {s.security for s in servers} == {"ssl", "starttls"}
    assert all(s.password == SENTINEL and SENTINEL not in repr(s) for s in servers)

    # 编辑非连接字段沿用原密码，不能拿留空的密码去连接一个新主机。
    data.pop("password")
    await request(admin, "PUT", path, json={**data, "interval_minutes": 1})
    for name, value in (("imap_host", "new.example.com"), ("email", "new@example.com")):
        await request(admin, "PUT", path, 422, json={**data, name: value})
    await request(admin, "POST", path + "/test")
    assert mail.test_connection.await_args.args[0].password == SENTINEL
    new_secret = uuid4().hex
    await request(admin, "PUT", path, json={**data, "password": new_secret})
    await request(admin, "POST", path + "/test")
    assert mail.test_connection.await_args.args[0].password == new_secret
    assert new_secret not in (await admin.get(BASE)).text
    assert SENTINEL not in caplog.text and new_secret not in caplog.text


async def test_transport_failures_are_persisted(admin, caplog):
    path = await create(admin, imap_security="starttls", imap_port=143)
    mail.test_connection.side_effect = mail.MailError("MAIL_AUTH", "授权码无效")
    result = await request(admin, "POST", path + "/test")
    assert result["connection_status"] == "error" and result["connection_message"]
    assert (await request(admin, "GET", BASE))[0]["connection_status"] == "error"
    mail.fetch.side_effect = mail.MailError("MAIL_TLS", "TLS 升级失败")
    failed = await request(admin, "POST", path + "/fetch")
    assert failed["status"] == "failed" and "TLS" in failed["message"]
    assert failed["saved"] == failed["evaluated"] == 0
    assert (await request(admin, "GET", path + "/logs"))[0] == failed
    assert not originals()
    assert SENTINEL not in caplog.text


async def test_missing_key_blocks_connections_until_reauthorised(admin, tmp_path):
    path = await create(admin)
    (tmp_path / ".inbox.key").rename(tmp_path / ".inbox.key.previous")
    error = await request(admin, "POST", path + "/test")
    assert error["connection_status"] == "error" and "密钥" in error["connection_message"]
    mail.test_connection.assert_not_called()
    updated = await request(admin, "PUT", path, json=config(password=uuid4().hex))
    assert updated["connection_status"] == "untested" and updated["last_test_at"] is None
    assert (await request(admin, "POST", path + "/test"))["connection_status"] == "connected"


async def test_manual_fetch_counts_files_and_deduplicates_at_message_level(admin, tmp_path):
    path = await create(admin)
    owner = (await admin.get("/api/v1/auth/me")).json()["id"]
    files = (("../相同名.txt", CV), ("相同名.txt", SECOND), ("头像.jpg", b"jpeg"))
    inbox(
        message(files=files),
        message("2", mid="unrelated", subject="其他主题"),
        message("3", mid="empty", files=()),
        found=601,
    )
    stats = await request(admin, "POST", path + "/fetch")
    assert stats["trigger"] == "manual" and stats["status"] == "success"
    assert stats["found"] == 601 and stats["scanned"] == 3
    assert stats["by_type"] == {"txt": 2}
    assert stats["saved"] == stats["evaluated"] == 2 and stats["failed"] == 0
    assert mail.fetch.await_args.kwargs["limit"] == 50
    assert (await request(admin, "GET", BASE))[0]["last_fetch_at"]
    rows = await attachments(admin)
    assert len(rows) == 2
    assert all("/" not in row["filename"] and row["status"] == "evaluated" for row in rows)
    assert len({row["evaluation_id"] for row in rows}) == 2
    paths = originals()
    assert {p.read_bytes() for p in paths} == {CV, SECOND}
    assert set(paths) == {tmp_path / owner / path.split("/")[-1] / r["id"] for r in rows}
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in paths)

    # UID 改变，但 Message-ID 未变。两份附件只能算一封重复邮件。
    inbox(message("77", files=files))
    repeated = await request(admin, "POST", path + "/fetch")
    assert repeated["duplicates"] == 1 and repeated["saved"] == repeated["evaluated"] == 0
    assert len(await attachments(admin)) == 2
    assert len(await request(admin, "GET", path + "/logs")) == 2
    assert len(await attachments(admin, size=1, page=2)) == 1


async def test_same_message_id_different_mailboxes_and_fallback_uid(admin):
    a = await create(admin)
    b = await create(admin, email="other@example.com")
    inbox(message(), message("2", mid=None))
    for path in (a, b):
        assert (await request(admin, "POST", path + "/fetch"))["evaluated"] == 2
        replay = await request(admin, "POST", path + "/fetch")
        assert replay["duplicates"] == 2 and replay["evaluated"] == 0
        rows = await attachments(admin, config_id=path.split("/")[-1])
        assert len(rows) == 2
    all_files = await attachments(admin)
    assert len({row["evaluation_id"] for row in all_files}) == 4
    inbox(message("3", mid=None))
    assert (await request(admin, "POST", a + "/fetch"))["evaluated"] == 1


async def test_only_mail_owner_can_read_original_and_evaluation(admin, other_client, db):
    # 另一账号先创建同名岗位并上传网页简历。邮箱评分不能借用该用户的岗位或标准。
    job, criteria = await prepare_position(other_client)
    web = await request(
        other_client,
        "POST",
        WEB,
        201,
        data={"job_description_id": job["id"]},
        files={"file": ("简历.txt", SECOND, "text/plain")},
    )
    assert web["criteria_id"] == criteria["id"]
    path = await create(admin)
    inbox(message())
    await request(admin, "POST", path + "/fetch")
    (row,) = await attachments(admin)
    ev = row["evaluation_id"]
    url = f"{EVALUATIONS}/{ev}"
    download = f"{ATTACHMENTS}/{row['id']}/file"
    detail = await request(admin, "GET", url)
    assert detail["status"] == "pending" and detail["mode"] == "demo"
    assert detail["resume_text"] == CV.decode() and detail["job_title"] == TITLE
    assert detail["criteria_content"] == screening_ai.DEFAULT_CRITERIA
    assert detail["criteria_id"] is None and detail["job_description_id"] != job["id"]
    assert (await admin.get(download)).content == CV

    owner = UUID((await admin.get("/api/v1/auth/me")).json()["id"])
    assert (await db.get(ResumeEvaluation, UUID(ev))).owner_id == owner
    assert (await db.get(MailAttachment, UUID(row["id"]))).owner_id == owner
    assert (await db.get(Mailbox, UUID(row["config_id"]))).owner_id == owner
    assert (await request(admin, "GET", f"{WEB}/{ev}"))["id"] == ev
    assert (await admin.get(f"{WEB}/{ev}/file")).content == CV
    assert (await other_client.post(f"{ATTACHMENTS}/{row['id']}/retry")).status_code == 404
    for target in (url, download):
        assert (await other_client.get(target)).status_code == 404
    for suffix in ("", "/file"):
        assert (await admin.get(f"{WEB}/{web['id']}{suffix}")).status_code == 404
        assert (await other_client.get(f"{WEB}/{ev}{suffix}")).status_code == 404
    assert (await admin.get(f"{EVALUATIONS}/{web['id']}")).status_code == 404

    # 更改历史角色记录不影响归属校验。
    await promote(other_client, db)
    for target in (url, download, f"{EVALUATIONS}/{web['id']}"):
        assert (await other_client.get(target)).status_code == 404
    assert await attachments(other_client) == []

    assert (await admin.delete(path)).status_code == 204
    assert await request(admin, "GET", BASE) == []
    assert (await admin.get(download)).content == CV
    assert (await request(admin, "GET", url))["id"] == ev
    db.expire_all()
    assert not (await db.get(Mailbox, UUID(row["config_id"]))).encrypted_password


async def test_delete_inbox_evaluation_preserves_original_and_dedup(client, other_client):
    # 仅配置岗位名和通用标准，没有实际 JD，评价也须能在简历筛选中处理。
    path = await create(client)
    inbox(message())
    assert (await request(client, "POST", path + "/fetch"))["evaluated"] == 1
    (row,) = await attachments(client)
    ev = row["evaluation_id"]
    target = f"{WEB}/{ev}"
    assert (await request(client, "GET", WEB))["items"][0]["id"] == ev
    assert (await request(client, "GET", target))["resume_text"] == CV.decode()
    assert (await client.get(target + "/file")).content == CV
    updated = await request(client, "PATCH", target + "/status", json={"status": "interview"})
    assert updated["status"] == "interview"
    assert (await other_client.delete(target)).status_code == 404
    assert (await client.delete(target)).status_code == 204
    for url in (target, f"{EVALUATIONS}/{ev}"):
        assert (await client.get(url)).status_code == 404
    (saved,) = await attachments(client)
    assert saved["id"] == row["id"] and saved["status"] == "evaluated"
    assert saved["evaluation_id"] is None
    attachment = f"{ATTACHMENTS}/{row['id']}"
    assert (await client.get(attachment + "/file")).content == CV
    assert (await client.post(attachment + "/retry")).status_code == 409
    replay = await request(client, "POST", path + "/fetch")
    assert replay["duplicates"] == 1 and replay["evaluated"] == 0
    assert (await request(client, "GET", WEB))["total"] == 0


async def test_uses_own_active_criteria_before_generic_consent(client):
    job, criteria = await prepare_position(client)
    path = await create(client)
    inbox(message())
    assert (await request(client, "POST", path + "/fetch"))["evaluated"] == 1
    (row,) = await attachments(client)
    detail = await request(client, "GET", f"{EVALUATIONS}/{row['evaluation_id']}")
    assert detail["job_description_id"] == job["id"] and detail["jd_content"] == job["content"]
    assert detail["criteria_id"] == criteria["id"] and detail["criteria_content"] == RUBRIC


async def test_partial_write_cleanup_and_refetch_only_missing_attachment(admin, monkeypatch):
    path = await create(admin)
    inbox(message(files=(("一.txt", CV), ("二.txt", SECOND))))
    write = mail_ingest._write

    def partial_write(row, data):
        if data == SECOND:
            write(row, data[:3])
            raise OSError("模拟磁盘写满")
        write(row, data)

    monkeypatch.setattr(mail_ingest, "_write", partial_write)
    evaluate = AsyncMock(wraps=screening_ai.evaluate_resume)
    monkeypatch.setattr(screening_ai, "evaluate_resume", evaluate)
    result = await request(admin, "POST", path + "/fetch")
    assert result["status"] == "partial" and result["failed"] == 1
    assert result["saved"] == result["evaluated"] == 1
    assert [p.read_bytes() for p in originals()] == [CV]
    (first,) = await attachments(admin)
    evaluate.assert_awaited_once()
    monkeypatch.setattr(mail_ingest, "_write", write)
    retry = await request(admin, "POST", path + "/fetch")
    assert retry["saved"] == retry["evaluated"] == 1 and retry["failed"] == 0
    assert {p.read_bytes() for p in originals()} == {CV, SECOND}
    assert first in await attachments(admin)
    assert evaluate.await_count == 2


async def test_failed_attachment_is_retryable_without_rescoring_siblings(admin, monkeypatch):
    path = await create(admin)
    inbox(message(files=(("一.txt", CV), ("二.txt", SECOND))))
    evaluate = screening_ai.evaluate_resume

    async def selective(resume_text, job_title, criteria_content):
        if resume_text == SECOND.decode():
            raise AppError(502, "EVALUATION_INVALID", "评分结果不完整")
        return await evaluate(resume_text, job_title, criteria_content)

    monkeypatch.setattr(screening_ai, "evaluate_resume", selective)
    result = await request(admin, "POST", path + "/fetch")
    assert result["status"] == "partial" and result["saved"] == 2
    assert result["failed"] == result["evaluated"] == 1
    rows = {row["filename"]: row for row in await attachments(admin)}
    first, second = rows["一.txt"], rows["二.txt"]
    assert first["evaluation_id"] and second["status"] == "failed"
    assert second["error"] and not second["evaluation_id"]

    monkeypatch.setattr(screening_ai, "evaluate_resume", AsyncMock(wraps=evaluate))
    assert (await request(admin, "POST", path + "/fetch"))["duplicates"] == 1
    screening_ai.evaluate_resume.assert_not_called()
    retry = f"{ATTACHMENTS}/{second['id']}/retry"
    repaired = await request(admin, "POST", retry)
    assert repaired["status"] == "evaluated" and repaired["evaluation_id"]
    assert repaired["id"] == second["id"] and repaired["evaluation_id"] != first["evaluation_id"]
    assert (await admin.post(retry)).status_code == 409
    screening_ai.evaluate_resume.assert_awaited_once()
    assert len(await attachments(admin)) == 2


async def test_unreadable_file_and_oversize_message_do_not_hide_success(admin):
    path = await create(admin)
    inbox(
        message(files=(("无效.pdf", b"not-pdf"), ("有效.txt", CV), ("空.docx", b""))),
        mail.Incoming("2", b"", "单封邮件超过 25 MiB，未下载"),
    )
    result = await request(admin, "POST", path + "/fetch")
    assert result["status"] == "partial" and result["failed"] == 3
    assert result["by_type"] == {"pdf": 1, "txt": 1, "docx": 1}
    assert result["evaluated"] == 1


async def test_unexpected_model_error_and_missing_original_never_report_success(
    admin, monkeypatch, caplog
):
    path = await create(admin)
    inbox(message())
    evaluate = AsyncMock(side_effect=RuntimeError(SENTINEL))
    monkeypatch.setattr(screening_ai, "evaluate_resume", evaluate)
    result = await request(admin, "POST", path + "/fetch")
    assert result["status"] == "failed" and result["failed"] == 1
    (row,) = await attachments(admin)
    assert row["status"] == "failed" and not row["evaluation_id"]
    (original,) = originals()
    original.rename(original.with_suffix(".missing"))
    target = f"{ATTACHMENTS}/{row['id']}"
    assert (await request(admin, "GET", target + "/file", 404))["code"] == "FILE_MISSING"
    retry = await request(admin, "POST", target + "/retry")
    assert retry["status"] == "failed" and "原件" in retry["error"]
    evaluate.assert_awaited_once()
    assert SENTINEL not in caplog.text


async def test_duplicate_job_title_never_defaults_to_first(client, monkeypatch):
    await prepare_position(client)
    await prepare_position(client)
    path = await create(client)
    inbox(message())
    evaluate = AsyncMock()
    monkeypatch.setattr(screening_ai, "evaluate_resume", evaluate)
    result = await request(client, "POST", path + "/fetch")
    assert result["status"] == "failed" and "同名" in result["message"]
    evaluate.assert_not_called()


async def test_matching_requires_unique_position_and_allowed_criteria(admin, monkeypatch):
    path = await create(admin, job_titles=[TITLE, "开发工程师"], use_default=False)
    evaluate = AsyncMock(wraps=screening_ai.evaluate_resume)
    monkeypatch.setattr(screening_ai, "evaluate_resume", evaluate)
    inbox(message())
    first = await request(admin, "POST", path + "/fetch")
    assert first["status"] == "failed" and first["failed"] == 1
    evaluate.assert_not_called()
    data = config(job_titles=[TITLE, "开发工程师"], use_default=True)
    await request(admin, "PUT", path, json=data)
    inbox(
        message("2", mid="none", subject="应聘", files=(("简历.txt", SECOND),)),
        message("3", mid="match", subject="应聘", files=(("简历.txt", CV),)),
        message("4", mid="ambiguous", subject="应聘数据分析师或开发工程师"),
    )
    second = await request(admin, "POST", path + "/fetch")
    assert second["status"] == "partial" and second["failed"] == 2 and second["evaluated"] == 1
    evaluate.assert_awaited_once()
    assert [r["job_title"] for r in await attachments(admin) if r["evaluation_id"]] == [TITLE]


async def test_manual_fetch_claim_blocks_concurrent_fetch(admin, other_client, monkeypatch, db):
    path = await create(admin)
    entered, resume = asyncio.Event(), asyncio.Event()

    async def pause(*args, **kwargs):
        entered.set()
        await resume.wait()
        return mail.Batch(1, 1, 0, [message()])

    mail.fetch.side_effect = pause
    evaluate = AsyncMock(wraps=screening_ai.evaluate_resume)
    monkeypatch.setattr(screening_ai, "evaluate_resume", evaluate)
    run = asyncio.create_task(admin.post(path + "/fetch"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert (await other_client.post(path + "/fetch")).status_code == 404
        busy = await asyncio.wait_for(admin.post(path + "/fetch"), timeout=5)
        assert busy.status_code == 409 and busy.json()["code"] == "MAILBOX_BUSY"
    finally:
        resume.set()
        result = await run
    assert result.json()["evaluated"] == 1
    evaluate.assert_awaited_once()
    (saved,) = await attachments(admin)
    owner = (await db.get(Mailbox, UUID(saved["config_id"]))).owner_id
    assert (
        await db.scalar(
            select(func.count())
            .select_from(ResumeEvaluation)
            .where(ResumeEvaluation.owner_id == owner)
        )
        == 1
    )


async def test_disabled_owner_skips_scheduled_fetch(client, db):
    path = await create(client, auto_fetch=True)
    box = await db.get(Mailbox, UUID(path.split("/")[-1]))
    owner = await db.get(User, box.owner_id)
    owner.is_active = False
    await db.commit()
    await mail_poll.poll_once(db.bind, datetime.now(UTC) + timedelta(minutes=6))
    mail.fetch.assert_not_called()
    assert (await client.post(path + "/fetch")).status_code == 401
    box.auto_fetch = False
    await db.commit()


@pytest.mark.parametrize("legacy_admin", [False, True])
async def test_poll_after_downtime_skips_gap_and_uid_replay(client, db, legacy_admin):
    if legacy_admin:
        await promote(client, db)
    path = await create(client, auto_fetch=True, interval_minutes=5)
    row = await db.get(Mailbox, UUID(path.split("/")[-1]))
    now = datetime.now(UTC)
    previous = now - timedelta(hours=2)
    row.last_poll_at = previous
    await db.commit()
    # 隔离服务器替身。上个周期有一封，停机期间两封，当前窗口一封。
    letters = [
        (previous - timedelta(minutes=1), message("1", mid="before")),
        (previous + timedelta(minutes=2), message("2", mid="missed-a")),
        (previous + timedelta(minutes=8), message("3", mid="missed-b")),
        (now - timedelta(minutes=1), message("4", mid=None)),
    ]

    async def recent(server, *, limit, since, previous):
        assert limit == 10
        skipped = sum(previous <= date < since for date, _ in letters)
        current = [item for date, item in letters if date >= since]
        return mail.Batch(len(current), len(current), skipped, current)

    mail.fetch.side_effect = recent
    await mail_poll.poll_once(db.bind, now)
    (log,) = await request(client, "GET", path + "/logs")
    assert log["trigger"] == "scheduled" and log["status"] == "success"
    assert log["skipped"] == 2 and log["saved"] == log["evaluated"] == 1
    assert mail.fetch.await_args.kwargs["since"] == now - timedelta(minutes=5)
    assert mail.fetch.await_args.kwargs["previous"] == previous
    await mail_poll.poll_once(db.bind, now + timedelta(minutes=4))
    mail.fetch.assert_awaited_once()
    # 下一轮重复返回同一个无 Message-ID 的 UID，检验数据库判重。
    mail.fetch.side_effect = None
    inbox(message("4", mid=None))
    await mail_poll.poll_once(db.bind, now + timedelta(minutes=5))
    second = (await request(client, "GET", path + "/logs"))[0]
    assert second["duplicates"] == 1 and second["evaluated"] == 0
    assert len(await attachments(client)) == 1
    assert (await client.delete(path)).status_code == 204
    await mail_poll.poll_once(db.bind, now + timedelta(hours=1))
    assert mail.fetch.await_count == 2


async def test_restart_recovers_only_interrupted_log_and_pending_original(admin, db):
    path = await create(admin)
    box = await db.get(Mailbox, UUID(path.split("/")[-1]))
    inbox(message())
    completed = await request(admin, "POST", path + "/fetch")
    (done,) = await attachments(admin)
    # 模拟中断发生在原件写入之后、模型回写之前。
    log = FetchLog(config_id=box.id, owner_id=box.owner_id, trigger="manual", status="running")
    db.add(log)
    pending = await mail_ingest._store(
        db, box, "a" * 64, 1, SUBJECT, "中断的简历.txt", SECOND, "b" * 64
    )
    await mail_poll.recover(db.bind)
    logs = {item["id"]: item for item in await request(admin, "GET", path + "/logs")}
    assert logs[completed["id"]] == completed
    assert logs[str(log.id)]["status"] == "failed"
    rows = await attachments(admin)
    assert done in rows
    interrupted = next(r for r in rows if r["id"] == str(pending.id))
    assert interrupted["status"] == "failed" and not interrupted["evaluation_id"]
    retry = f"{ATTACHMENTS}/{pending.id}/retry"
    assert (await request(admin, "POST", retry))["status"] == "evaluated"
    mail.fetch.assert_awaited_once()


async def test_changed_mime_structure_cannot_replay_a_message(admin):
    path = await create(admin)
    inbox(message())
    assert (await request(admin, "POST", path + "/fetch"))["evaluated"] == 1
    inbox(message("77", files=(("first.txt", SECOND), ("again.txt", CV))))
    log = await request(admin, "POST", path + "/fetch")
    assert log["duplicates"] == 1 and log["evaluated"] == log["saved"] == 0
    assert len(await attachments(admin)) == 1


async def test_unhandled_connection_error_is_recorded_without_raw_message(admin):
    path = await create(admin)
    mail.fetch.side_effect = OSError(SENTINEL)
    log = await request(admin, "POST", path + "/fetch")
    assert log["status"] == "failed" and log["message"]
    assert (await request(admin, "GET", path + "/logs"))[0] == log
