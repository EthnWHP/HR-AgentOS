import { expect, test, type Page, type Response } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import type { Criteria, Job } from '../src/api/types'
import type { PaperDetail } from '../src/api/exams'

// 仅从隔离库启动器执行。普通 npm run e2e 不会往开发库写入任何 Agent 产物。
test.skip(
  process.env.AGENT_E2E_ISOLATED !== '1',
  '请通过 backend/tests/integration/browser_agent.py 执行',
)
test.use({ trace: 'off', screenshot: 'off', video: 'off', viewport: { width: 1440, height: 1120 } })
const live = process.env.LIVE_AGENT === '1'
const hiring =
  '招聘数据分析师，工作地点上海，工作经验3年，学历本科。要求熟悉 SQL 与 Python，负责经营指标体系建设及异常归因。请生成 JD 和评分标准。'
const salary = '20K-30K'
const exam = '请帮我出一套培训试卷，单选、多选、判断、简答各1题，共4题，总分100分。'
const title = '新员工入职与转正培训测验'
const kinds = ['multiple_choice', 'short_answer', 'single_choice', 'true_false']

type Artifact = { kind: string; id: string }
type Frame = {
  event: string
  data: {
    seq: number
    thread_id: string
    conversation_id: string
    code?: string
    response?: string
    saved?: boolean
    requires_confirmation?: boolean
    artifacts?: Artifact[]
    payload?: { card: { type: string; digest: string; missing_fields: string[] } }
  }
}

function response(page: Page, method: string, path: string) {
  return page.waitForResponse(
    (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
    { timeout: 180_000 },
  )
}

// 旁观页面发起的真实请求，错误只打印阶段与业务码，避免记录确认摘要、会话凭据或正文。
async function readTurn(res: Response) {
  if (!res.ok()) throw new Error('Agent HTTP ' + res.status() + ' ' + (await res.json()).code)
  expect(res.headers()['content-type']).toContain('text/event-stream')
  const text = await res.text()
  expect(/<\/?think>/i.test(text)).toBe(false)
  const frames: Frame[] = [...text.matchAll(/^event: (\w+)\r?\ndata: ([^\n]+)/gm)].map(
    ([, event, data]) => ({ event, data: JSON.parse(data) }),
  )
  const error = frames.find((f) => f.event === 'error')
  if (error) throw new Error('Agent 流失败 ' + error.data.code)
  const events = frames.map((f) => f.event)
  expect(events[0]).toBe('meta')
  expect(events.slice(-2)).toEqual(['final', 'done'])
  expect(events).toContain('progress')
  const thread = frames[0].data.conversation_id
  expect(thread).toBeTruthy()
  expect(frames.every((f, i) => f.data.thread_id === thread && f.data.seq === i + 1)).toBe(true)
  const final = frames[frames.length - 2].data
  const card = frames.find((f) => f.event === 'interrupt')?.data.payload?.card
  const artifacts = final.artifacts ?? []
  expect(artifacts.length).toBe(events.filter((event) => event === 'artifact').length)
  expect(artifacts.every((a) => Boolean(a.id))).toBe(true)
  console.info(
    'Agent',
    card?.type ?? '完成',
    'delta',
    events.filter((e) => e === 'delta').length,
    'artifacts',
    artifacts.map((a) => a.kind),
  )
  return { thread, card, artifacts, final }
}

test('智能体 · 待确认恢复、岗位与标准回读、只读追问、新会话选材出卷', async ({
  page,
  baseURL,
}, info) => {
  test.setTimeout(live ? 720_000 : 100_000)
  expect(baseURL).toBe('http://127.0.0.1:3015')
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const link = (name: string) => page.locator('#sidebar nav').getByRole('link', { name, exact: true })
  const card = page.getByTestId('agent-card')
  const field = (name: string) => card.locator('[name="' + name + '"]')
  const confirm = page.getByTestId('agent-confirm')
  const artifact = (kind: string) =>
    page.locator('[data-testid=agent-artifact][data-kind="' + kind + '"]')
  const composer = page.getByLabel('输入消息', { exact: true })
  const capture = async (name: string, target = page) => {
    await target.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage: true,
      animations: 'disabled',
      mask: [target.locator('#account')],
      maskColor: '#e4e8f2',
    })
  }
  async function send(text: string) {
    await composer.fill(text)
    const [res] = await Promise.all([response(page, 'POST', 'agent/chat'), composer.press('Enter')])
    return readTurn(res)
  }
  async function resume(thread: string, upload = false) {
    const [res] = await Promise.all([response(page, 'POST', 'agent/resume'), confirm.click()])
    if (upload) expect(res.request().headers()['content-type']).toContain('multipart/form-data')
    else expect(res.request().postDataJSON().thread_id).toBe(thread)
    const turn = await readTurn(res)
    expect(turn.thread).toBe(thread)
    expect(turn.final.saved).toBe(true)
    await expect(card).toHaveCount(0)
    return turn.artifacts
  }

  const username = 'agent_' + randomUUID().slice(0, 12)
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('邮箱').fill(username + '@example.com')
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码').fill(randomUUID())
  await button('注册并登录').click()
  await expect(page.locator('.mode')).toHaveText(live ? 'Dify 生成' : '离线模板')
  await link('HR Agent').click()
  await composer.fill('招聘')
  await composer.press('End')
  await composer.press('Shift+Enter')
  await expect(composer).toHaveValue('招聘\n')
  const first = await send(hiring)
  expect(first.card?.type).toBe('jd')
  expect(first.card?.missing_fields).toContain('salary')
  expect(first.final.requires_confirmation).toBe(true)
  expect(first.final.saved).toBe(false)
  expect(first.artifacts).toHaveLength(0)
  await expect(field('job_title')).toHaveValue('数据分析师')
  await expect(field('location')).toHaveValue(/上海/)
  await expect(field('experience')).toHaveValue(/[三3]\s*年/)
  await expect(field('education')).toHaveValue(/本科/)
  await expect(field('salary')).toHaveValue('')
  await expect(confirm).toBeDisabled()
  await capture('01-missing-salary')

  const conversation = 'conversations/' + first.thread
  const pending = conversation + '/pending-confirmation'
  const [draft] = await Promise.all([response(page, 'PATCH', pending), field('salary').fill(salary)])
  expect(draft.ok()).toBe(true)
  // 从岗位列表核实补填尚未创建正式产物，随后重载原会话，检验服务端检查点。
  const url = page.url()
  expect(new URL(url).searchParams.get('conversation_id')).toBe(first.thread)
  const [empty] = await Promise.all([
    response(page, 'GET', 'job-descriptions'),
    link('岗位管理').click(),
  ])
  expect((await empty.json()).total).toBe(0)
  const [pendingRead] = await Promise.all([response(page, 'GET', pending), page.goto(url)])
  const restored = await pendingRead.json()
  expect(restored.thread_id).toBe(first.thread)
  expect(restored.card.digest === first.card?.digest).toBe(true)
  expect(restored.values.salary).toBe(salary)
  expect(restored.missing_fields).toEqual([])
  await expect(field('salary')).toHaveValue(salary)
  await expect(confirm).toBeEnabled()
  await capture('02-restored')

  // 保留第二个真实标签页中的同一张确认卡，首个提交成功后再次点击。
  const second = await page.context().newPage()
  await second.goto(url)
  await expect(second.getByTestId('agent-confirm')).toBeEnabled()
  const saved = await resume(first.thread)
  expect(saved.map((a) => a.kind)).toEqual(['jd', 'scoring_criteria'])
  const [replay] = await Promise.all([
    response(second, 'POST', 'agent/resume'),
    second.getByTestId('agent-confirm').click(),
  ])
  expect(replay.status()).toBe(409)
  expect((await replay.json()).code).toBe('CONFIRMATION_DUPLICATE')
  await expect(second.getByText(/该确认已处理/)).toBeVisible()
  await expect(second.getByTestId('agent-card')).toHaveCount(0)
  await capture('03-duplicate', second)
  await second.close()
  console.info('再次提交同一张确认卡被拒绝', replay.status())
  const [none, history] = await Promise.all([
    response(page, 'GET', pending),
    response(page, 'GET', conversation + '/messages'),
    page.reload(),
  ])
  expect((await none.json()).card === null).toBe(true)
  const rows = (await history.json()).items
  expect(rows.at(-1).context.artifacts.map((a: Artifact) => a.id)).toEqual(saved.map((a) => a.id))
  await expect(artifact('jd')).toBeVisible()
  await expect(artifact('scoring_criteria')).toBeVisible()
  await capture('03-history')
  const path = 'job-descriptions/' + saved[0].id
  const [readJob, readCriteria] = await Promise.all([
    response(page, 'GET', path),
    response(page, 'GET', path + '/scoring-criteria'),
    artifact('jd').click(),
  ])
  const job: Job = await readJob.json()
  const criteria: Criteria = await readCriteria.json()
  expect(job.id).toBe(saved[0].id)
  expect(job.salary).toBe(salary)
  expect(job.has_criteria).toBe(true)
  expect(job.content.includes('数据分析师')).toBe(true)
  expect(criteria.id).toBe(saved[1].id)
  expect(criteria.job_description_id).toBe(job.id)
  expect(criteria.stats?.detected_total).toBe(100)
  expect(criteria.stats?.detected_dimensions).toBeGreaterThanOrEqual(4)
  await button('查看评分标准').click()
  await expect(page.locator('.summary')).toContainText('已启用')
  await capture('04-criteria')
  await page.goBack()
  await expect(artifact('jd')).toBeVisible()
  const follow = await send('列出我的岗位')
  expect(follow.thread).toBe(first.thread)
  expect(follow.card).toBeUndefined()
  expect(follow.final.response?.includes(job.title)).toBe(true)
  await expect(composer).toBeEnabled()
  await capture('05-jobs')
  console.info('JD 缺薪资，确认前岗位数量为零，检查点恢复、两份关联产物与岗位查询一致')

  const screening = await send('请帮我筛选刚才这个岗位的简历')
  expect(screening.card?.type).toBe('resume')
  await expect(field('job_description_id')).toHaveValue(job.id)
  await expect(confirm).toBeDisabled()
  await field('file').setInputFiles('../docs/examples/screening/resume.txt')
  await expect(confirm).toBeEnabled()
  await capture('05a-resume-card')
  const [evaluation] = await resume(first.thread, true)
  expect(evaluation.kind).toBe('resume_evaluation')
  const evaluationPath = 'resume-evaluations/' + evaluation.id
  const [evaluationRead] = await Promise.all([
    response(page, 'GET', evaluationPath),
    artifact('resume_evaluation').click(),
  ])
  const person = await evaluationRead.json()
  expect(person.criteria_id).toBe(criteria.id)
  expect(person.status).toBe('pending')
  expect(person.mode).toBe(live ? 'live' : 'demo')
  await page.goBack()
  await expect(artifact('resume_evaluation')).toBeVisible()
  await capture('05b-resume-saved')
  const interview = await send('根据刚才的候选人生成面试方案')
  expect(interview.card?.type).toBe('interview')
  await expect(field('resume_evaluation_id')).toHaveValue(evaluation.id)
  const [plan] = await resume(first.thread)
  expect(plan.kind).toBe('interview_plan')
  const [updated, plans] = await Promise.all([
    response(page, 'GET', evaluationPath),
    response(page, 'GET', 'interview-plans'),
    artifact('interview_plan').click(),
  ])
  expect((await updated.json()).status).toBe('interview')
  const [detail] = await plans.json()
  expect(detail.id).toBe(plan.id)
  expect(detail.resume_evaluation_id).toBe(evaluation.id)
  expect(detail.question_count).toBeGreaterThanOrEqual(15)
  await expect(button('安排面试')).toBeVisible()
  await capture('05c-plan')
  console.info('人工确认前后状态为待定和面试，评分', person.total_score, '面试题', detail.question_count)

  const [catalog] = await Promise.all([
    response(page, 'GET', 'knowledge-bases'),
    link('知识库管理').click(),
  ])
  const models = await catalog.json()
  expect(models.embedding_model !== 'demo').toBe(live)
  expect(models.chat_model !== 'demo').toBe(live)
  console.info('models', models.embedding_model, models.chat_model)
  await button('新建知识库').click()
  await page.getByLabel('知识库名称').fill('入职培训资料')
  const [created] = await Promise.all([
    response(page, 'POST', 'knowledge-bases'),
    button('创建知识库').click(),
  ])
  expect(created.status()).toBe(201)
  const kb = (await created.json()).id
  const picker = page.locator('input[type=file]')
  await expect(picker).toBeEnabled()
  const [upload] = await Promise.all([
    response(page, 'POST', 'documents/upload'),
    picker.setInputFiles({
      name: '员工手册.md',
      mimeType: 'text/markdown',
      buffer: await readFile('../docs/examples/knowledge/员工手册.md'),
    }),
  ])
  expect(upload.status()).toBe(202)
  const doc = (await upload.json()).id
  await expect(page.locator('.status.completed')).toBeVisible({ timeout: 90_000 })
  await link('HR Agent').click()
  await button('新建对话').click()
  const policy = await send('根据员工手册，试用期转正申请需要提前多久提交，最终由谁审批？')
  expect(policy.final.response).toContain('部门负责人')
  await expect(composer).toBeEnabled()
  await capture('05d-knowledge')
  const training = await send(exam)
  expect(training.thread).toBe(policy.thread)
  expect(training.thread).not.toBe(first.thread)
  expect(training.card?.type).toBe('exam')
  expect(training.artifacts).toHaveLength(0)
  await expect(artifact('jd')).toHaveCount(0)
  await field('title').fill(title)
  await field('subject').fill('员工手册')
  for (const kind of kinds) await card.locator('[name=question_types][value="' + kind + '"]').check()
  await field('question_count').fill('4')
  await field('total_score').fill('100')
  await field('extra').fill('请只考查手册中的报到、转正和设备借用，每种题型各一道。')
  await field('plan_id').selectOption(plan.id)
  await card.locator('[name=document_ids][value="' + doc + '"]').check()
  await expect(page.getByText('已保存填写内容')).toBeVisible()
  await expect(confirm).toBeEnabled()
  await capture('06-exam-card')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.setViewportSize({ width: 1440, height: 1120 })
  const papers = await resume(training.thread)
  expect(papers.map((a) => a.kind)).toEqual(['exam'])
  await expect(artifact('exam')).toBeVisible()
  await capture('07-exam-saved')
  const [paperRead] = await Promise.all([
    response(page, 'GET', 'exam-management/papers/' + papers[0].id),
    artifact('exam').click(),
  ])
  const paper: PaperDetail = await paperRead.json()
  expect(paper.title).toBe(title)
  expect(paper.config.document_ids).toEqual([doc])
  expect(paper.questions.map((q) => q.question_type).sort()).toEqual(kinds)
  expect(paper.questions.reduce((sum, q) => sum + q.score, 0)).toBe(100)
  await expect(page.getByLabel('试卷名称')).toHaveValue(title)
  await capture('08-paper')
  console.info('新会话出卷回读', paper.questions.length, '题', paper.total_score, '分')
  await link('知识库管理').click()
  page.once('dialog', (dialog) => dialog.accept())
  const [deleted] = await Promise.all([
    response(page, 'DELETE', 'knowledge-bases/' + kb),
    button('删除知识库').click(),
  ])
  expect(deleted.status()).toBe(204)
})
