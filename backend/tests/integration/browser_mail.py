"""M11 浏览器联调。真实模型须显式启用，IMAP 和 SMTP 始终限定到本机 TLS 夹具。"""

import asyncio
import os
import secrets
import subprocess
import tempfile
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime
from pathlib import Path
from uuid import uuid4

from argon2 import PasswordHasher
from conftest import OFFLINE_API_KEYS
from mailbox_fixture import Mailbox
from sqlalchemy import select

from app.core.config import settings
from app.models.identity import Role, User
from app.models.mail import MailAttachment, MailSubmission
from app.models.mail import Mailbox as Account
from app.models.screening import ResumeEvaluation

ROOT = Path(__file__).resolve().parents[3]
CONFIG = """import base from './playwright.config'
export default {
  ...base,
  use: { ...base.use, baseURL: 'http://127.0.0.1:3016' },
  webServer: [
    {
      command: 'cd ../backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8016 --no-access-log',
      url: 'http://127.0.0.1:8016/api/v1/readyz',
    },
    {
      command: `node --input-type=module -e "import {createServer} from 'vite';const v=await createServer({server:{port:3016,strictPort:true,proxy:{'/api':{target:'http://127.0.0.1:8016'}}}});await v.listen()"`,
      url: 'http://127.0.0.1:3016',
    },
  ],
}
"""


def application(recipient: str) -> bytes:
    mail = EmailMessage()
    mail["From"] = "candidate@example.com"
    mail["Date"] = format_datetime(datetime.now(UTC))
    mail["To"] = recipient
    mail["Message-ID"] = f"<{uuid4()}@example.com>"
    mail["Subject"] = "应聘数据分析师 · 林清禾简历"
    mail.set_content("请查收我的简历附件。")
    mail.add_attachment(
        (ROOT / "docs/examples/screening/resume.txt").read_bytes(),
        maintype="text",
        subtype="plain",
        filename="林清禾简历.txt",
    )
    return mail.as_bytes(policy=policy.SMTP)


def run_browser(env):
    frontend = ROOT / "frontend"
    with tempfile.NamedTemporaryFile(
        "w", dir=frontend, prefix="local-e2e-", suffix=".config.ts"
    ) as config:
        config.write(CONFIG)
        config.flush()
        result = subprocess.run(
            ["npm", "run", "e2e", "--", "--config", config.name, "e2e/mail.spec.ts"],
            cwd=frontend,
            env=env,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        # 浏览器操作超时可能包含输入值，转发前移除临时口令。
        output = result.stdout
        for key in (
            "M11_ADMIN_PASSWORD",
            "M11_USER_PASSWORD",
            "MAIL_SENDER_PASSWORD",
            "DATABASE_URL",
        ):
            output = output.replace(env[key], "[已隐藏]")
        print(output, flush=True)
        result.check_returncode()


async def test_browser_mail(database_url, db, tmp_path):
    live = os.getenv("LIVE_MAIL") == "1"
    if live:
        assert settings.dify_api_key and settings.llm_api_key, "请先配置 Dify 和百炼"
    mode = "live" if live else "demo"
    marker = tmp_path / "confirmed"

    class Capture(list):
        premature = False

        def append(self, item):
            # 只有 Playwright 即将点击专用发送按钮时才写入标记。
            self.premature |= not marker.exists()
            super().append(item)

    with Mailbox(tmp_path) as box, tempfile.TemporaryDirectory(dir=tmp_path) as mail_dir:
        assert box.host == "127.0.0.1"
        box.sent = Capture()
        box.add(application(box.username))
        env = {
            **os.environ,
            "DATABASE_URL": database_url,
            "KNOWLEDGE_DIR": str(tmp_path / "kb"),
            "MAIL_DIR": mail_dir,
            "MAIL_SMTP_HOST": box.host,
            "MAIL_SMTP_PORT": str(box.smtp_port),
            "MAIL_SMTP_SECURITY": "ssl",
            "MAIL_SENDER": box.username,
            "MAIL_SENDER_PASSWORD": box.password,
            "M11_IMAP_PORT": str(box.imap_port),
            "M11_CONFIRM_MARKER": str(marker),
            "M11_ISOLATED": "1",
            "SSL_CERT_FILE": box.ca_file,
            "EMBEDDING_MODE": mode,
            "DIFY_MODE": mode,
            "KNOWLEDGE_MODE": mode,
            "TENCENT_MEETING_TOKEN": "",
            "COOKIE_SECURE": "false",
            "NO_PROXY": "127.0.0.1,localhost",
        }
        if not live:
            env.update(OFFLINE_API_KEYS)
        # 两种历史角色均可管理本人的收件箱，仅第二个账号获独立 SMTP 发信授权。
        identities = {}
        for role_name in ("admin", "user"):
            prefix = "M11_" + role_name.upper()
            username = "mail_" + role_name + "_" + uuid4().hex[:12]
            password = secrets.token_urlsafe(20)
            role = await db.scalar(select(Role).where(Role.name == role_name))
            user = User(
                id=uuid4(),
                username=username,
                email=username + "@example.com",
                roles=[role],
                hashed_password=PasswordHasher().hash(password),
            )
            db.add(user)
            identities[role_name] = user.id
            env[prefix] = username
            env[prefix + "_PASSWORD"] = password
            if role_name == "user":
                env["MAIL_SENDER_USERS"] = str(user.id)
        await db.commit()
        await asyncio.to_thread(run_browser, env)
        assert not box.sent.premature
        assert len(box.sent) == 1
        submitted = BytesParser(policy=policy.default).parsebytes(box.sent[0])
        assert submitted["From"] == box.username
        assert submitted["To"] == "candidate@example.com"
        assert submitted["Subject"] == "数据分析师面试邀请（已核对）"
        assert "邮件已人工核对" in submitted.get_body().get_content()
        attachment, evaluation, account = (
            await db.execute(
                select(MailAttachment, ResumeEvaluation, Account)
                .join(ResumeEvaluation, ResumeEvaluation.id == MailAttachment.evaluation_id)
                .join(Account, Account.id == MailAttachment.config_id)
                .where(MailAttachment.owner_id == identities["admin"])
            )
        ).one()
        assert evaluation.owner_id == account.owner_id == identities["admin"]
        protected = (
            bool(account.encrypted_password) and box.password not in account.encrypted_password
        )
        assert protected, "授权码未加密"
        path = Path(mail_dir) / str(account.owner_id) / str(account.id) / str(attachment.id)
        assert path.read_bytes() == (ROOT / "docs/examples/screening/resume.txt").read_bytes()
        assert (
            await db.scalars(
                select(MailSubmission.status).where(MailSubmission.owner_id == identities["user"])
            )
        ).all() == ["submitted"]
        print("本机 TLS SMTP 捕获：确认前 0 封，确认与重复点击后共 1 封，主题和正文核对通过")
