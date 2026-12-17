"""为当前工作台生成本机配置，不覆盖现有文件，不输出密钥。"""

import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
config = (root / ".env.example").read_text()
for name in ("JWT_SECRET", "DATABASE_PASSWORD"):
    config = config.replace(f"\n{name}=\n", f"\n{name}={secrets.token_hex(32)}\n")
try:
    with os.fdopen(os.open(root / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(config)
    print("已生成 .env")
except FileExistsError:
    print("已保留现有 .env")
