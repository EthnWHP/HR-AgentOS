"""在隔离库中回归招聘与知识库侧栏，避免浏览器测试在日常库注册账号。"""

import os
import subprocess
import tempfile
from pathlib import Path

from conftest import OFFLINE_API_KEYS

CONFIG = """import base from './playwright.config'
export default {
  ...base,
  outputDir: 'test-results/navigation',
  use: { ...base.use, baseURL: 'http://127.0.0.1:3018' },
  webServer: [
    {
      command: 'cd ../backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8018 --no-access-log',
      url: 'http://127.0.0.1:8018/api/v1/readyz',
    },
    {
      command: `node --input-type=module -e "import {createServer} from 'vite';const v=await createServer({server:{watch:null,hmr:false,host:'127.0.0.1',port:3018,strictPort:true,proxy:{'/api':{target:'http://127.0.0.1:8018'}}}});await v.listen()"`,
      url: 'http://127.0.0.1:3018',
    },
  ],
}
"""


def test_browser_navigation(database_url, tmp_path):
    frontend = Path(__file__).resolve().parents[3] / "frontend"
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "KNOWLEDGE_DIR": str(tmp_path / "knowledge"),
        "MAIL_DIR": str(tmp_path / "mail"),
        "DIFY_MODE": "demo",
        "EMBEDDING_MODE": "demo",
        "KNOWLEDGE_MODE": "demo",
        "RERANK_ENABLED": "false",
        **OFFLINE_API_KEYS,
        "TENCENT_MEETING_TOKEN": "",
        "COOKIE_SECURE": "false",
        "LIVE_E2E": "0",
        "SYNTHETIC_INTERVIEW_MP3": "",
        "NO_PROXY": "127.0.0.1,localhost",
    }
    specs = ["recruitment", "screening", "interviews", "knowledge"]
    with tempfile.NamedTemporaryFile(
        "w", dir=frontend, prefix="local-e2e-", suffix=".config.ts"
    ) as config:
        config.write(CONFIG)
        config.flush()
        subprocess.run(
            ["npm", "run", "e2e", "--", "--config", config.name]
            + [f"e2e/{name}.spec.ts" for name in specs],
            cwd=frontend,
            env=env,
            check=True,
        )
