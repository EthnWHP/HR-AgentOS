"""M12 Chrome 验收。独立临时库，LIVE_STATS=1 才向 Dify、百炼发送合成输入。"""

import asyncio
import csv
import hashlib
import os
import secrets
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from argon2 import PasswordHasher
from conftest import OFFLINE_API_KEYS
from sqlalchemy import select
from sqlalchemy.orm import undefer

from app.core.config import settings
from app.models.identity import Role, User
from app.models.interview import Interview
from app.models.recruitment import JobDescription, ScoringCriteria
from app.models.screening import ResumeEvaluation

ROOT = Path(__file__).resolve().parents[3]
TRANSCRIPT = "docs/examples/interview/transcript.txt"
CONFIG = """import base from './playwright.config'
export default {
  ...base,
  outputDir: 'test-results/m12-' + process.env.DIFY_MODE,
  use: { ...base.use, baseURL: 'http://127.0.0.1:3017' },
  webServer: [
    {
      command: 'cd ../backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8017 --no-access-log',
      url: 'http://127.0.0.1:8017/api/v1/readyz',
    },
    {
      command: `node --input-type=module -e "import {createServer} from 'vite';const v=await createServer({server:{watch:null,hmr:false,host:'127.0.0.1',port:3017,strictPort:true,proxy:{'/api':{target:'http://127.0.0.1:8017'}}}});await v.listen()"`,
      url: 'http://127.0.0.1:3017',
    },
  ],
}
"""


def run_browser(env):
    frontend = ROOT / "frontend"
    with tempfile.NamedTemporaryFile(
        "w", dir=frontend, prefix="local-e2e-", suffix=".config.ts"
    ) as config:
        config.write(CONFIG)
        config.flush()
        result = subprocess.run(
            ["npm", "run", "e2e", "--", "--config", config.name, "e2e/stats.spec.ts"],
            cwd=frontend,
            env=env,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        output = result.stdout
        for value in (
            env["M12_PASSWORD"],
            env["M12_ADMIN_PASSWORD"],
            env["DATABASE_URL"],
            *(getattr(settings, k) for k in type(settings).model_fields if k.endswith("_api_key")),
        ):
            if value:
                output = output.replace(value, "[已隐藏]")
        print(output, flush=True)
        result.check_returncode()


async def test_browser_stats(database_url, db, tmp_path):
    live = os.getenv("LIVE_STATS") == "1"
    if live:
        assert settings.dify_api_key and settings.llm_api_key, "请先配置 Dify 和百炼"
    mode = "live" if live else "demo"
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "KNOWLEDGE_DIR": str(tmp_path / "kb"),
        "MAIL_DIR": str(tmp_path / "mail"),
        "MAIL_SENDER_PASSWORD": "",
        "TENCENT_MEETING_TOKEN": "",
        "DIFY_MODE": mode,
        "KNOWLEDGE_MODE": mode,
        "EMBEDDING_MODE": mode,
        "COOKIE_SECURE": "false",
        "NO_PROXY": "127.0.0.1,localhost",
        "M12_ISOLATED": "1",
        "M12_USERNAME": "stats_" + uuid4().hex[:12],
        "M12_PASSWORD": secrets.token_urlsafe(20),
        "M12_CSV": str(tmp_path / "stats.csv"),
    }
    if not live:
        env.update(OFFLINE_API_KEYS)
    # 临时库中模拟历史 admin 账号，验证两种账号入口相同且数据互相隔离。
    admin = "stats_admin_" + uuid4().hex[:12]
    env.update(M12_ADMIN=admin, M12_ADMIN_PASSWORD=secrets.token_urlsafe(20))
    db.add(
        User(
            username=admin,
            email=admin + "@example.com",
            roles=[await db.scalar(select(Role).filter_by(name="admin"))],
            hashed_password=PasswordHasher().hash(env["M12_ADMIN_PASSWORD"]),
        )
    )
    await db.commit()
    print("M12 Chrome", mode, "意图模型", settings.llm_model if live else "离线规则")
    for source in ("docs/examples/screening/resume.txt", TRANSCRIPT):
        print(
            "本地样例文件",
            source,
            "SHA256",
            hashlib.sha256((ROOT / source).read_bytes()).hexdigest(),
        )
    await asyncio.to_thread(run_browser, env)

    # 独立回读，不通过统计服务生成预期值，也不依赖前端的显示结果。
    owner = await db.scalar(select(User.id).where(User.username == env["M12_USERNAME"]))
    assert owner
    job = (await db.scalars(select(JobDescription).where(JobDescription.owner_id == owner))).one()
    standard = (
        await db.scalars(select(ScoringCriteria).where(ScoringCriteria.owner_id == owner))
    ).one()
    resume = (
        await db.scalars(
            select(ResumeEvaluation)
            .options(undefer(ResumeEvaluation.file_bytes))
            .where(ResumeEvaluation.owner_id == owner)
        )
    ).one()
    assert resume.job_description_id == standard.job_description_id == job.id
    assert resume.criteria_id == standard.id and standard.status == "active"
    assert resume.jd_content == job.content and resume.criteria_content == standard.content
    assert resume.mode == mode and resume.status == "interview"
    assert resume.file_bytes == (ROOT / "docs/examples/screening/resume.txt").read_bytes()
    interview = (await db.scalars(select(Interview).where(Interview.owner_id == owner))).one()
    assert interview.resume_evaluation_id == resume.id and not interview.cancelled
    assert interview.plan_id is None and interview.meeting is None
    assert interview.analysis_status == "completed" and interview.evaluation
    assert interview.evaluation["mode"] == mode and interview.evaluation["total_score"] is not None
    assert interview.transcript == (ROOT / TRANSCRIPT).read_text(encoding="utf-8").strip()
    print(
        "PostgreSQL 回读岗位 1、已启用标准 1、简历 1、本地面试分析 1，简历评分", resume.total_score
    )
    await asyncio.to_thread(check_export, Path(env["M12_CSV"]), job, resume)


def check_export(path, job, resume):
    # 导出时仍为待定，排期与分析是后续操作，不应出现在该快照。
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    metrics = {r[1]: r[2:5] for r in rows if r and r[0] == "指标"}
    assert metrics == {
        "新增岗位": ["1", "0", "1"],
        "简历评价": ["1", "0", "1"],
        "安排面试": ["0", "0", "0"],
        "新增会话": ["0", "0", "0"],
    }
    assert [row[2:4] for row in rows if row and row[0] == "招聘漏斗"] == [
        ["1", "1"],
        ["0", "1"],
        ["0", "1"],
        ["0", "1"],
    ]
    daily = [r for r in rows if r and r[0] == "趋势"]
    assert len(daily) == 7
    start = date.fromisoformat(daily[0][1])
    shanghai = ZoneInfo("Asia/Shanghai")
    for offset, row in enumerate(daily):
        day = start + timedelta(days=offset)
        assert row[1] == day.isoformat()
        assert [int(n) for n in row[2:]] == [
            int(record.created_at.astimezone(shanghai).date() == day) for record in (job, resume)
        ]
    assert [sum(int(row[i]) for row in daily) for i in (2, 3)] == [1, 1]
    score = resume.total_score
    band = "high" if score >= 80 else "middle" if score >= 60 else "low"
    distribution = {r[1]: r[3:] for r in rows if r and r[0] == "分档"}
    assert distribution.keys() == {"high", "middle", "low"}
    for key, (count, total, percent) in distribution.items():
        assert int(count) == int(key == band) and int(total) == 1
        assert float(percent) == (100 if key == band else 0)
    print("待定阶段 CSV 四项指标、七天逐日趋势、三个分档及漏斗校验通过，命中分档", band)
