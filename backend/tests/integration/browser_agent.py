"""M05 浏览器验收。临时业务库、检查点和文档目录，真实 Dify 和百炼需显式启用。"""

import os
import subprocess
import tempfile
from pathlib import Path

from conftest import OFFLINE_API_KEYS

from app.core.config import settings

CONFIG = """import base from './playwright.config'
export default {
  ...base,
  use: { ...base.use, baseURL: 'http://127.0.0.1:3015' },
  webServer: [
    {
      command: 'cd ../backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8015 --no-access-log',
      url: 'http://127.0.0.1:8015/api/v1/readyz',
    },
    {
      command: `node --input-type=module -e "import {createServer} from 'vite';const v=await createServer({server:{port:3015,proxy:{'/api':{target:'http://127.0.0.1:8015'}}}});await v.listen()"`,
      url: 'http://127.0.0.1:3015',
    },
  ],
}
"""


def test_browser_agent(database_url, tmp_path):
    live = os.getenv("LIVE_AGENT") == "1"
    if live:
        assert (
            settings.dify_api_key
            and settings.knowledge_api_key
            and settings.embedding_api_key
            and settings.llm_api_key
            and settings.rerank_api_key
        ), "请先配置 Dify 和百炼"
    mode = "live" if live else "demo"
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "KNOWLEDGE_DIR": str(tmp_path),
        "EMBEDDING_MODE": mode,
        "DIFY_MODE": mode,
        "KNOWLEDGE_MODE": mode,
        "RERANK_ENABLED": "true" if live else "false",
        "TENCENT_MEETING_TOKEN": "",
        "COOKIE_SECURE": "false",
        "NO_PROXY": "127.0.0.1,localhost",
        "AGENT_E2E_ISOLATED": "1",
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
            ["npm", "run", "e2e", "--", "--config", config.name, "e2e/agent.spec.ts"],
            cwd=frontend,
            env=env,
            check=True,
        )
    assert not any(path.is_file() for path in tmp_path.rglob("*"))
