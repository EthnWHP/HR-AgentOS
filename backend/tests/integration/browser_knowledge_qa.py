"""用项目的临时数据库 fixture 在独立端口运行 Chrome 问答验收，无需改动工作台数据。"""

import os
import subprocess
import tempfile
from pathlib import Path

from conftest import OFFLINE_API_KEYS

from app.core.config import settings

# 由 Playwright 管理两个临时服务，测试结束后自动停止。两个服务均只绑定本机。
CONFIG = """import base from './playwright.config'
export default {
  ...base,
  use: { ...base.use, baseURL: 'http://127.0.0.1:3011' },
  webServer: [
    {
      command: 'cd ../backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8011 --no-access-log',
      url: 'http://127.0.0.1:8011/api/v1/readyz',
    },
    {
      command: `node --input-type=module -e "import {createServer} from 'vite';const v=await createServer({server:{port:3011,proxy:{'/api':{target:'http://127.0.0.1:8011'}}}});await v.listen()"`,
      url: 'http://127.0.0.1:3011',
    },
  ],
}
"""


def test_browser_knowledge_qa(database_url, tmp_path):
    live = os.environ.get("LIVE_KNOWLEDGE") == "1"
    mode = "live" if live else "demo"
    if live:
        assert (
            settings.knowledge_api_key and settings.embedding_api_key and settings.rerank_api_key
        ), "真实验收需在后端配置百炼凭据"
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "KNOWLEDGE_DIR": str(tmp_path),
        "EMBEDDING_MODE": mode,
        "KNOWLEDGE_MODE": mode,
        "RERANK_ENABLED": "true" if live else "false",
        "DIFY_MODE": "demo",
        "DIFY_API_KEY": "",
        "TENCENT_MEETING_TOKEN": "",
        "LIVE_E2E": "1" if live else "0",
        "NO_PROXY": "127.0.0.1,localhost",
    }
    if not live:
        env.update(OFFLINE_API_KEYS)
    frontend = Path(__file__).resolve().parents[3] / "frontend"
    with tempfile.NamedTemporaryFile(
        "w", dir=frontend, prefix="local-e2e-", suffix=".config.ts"
    ) as config:
        config.write(CONFIG)
        config.flush()
        subprocess.run(
            ["npm", "run", "e2e", "--", "--config", config.name, "e2e/knowledge-qa.spec.ts"],
            env=env,
            cwd=frontend,
            check=True,
        )
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
