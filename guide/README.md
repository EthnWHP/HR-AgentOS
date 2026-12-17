# HR-AgentOS · 产品导览

[打开在线工作台](https://ethnwhp.github.io/HR-AgentOS/demo/index.html#/dashboard)，进入「HR Agent」，点击「生成 JD 和评分标准」，按回车发送示例。先留空薪资查看校验，再补上 20K-30K 并点击确认。进入「智能招聘 → 智能面试」，即可查看样例候选人的逐题证据。导览第 10 页说明面试改分规则，第 18 页提供检索重排对照数据。

## 在线演示

[产品首页](https://ethnwhp.github.io/HR-AgentOS/)和 [20 页导览](https://ethnwhp.github.io/HR-AgentOS/guide/index.html)均可直接浏览。使用演示时请填写虚构资料，浏览器内的操作不会发送真实邮件、创建会议或调用模型。

推送到 `main` 后，[Pages 工作流](../.github/workflows/pages.yml)使用 `--web-only` 构建，仅发布 `showcase/` 的静态页面和资源。在线版不包含 PDF。本地完整构建可导出 PDF。

可在本机安装前端依赖和 Chrome 后运行以下命令，验证线上演示的桌面和手机交互。

```sh
DEMO_URL=https://ethnwhp.github.io/HR-AgentOS/demo/index.html node frontend/demo/verify.mjs
```

## 在本地查看

先在仓库根目录执行以下命令。需要 Node.js 22.12+、Python 3.11 和已安装的 Chrome。构建脚本会运行独立演示构建、浏览器检查和 PDF 导出，使用 Playwright 自带的 Chromium 时可改用 `PW_CHANNEL=chromium python3 scripts/build_showcase.py`。

```sh
npm --prefix frontend ci
python3 scripts/build_showcase.py
node frontend/demo/verify.mjs
```

- `showcase/index.html` 是产品首页，可以直接打开。浏览器限制本地资源时，从根目录运行 `python3 -m http.server 4173 --bind 127.0.0.1 --directory showcase`，访问 `http://127.0.0.1:4173/`。
- `showcase/guide/index.html` 支持左右键、滑动、目录跳转、页面说明、全屏与点击放大原图。地址后加 `#10` 可直达第 10 页。
- `showcase/demo/index.html` 打开运营概览。看板根据当前模拟业务记录统计。右上角账号菜单可重置本标签页的进度和本浏览器共享的演示试卷、成绩。
- `showcase/HR-AgentOS.pdf` 是 20 页打印版，不含页面说明。仅构建网页时用 `python3 scripts/build_showcase.py --web-only`，跳过浏览器检查与 PDF 生成。

[导览源文件](index.html) · [交互演示源码](../frontend/demo) · [全栈系统启动指南](../docs/deployment/07-deployment.md)

## 产品导览目录

| 章节 | 页码 | 重点 | 可回查记录 |
| --- | --- | --- | --- |
| 产品定位 | 01–05 | 三个交接点，三次决定权 | [需求及验收](../docs/product/02-product-requirements.md) |
| 招聘 | 06–08 | 薪资补齐、版本化评分、94 分的依据 | [JD](../docs/examples/interview/jd.md) · [标准](../docs/examples/interview/criteria.md) · [分项](../docs/examples/interview/resume-score.json) |
| 面试 | 09–10 | 核对转写、逐题分析、模拟修订 | [面试提纲](../docs/examples/interview/plan.md) · [复核历史](../docs/examples/interview/evaluation.json) |
| 知识与培训 | 11–13 | 从手册定位条款、追问、核对成绩 | [员工手册](../docs/examples/knowledge/员工手册.md) |
| 运营 | 14 | 收件、起草与统计边界 | [演练指南](../docs/product/03-business-workflows.md) |
| 技术设计 | 15–17 | 应用、任务编排、检索与引用 | [技术选型](../docs/architecture/04-architecture.md) |
| 评测与改进 | 18–20 | 小样本对照、追问漏标和验证计划 | [实验](../docs/evaluation/06-rag-evaluation.md) · [异常处理](../docs/product/08-retrospective.md) |

截图使用同一套 Vue 业务页面，全部取自 1440 × 960 的浏览器演示。点击「说明」可查看当前页面的操作提示和业务规则。第 18 页引用已有的检索实验数据，静态演示不执行在线实验。

## 演示如何工作

- [演示入口](../frontend/demo/main.ts)加载[业务入口](../frontend/src/main.ts)。Vite 构建时将请求层替换为[浏览器内模拟服务](../frontend/demo/transport.ts)，通过哈希路由支持本地文件及子目录。正式版继续使用真实 API。
- 预设体验账号免登录。模型、收发信、会议、录音与转写均模拟执行。上传不会发往服务器，文档使用匿名文件名和示例分块，面试文本可在本机计算长度以演示材料不足的情况。请只使用虚构内容。
- 普通记录保存在当前标签页。试卷与成绩使用同一浏览器同一站点的本地存储，链接请在本机新标签页打开，勿外发本地文件路径。缓存写入满 24 小时后重新加载会改用初始样本。浏览器限制存储时建议使用本机 HTTP 预览。
- [薪资确认后](assets/tour-agent.png) · [JD 预览](assets/jd.png) · [岗位列表](assets/jobs.png) · [面试提纲](assets/plan.png) · [排期](assets/schedule.png) · [材料不足](assets/short.png)

## 更新截图和复核

在根目录执行。第一条会重拍 19 张截图并构建网页、PDF 和本地预览压缩包。第二条核对桌面与手机宽度的交互。最后两条用同一组模拟数据对照两种构建的 13 个菜单首屏，排除顶栏右侧的模式和账号区。报告位于 `.local-preview/parity/index.html`。

```sh
python3 scripts/build_showcase.py --refresh-screens
node frontend/demo/verify.mjs
npm --prefix frontend run build
node frontend/demo/parity.mjs
```
