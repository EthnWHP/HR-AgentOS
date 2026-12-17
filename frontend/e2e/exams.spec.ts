import { expect, test, type Page } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import type { PaperDetail, ResultDetail, SharedExam, Submitted } from '../src/api/exams'

const papers = 'exam-management/papers'
const results = 'exam-management/results'
const kinds = ['multiple_choice', 'short_answer', 'single_choice', 'true_false']
const title = '新员工入职与转正培训测验'
const student = '林清禾'
const department = '运营部'
const live = process.env.LIVE_EXAM === '1'

// 仅旁观真实页面请求。分享令牌、凭据和标准答案不写入日志。
function response(page: Page, method: string, path: string) {
  return page.waitForResponse(
    (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
    { timeout: 270_000 },
  )
}

test.use({ trace: 'off', video: 'off', screenshot: 'off' })
test('培训考试 · 选材料、出卷、分享、匿名交卷、阅卷与 CSV 复算', async ({
  page,
  browser,
  baseURL,
}, info) => {
  test.setTimeout(live ? 720_000 : 90_000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(baseURL!).hostname)
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const link = (name: string) => page.getByRole('link', { name, exact: true })
  const menu = (name: string) => page.locator('#sidebar nav').getByRole('link', { name, exact: true })
  const capture = async (target: Page, name: string) => {
    await target.evaluate(() => window.scrollTo(0, 0))
    await target.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage: true,
      animations: 'disabled',
      mask: [target.locator('#account')],
      maskColor: '#e4e8f2',
    })
  }

  const username = 'exam_' + randomUUID().slice(0, 12)
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('邮箱').fill(username + '@example.com')
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码').fill(randomUUID())
  await button('注册并登录').click()
  await expect(page.locator('.mode')).toHaveText(live ? 'Dify 生成' : '离线模板')
  const [catalog] = await Promise.all([
    response(page, 'GET', 'knowledge-bases'),
    menu('知识库管理').click(),
  ])
  const model = (await catalog.json()).embedding_model
  expect(model !== 'demo').toBe(live)
  console.info('exam mode', live ? 'live' : 'demo', 'embedding', model)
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
  await expect(page.locator('.status.completed')).toBeVisible({ timeout: 75_000 })

  await menu('考试管理').click()
  await link('新建试卷').click()
  await page.getByLabel('试卷名称').fill(title)
  await page.getByLabel('考试科目').fill('员工手册')
  await expect(page.getByLabel('选择知识库')).toHaveValue(kb)
  await page.getByRole('checkbox', { name: /员工手册.md/ }).check()
  await page.getByLabel('出题需求').fill('请出单选、多选、判断、简答各1题，共4题，总分100分。')
  const [parsed] = await Promise.all([
    response(page, 'POST', papers + '/parse-intent'),
    button('解析需求').click(),
  ])
  expect(parsed.status()).toBe(200)
  expect(parsed.headers()['content-type']).toContain('text/event-stream')
  const final = (await parsed.text()).match(/event: final\r?\ndata: ([^\n]+)/)
  if (!final) throw new Error('出题需求解析失败，未收到最终配置')
  const intent = JSON.parse(JSON.parse(final[1]).response)
  expect(intent).toMatchObject({ question_count: 4, total_score: 100, empty_fields: [] })
  expect(intent.question_types.sort()).toEqual(kinds)
  await expect(page.getByLabel('总题数')).toHaveValue('4')
  await expect(page.getByLabel('目标总分')).toHaveValue('100')
  await capture(page, '01-intent')

  let writes = 0
  page.on('request', (req) => {
    if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/v1/' + papers) writes++
  })
  const [generated] = await Promise.all([
    response(page, 'POST', papers + '/generate'),
    button('生成试卷').click(),
  ])
  expect(generated.headers()['content-type']).toContain('text/event-stream')
  expect(generated.request().postDataJSON().document_ids).toEqual([doc])
  const frames = await generated.text()
  const events = [...frames.matchAll(/^event: (\w+)/gm)].map((m) => m[1])
  expect(events).toContain('delta')
  expect(events).not.toContain('error')
  expect(events.slice(-2)).toEqual(['final', 'done'])
  const artifact = frames.match(/event: artifact\r?\ndata: ([^\n]+)/)
  if (!artifact) throw new Error('生成流未提供试卷预览')
  expect(JSON.parse(artifact[1]).stats).toMatchObject({
    parsed_count: 4,
    failed_blocks: 0,
    material_missing: false,
  })
  await expect(button('保存试卷')).toBeEnabled()
  expect(writes).toBe(0)
  await capture(page, '02-preview')
  const [saved] = await Promise.all([response(page, 'POST', papers), button('保存试卷').click()])
  expect(writes).toBe(1)
  expect(saved.status()).toBe(201)
  const paper: PaperDetail = await saved.json()
  expect(paper.question_count).toBe(4)
  expect(paper.total_score).toBe(100)
  expect(paper.questions.map((q) => q.question_type).sort()).toEqual(kinds)
  await expect(page).toHaveURL('/exams/' + paper.id + '/edit')
  await expect(button('复制链接')).toBeVisible()
  const [reopened] = await Promise.all([response(page, 'GET', papers + '/' + paper.id), page.reload()])
  const author: PaperDetail = await reopened.json()
  expect(author.questions).toEqual(paper.questions)
  expect(author.config.document_ids).toEqual([doc])
  await page.context().grantPermissions(['clipboard-write', 'clipboard-read'], { origin: baseURL })
  await button('复制链接').click()
  await expect(button('复制链接')).toHaveText('已复制')
  const url = await page.evaluate(() => navigator.clipboard.readText())
  expect(url === baseURL + '/exam-share/' + encodeURIComponent(author.share_token)).toBe(true)
  console.info(
    'intent OK, generation deltas',
    events.filter((e) => e === 'delta').length,
    'saved and reopened',
    author.question_count,
    'questions',
  )

  // 使用独立、无 cookie 的浏览器上下文。仅测试进程掌握出题人页面读到的标准答案。
  const candidate = await browser.newContext({ baseURL, viewport: { width: 1280, height: 900 } })
  const guest = await candidate.newPage()
  const share = 'share/exams/' + encodeURIComponent(author.share_token)
  const [publicResponse] = await Promise.all([response(guest, 'GET', share), guest.goto(url)])
  expect(publicResponse.status()).toBe(200)
  expect(await publicResponse.request().headerValue('authorization')).toBeNull()
  const shared: SharedExam = await publicResponse.json()
  expect(shared).toEqual({
    exam: { title, subject: author.subject, duration_minutes: 60 },
    questions: author.questions.map(({ id, question_type, question_text, options, score }) => ({
      id,
      question_type,
      question_text,
      options,
      score,
    })),
  })
  await guest.getByLabel('考生姓名').fill(student)
  await guest.getByLabel('部门名称').fill(department)
  await capture(guest, '03-share')
  await guest.getByRole('button', { name: '开始考试' }).click()
  await expect(guest.getByRole('timer')).toHaveText(/^(60:00|59:\d{2})$/)
  for (const q of author.questions) {
    const section = guest.locator('fieldset[data-question-id="' + q.id + '"]')
    if (q.question_type === 'short_answer') {
      await section.locator('textarea').fill(q.correct_answer)
    } else {
      const values = q.question_type === 'true_false' ? [q.correct_answer] : [...q.correct_answer]
      for (const value of values) await section.locator('input[value="' + value + '"]').check()
    }
  }
  await guest.setViewportSize({ width: 390, height: 844 })
  expect(await guest.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  // 切换窄屏后一次绘制整份答卷，避免 Chrome 在长截图的第二屏重复首屏。
  await guest.setViewportSize({ width: 1280, height: 900 })
  const height = await guest.evaluate(() => document.documentElement.scrollHeight)
  await guest.setViewportSize({ width: 1280, height })
  await expect(guest.getByRole('button', { name: '提交试卷' })).toBeInViewport()
  await capture(guest, '04-answers')
  await guest.setViewportSize({ width: 1280, height: 900 })
  await guest.getByRole('button', { name: '提交试卷' }).click()
  const [submitted] = await Promise.all([
    response(guest, 'POST', share + '/submit'),
    guest.getByRole('button', { name: '确认提交' }).click(),
  ])
  expect(submitted.status()).toBe(200)
  const result: Submitted = await submitted.json()
  expect(Object.keys(result).sort()).toEqual(['full_score', 'questions', 'result_id', 'score'])
  expect(result.full_score).toBe(100)
  expect(result.questions).toHaveLength(4)
  for (const q of result.questions) {
    expect(Object.keys(q).sort()).toEqual(['id', 'score'])
    const original = author.questions.find((item) => item.id === q.id)!
    expect(q.score).toBeGreaterThan(0)
    expect(q.score).toBeLessThanOrEqual(original.score)
    if (original.question_type.endsWith('_choice')) expect(q.score).toBe(original.score)
    console.info(original.question_type, q.score, '/', original.score)
  }
  expect(result.questions.reduce((n, q) => n + q.score, 0)).toBeCloseTo(result.score, 5)
  await expect(guest.getByRole('heading', { name: '考试完成' })).toBeVisible()
  await expect(guest.locator('.score strong')).toHaveText(String(result.score))
  await capture(guest, '05-complete')
  const detailPath = results + '/' + result.result_id
  expect((await candidate.request.get('/api/v1/' + detailPath)).status()).toBe(401)
  expect((await candidate.request.get('/api/v1/' + results + '/export')).status()).toBe(401)
  const duplicate = await candidate.request.post('/api/v1/' + share + '/submit', {
    data: submitted.request().postDataJSON(),
  })
  expect(duplicate.status()).toBe(409)
  await candidate.close()

  const [read] = await Promise.all([response(page, 'GET', detailPath), link('查看成绩').click()])
  await expect(page).toHaveURL('/exams/results?exam_id=' + author.id)
  const detail: ResultDetail = await read.json()
  expect(detail.score).toBe(result.score)
  expect(detail.questions.map((q) => ({ id: q.id, score: q.score }))).toEqual(result.questions)
  expect(JSON.stringify(detail)).not.toMatch(/scoring_method|zero_reason/)
  await expect(page.locator('.detail')).toContainText(student)
  await page.getByLabel('考生姓名').fill(student)
  await page.getByLabel('部门', { exact: true }).fill(department)
  const [filtered] = await Promise.all([response(page, 'GET', results), button('查询').click()])
  expect((await filtered.json()).total).toBe(1)
  await expect(page.locator('.detail')).toContainText(student)
  await capture(page, '06-results')
  const [download] = await Promise.all([page.waitForEvent('download'), button('导出 CSV').click()])
  const csv = await readFile(await download.path(), 'utf8')
  expect(csv.startsWith('\uFEFF')).toBe(true)
  expect(csv).not.toMatch(/评分方式|记零原因|scoring_method|zero_reason/)
  const rows = csv
    .trim()
    .replaceAll('"', '')
    .split(/\r?\n/)
    .map((line) => line.split(','))
  expect(rows).toHaveLength(2)
  expect(rows[1].slice(0, 3)).toEqual([student, department, title])
  expect(rows[1].slice(4).map(Number)).toEqual([
    result.full_score,
    result.score,
    ...result.questions.map((q) => q.score),
  ])
  console.info('CSV score', result.score, 'verified, anonymous detail/export 401, duplicate 409')
  await menu('知识库管理').click()
  page.once('dialog', (dialog) => dialog.accept())
  const [deleted] = await Promise.all([
    response(page, 'DELETE', 'knowledge-bases/' + kb),
    button('删除知识库').click(),
  ])
  expect(deleted.status()).toBe(204)
})
