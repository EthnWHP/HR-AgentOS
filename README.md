<div align="center">
<img src="guide/assets/mark.svg" width="64" alt="HR-AgentOS">

# HR-AgentOS · 人力资源 AI 工作台

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

把岗位要求、简历证据、面试评价和制度依据放在同一个工作台。

**[在线体验](https://ethnwhp.github.io/HR-AgentOS/demo/index.html#/dashboard)　·　[快速开始](#快速开始)　·　[产品导览](guide/README.md)　·　[产品需求](docs/product/PRD.md)　·　[技术架构](docs/architecture/04-architecture.md)　·　[评测结果](docs/evaluation/06-rag-evaluation.md)　·　[部署指南](docs/deployment/07-deployment.md)**

Vue 3　·　TypeScript　·　FastAPI　·　LangGraph　·　Dify　·　PostgreSQL　·　pgvector
</div>

![工作台演示中的招聘趋势和面试漏斗，来自关联的模拟记录](guide/assets/tour-dashboard.png)

HR-AgentOS 面向招聘、面试、制度管理和培训场景。HR 可以在对话中创建岗位和评分标准，转到业务页面查看简历、安排面试、复核评价。岗位标准变更后，历史评价仍保留当时的评分依据。

## 核心功能

| 功能 | 可以完成的任务 |
| --- | --- |
| HR Agent | 识别意图、补全需求、保存草稿。执行变更前确认对象和参数，刷新后继续处理 |
| 智能招聘 | 生成 JD 与评分标准，按版本管理岗位，筛选简历并生成面试提纲 |
| 智能面试 | 安排场次、校对转写、查看逐题证据，修订分数时保留初值与理由 |
| 制度问答 | 管理知识库，结合语义和关键词检索，按需启用重排，核验回答引用 |
| 培训考试 | 从指定材料出题，分享答题链接，查看逐题成绩和导出结果 |
| 邮箱与运营 | 抓取简历附件，确认后发送邮件，跟踪待办、招聘漏斗和各环节完成率 |

## 快速开始

[打开在线工作台](https://ethnwhp.github.io/HR-AgentOS/demo/index.html#/dashboard) · [浏览产品首页与导览](https://ethnwhp.github.io/HR-AgentOS/)

在线演示免登录，全程使用模拟数据。可从「HR Agent」创建一份岗位，也可打开「智能面试」体验改分和回读。请勿输入真实资料。右上角账号菜单可重置演示。

### 本地运行演示

安装 Node.js 22.12 或更高版本，在仓库根目录运行以下命令。

```sh
npm --prefix frontend ci
npm --prefix frontend run dev:demo
```

打开 [本地演示](http://127.0.0.1:4174/)。此模式使用模拟数据，免登录，无需数据库、模型密钥或业务后端。需要验证数据持久化时，请按[部署指南](docs/deployment/07-deployment.md)启动完整服务。

## 体验四个场景

| 场景 | 操作 | 可核对的结果 |
| --- | --- | --- |
| 智能招聘 | 从「HR Agent」发送生成 JD 和评分标准的示例，填入薪资并确认 | 岗位正文、评分维度与版本，可继续筛选简历 |
| 面试复核 | 对照逐字稿，把问答一致性从 4 档改为 3 档，填写原因并保存 | 样例总分由 83.8 变为 75，重新打开可查原判和理由 |
| 制度问答 | 询问转正时间和审批人，展开引用，再问手册未涉及的问题 | 可核对条款出处，缺少依据时有明确提示 |
| 培训考试 | 选择手册出卷，打开答题链接，提交后查看成绩 | 可逐题查看得分，导出 CSV 复核总分 |

| 需求确认 | 分项筛选 |
| --- | --- |
| ![补充薪资](guide/assets/agent.png) | ![核对评分](guide/assets/tour-resume.png) |
| **逐题面试复核** | **制度依据** |
| ![面试证据](guide/assets/tour-interview.png) | ![制度引用](guide/assets/tour-answer.png) |
| **培训试卷** | **邀请邮件草稿** |
| ![培训演示](guide/assets/tour-exam.png) | ![模拟邮件确认卡](guide/assets/mail.png) |

演示版与业务系统共用 Vue 页面、导航、表单和对话框。演示不会连接业务后端或模型，不采集录音、创建会议或发送邮件。请使用虚构资料。考试链接仅限同一浏览器、同一演示站点使用，右上角账号菜单可重置演示。

### 构建离线导览与交互演示

在仓库根目录使用 Node.js 22.12+、Python 3.11 与本机 Chrome。首次安装依赖需要网络。演示不需要数据库、后端或密钥。

```sh
npm --prefix frontend ci
python3 scripts/build_showcase.py
```

打开 `showcase/index.html`。可直接用浏览器打开文件，也可运行 `python3 -m http.server 4173 --bind 127.0.0.1 --directory showcase`，访问 `http://127.0.0.1:4173/`。没有 Chrome 时可先使用 `python3 scripts/build_showcase.py --web-only` 构建网页。详见[产品导览与构建说明](guide/README.md)。

### 运行本地业务系统

默认配置使用离线模板。仓库提供 Dify 调用代码与[接口契约](dify/README.md)，未包含可导入的工作流。启用招聘、考试与面试的在线生成功能时，需要自行提供兼容应用。

按[部署与验证指南](docs/deployment/07-deployment.md)启动数据库、执行迁移，分别启动 FastAPI 与 Vue。先在本地离线模式创建账号、保存岗位和标准，再按需启用外部功能。使用[配置模板](.env.example)逐项配置服务，避免将真实资料、令牌或数据库备份放入仓库。

## 系统架构

```mermaid
flowchart LR
    Web[Vue 工作台] --> API[FastAPI]
    API --> Chat[LangGraph 确认与恢复]
    Chat --> Service[业务服务]
    API --> Service
    Service --> DB[(PostgreSQL + pgvector)]
    Service -.-> Dify[可选 · 自备 Dify 应用]
    Service --> RAG[知识检索与证据核验]
    RAG --> DB
    RAG --> Qwen[Qwen 向量、重排与回答]
    Service --> Ext[语音转写、腾讯会议、邮件]
```

- [Agent 编排](docs/architecture/05-agent-design.md)先用规则处理明确指令，必要时进行受限的模型分类。确认卡支持中断、刷新和恢复，服务端检查操作对象和归属。
- [招聘与面试](docs/product/03-business-workflows.md)把岗位标准、简历评价、面试计划与面试结论分开保存。用户可以提交文字稿，或在授权后先转写、再核对。
- [知识问答](docs/evaluation/06-rag-evaluation.md)结合向量和词法召回，按需重排，核对文档片段和可见性后生成带引用的回答。
- [异常处理与验证](docs/product/08-retrospective.md)解释语音识别错词、追问漏标、保存部分成功和外部服务验证的局限。

## 评分与检索评测

**一次面试改分。** [合成评价记录](docs/examples/interview/evaluation.json)中的四维原始分档为 4、3、3、3。第一项权重 35%。模拟复核调低一档后，系统从分项重算并保留原判和理由。这条记录验证改分流程，尚无招聘准确率结论。

**一次知识检索对照。** 2026 年 12 月 15 日，用 12 篇合成制度测试了 10 个问题，每组每问各执行一次。有依据的 9 道题中，重排改善了年假条款的首位命中。另 1 道无依据题在两组中均未附引用。

| 指标 | 关闭重排 | 开启重排 |
| --- | ---: | ---: |
| 首位命中正确依据 | 8/9 | 9/9 |
| 最终引用文档集合完全匹配 | 9/9 | 9/9 |
| 平均问答到回读 | 5.56 s | 5.63 s |
| 10 问合计估算成本 | ¥0.1230 | ¥0.1250 |

[逐问记录](docs/examples/knowledge/rerank-ab.jsonl)可用 `python3 scripts/summarize_rerank.py` 离线复算。成本按实验时的标准价估算。小样本单轮耗时受网络和生成长度影响，引用文档匹配也无法证明回答每个细节正确。

## 文档与开发入口

| 想了解 | 入口 |
| --- | --- |
| 产品需求文档 | [完整 PRD](docs/product/PRD.md) · [业务流程](docs/product/PRD.md#06-关键业务流程) · [19 个验收用例](docs/product/PRD.md#12-验收用例与评审条件) |
| 用户场景与验收 | [产品概览](docs/product/01-product-overview.md) · [需求与验收](docs/product/02-product-requirements.md) · [业务演练](docs/product/03-business-workflows.md) |
| 技术选型与调用链 | [架构设计](docs/architecture/04-architecture.md) · [Agent 设计](docs/architecture/05-agent-design.md) |
| 工程实现 | [业务前端](frontend/src) · [模拟数据与验收](frontend/demo) · [服务端](backend/app) · [Dify 接口契约](dify/README.md) · [迁移](backend/alembic) |
| 如何复现和验证 | [效果评测](docs/evaluation/06-rag-evaluation.md) · [部署手册](docs/deployment/07-deployment.md) · [后端测试](backend/tests) · [浏览器测试](frontend/e2e) |

## 使用边界

- 登录用户共用功能入口，业务数据按账号归属管理。知识库可单独开放检索，邮件和会议需要相应授权。
- 岗位发布仅更新工作台状态。简历评分和面试建议供人工复核，录用决定由业务人员作出。
- 邮件提交成功表示 SMTP 服务已接收。公网送达和生产规模下的性能需在部署环境验证。
- 演示和评测使用合成材料。启用在线服务前，请核对数据范围、访问权限和调用费用。

## 许可证与第三方组件

HR-AgentOS 采用 [MIT 许可证](LICENSE)，允许使用、修改、再分发和商业使用。分发软件副本或其实质性部分时，请保留版权声明和许可声明。

第三方组件和素材适用各自的许可。详见[授权范围](NOTICE.md#授权范围)和[第三方组件声明](THIRD-PARTY-NOTICES.md)。
