# 本地全栈部署与验证

这份指南启动 Vue、FastAPI 与 PostgreSQL，适合检查真实数据的写入和回读。建议先在一份干净的副本运行默认离线模式。下列命令是从项目根目录开始的复现步骤，采用 macOS 或 Linux 终端。

## 1 · 启动服务

准备 Docker Compose、uv、Python 3.11、Node.js 20.19+ 或 22.12+。首次需要拉取镜像与依赖。默认使用本机端口 55436、8000 和 3000。如已有同名 Compose 实例，先确认数据卷、凭据和端口归属，避免用新配置连接旧环境。

**终端一** 启动数据库并升级到当前迁移。

```sh
python3.11 scripts/init_env.py
docker compose config --quiet
docker compose up -d --wait db
cd backend
uv sync --locked --python 3.11
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

**终端二** 安装锁定版本并启动工作台。

```sh
cd frontend
npm ci
npm run dev
```

在浏览器打开 `http://127.0.0.1:3000`，点击「创建本地账号」。首次运行没有内置密码。[初始化脚本](../../scripts/init_env.py)从[环境模板](../../.env.example)生成随机数据库密码与 JWT 密钥，已存在的 `.env` 会原样保留。若沿用旧配置，先确认是否开启外部服务。

## 2 · 分层验证

另开终端检查服务。健康检查应返回 `ok`，就绪检查应显示数据库与扩展正常、迁移为 `0010`、检查点可用。

```sh
curl -fsS http://127.0.0.1:8000/api/v1/healthz
curl -fsS http://127.0.0.1:3000/api/v1/readyz
```

按[四条演练路线](../product/03-business-workflows.md)操作。最小验收是新建一个岗位和评分标准，刷新并读回关联版本，再用合成简历查看评价。若需要接口字段，可在本机打开 `http://127.0.0.1:8000/docs`。

以下为离线回归示例。后端集成测试在同一 PostgreSQL 实例建立随机临时库并在结束时移除，要求有建库权限。请仅使用本地测试实例。浏览器测试依赖本机 Chrome 与正在运行的离线工作台，会产生测试账号与数据。

```sh
(cd backend && KNOWLEDGE_MODE=demo EMBEDDING_MODE=demo DIFY_MODE=demo \
  DIFY_API_KEY='' LLM_API_KEY='' KNOWLEDGE_API_KEY='' EMBEDDING_API_KEY='' \
  RERANK_API_KEY='' DASHSCOPE_ASR_API_KEY='' TENCENT_MEETING_TOKEN='' \
  .venv/bin/pytest -q --cov=app --cov-fail-under=80)
(cd frontend && npm run lint && npm run coverage && npm run build)
(cd frontend && npm run e2e -- e2e/recruitment.spec.ts e2e/screening.spec.ts e2e/interviews.spec.ts)
```

## 3 · 按功能启用真实服务

根目录 `.env` 仅本机使用，同名环境变量优先。编辑后重启后端。每项凭据独立配置，请勿将密钥、附件及业务数据提交到仓库。外部服务可能计费并接收相应业务材料，仅使用获得授权的脱敏数据。仓库不附带语音样本或识别结果。可选的真实转写验收需要在本机设置 `SYNTHETIC_INTERVIEW_MP3`（已获授权的合成录音绝对路径）和 `SYNTHETIC_INTERVIEW_SHA256`（小写十六进制摘要）。测试会将音频发往外部转写服务。样本应包含口述的面试官与候选人角色，前 15 秒涉及数据分析和指标，全稿不少于 800 字，至少三组问答。默认测试只用文字材料。

| 入口 | 需要配置的内容 |
| --- | --- |
| 招聘、考试、面试评价 | 在线模式需要兼容的 Dify 应用。先按[接口契约](../../dify/README.md)自行创建或接入有权使用的兼容应用，完成发布并创建应用密钥。后端设 `DIFY_MODE=live`，填写含 `/v1` 的 `DIFY_BASE_URL` 和 `DIFY_API_KEY` |
| Agent 及邮件起草 | `KNOWLEDGE_MODE=live`，配置 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY` |
| 制度改写、核验与回答 | 使用同一 `KNOWLEDGE_MODE` 开关，独立配置 `KNOWLEDGE_BASE_URL`、`KNOWLEDGE_MODEL`、`KNOWLEDGE_API_KEY` |
| 文档与查询向量 | `EMBEDDING_MODE=live`、`EMBEDDING_BASE_URL`、`EMBEDDING_MODEL`、`EMBEDDING_API_KEY`。维度需匹配 1024，更换模型后重新生成向量 |
| 可选重排 | `RERANK_ENABLED=true`，配置完整 HTTPS 地址 `RERANK_BASE_URL`、`RERANK_MODEL` 与 `RERANK_API_KEY`。真实问答模式才调用远端 |
| 音视频转写 | 安装 FFmpeg，配置 `DASHSCOPE_ASR_API_KEY` 和 `DASHSCOPE_ASR_MODEL`。建议设置 `DASHSCOPE_ASR_OWNER_ID`，留空时登录账号均可使用已配置的转写 |
| 腾讯会议 | `TENCENT_MEETING_TOKEN` 和 `TENCENT_MEETING_OWNER_ID` 同时配置。本人 UUID 可在登录后通过 `/api/v1/auth/me` 查看 |
| 邮箱 | IMAP 在工作台单独配置。发信另填 `MAIL_SMTP_*`、`MAIL_SENDER`、`MAIL_SENDER_PASSWORD` 和 `MAIL_SENDER_USERS`。授权名单留空禁发 |

三个模型模式开关不控制会议、邮箱和转写。离线体验时请保持这些集成未配置。需要测试邮箱轮询时只运行一个后端进程。

## 4 · 常见问题与停止

- **数据库连接失败**。核对[Compose](../../compose.yaml)的分项配置。设置 `DATABASE_URL` 时应用和迁移优先使用它，Compose 仍按分项运行。改动环境变量不会修改已有卷内的密码。
- **接口可达但就绪失败**。检查 Alembic 是否升级到头，数据库是否具备 `vector` 和 `pg_trgm`，随后重启后端初始化检查点。
- **文档无法抽取**。优先使用 TXT、Markdown 或带文字层的 PDF。旧式 DOC 简历在 macOS 依赖 textutil，在 Linux 依赖 antiword。扫描件尚未接入 OCR。
- **停止与保留数据**。两个终端分别按 Ctrl+C，在根目录执行 `docker compose stop db`。备份时同时保留数据库、`KNOWLEDGE_DIR` 与 `MAIL_DIR` 中的文件和所需加密密钥。

默认开发服务仅绑定本机。`COOKIE_SECURE=false` 适用于本机 HTTP。不要直接将开发服务暴露到公网。
