# Dify 接口契约

HR-AgentOS 通过 Dify 应用接口执行招聘、考试和面试分析任务。在线模式需要自行配置兼容的应用。无需导入文件即可运行[静态演示](../guide/README.md)或[离线业务系统](../docs/deployment/07-deployment.md)。

## 两种运行方式

- 保持 `DIFY_MODE=demo` 时，后端在本地处理招聘、考试及面试任务。知识库、邮箱、转写与会议使用独立配置。
- 需要在线生成时，自行创建或选用有权使用的兼容应用。在本机 `.env` 中配置 `DIFY_MODE=live`、以 `/v1` 结尾的 `DIFY_BASE_URL` 和专用的 `DIFY_API_KEY`，重启后端。请仅使用合成材料进行首次验证。

## 请求与响应

[服务端适配器](../backend/app/adapters/dify.py)向 `DIFY_BASE_URL` 下的 `/chat-messages` 发送 POST 请求，通过 Bearer 令牌鉴权。每次请求携带 `query`、`user`、空的 `conversation_id`、`response_mode` 和 `inputs`。其中 `inputs.type` 为整数，其他字段见表。任务的正文约束由对应业务服务定义。

| type | 用途 | 附加输入 | 返回要求 |
| --- | --- | --- | --- |
| 1 | 解析岗位需求或生成 JD | 无 | 解析时阻塞返回 JSON，包含 job_title、location、salary、experience、education 五个字符串字段。生成时流式返回 JD 正文 |
| 2 | 生成评分标准 | 无 | 流式正文，明确总分 100 分和分项权重 |
| 3 | 评价简历 | jianli、jobName | 阻塞返回 JSON，含 total_score 和非空 evaluation_metrics |
| 4 | 面试方案 | jianli、jd | 流式返回方案正文 |
| 5 | 解析出题需求或生成试卷 | 仅生成时传 fileContent | 解析时阻塞返回题型、题数和总分。生成时流式返回逐题文本 |
| 6 | 主观题判分 | 无 | 阻塞返回单题数值分数 |
| 7 | 面试分析 | 无 | 阻塞返回符合面试服务校验的结构化结果 |

`blocking` 返回 JSON，正文位于 `answer` 字符串中。`streaming` 按 SSE 发送消息增量，使用 `message_end` 或 `[DONE]` 标记结束。所有任务先经服务端校验。请分别核对[岗位生成](../backend/app/services/generation.py)、[简历筛选](../backend/app/services/screening_ai.py)、[培训考试](../backend/app/services/exam_ai.py)和[面试分析](../backend/app/services/interview_ai.py)中的字段和格式。

## 验证顺序

先按部署手册生成本地配置并安装后端依赖，再在仓库根目录执行离线契约测试。

```sh
(cd backend && .venv/bin/pytest -q tests/contract)
```

离线测试使用模拟响应。接入自己的应用后，先解析一条缺少薪资的需求，确认缺失项为空。补齐薪资再生成 JD，确认结果为可编辑正文。保存岗位和评分标准，刷新后核对版本及关联。两个动作都使用 type 1，解析和生成必须分别验证。
