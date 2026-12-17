import { expect, test } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import type { Criteria, Evaluation, Interview, Job } from '../src/api/types'
import type { ActivityPage, Notifications } from '../src/api/activity'
import type { Dashboard } from '../src/api/stats'

test.skip(process.env.M12_ISOLATED !== '1', '请通过 backend/tests/integration/browser_stats.py 执行')
test.use({ trace: 'off', video: 'off', screenshot: 'off', viewport: { width: 1440, height: 1100 } })
const live = process.env.LIVE_STATS === '1'
const requirement =
  '招聘数据分析师，工作地点上海，月薪20K-30K，工作经验3年，学历本科。熟练使用 SQL 与 Python，负责经营指标体系建设、业务看板及指标异常归因。'

test('个人工作台 · 意图预填、招聘、统计核对、导出、待办和活动回读', async ({ page, baseURL }, info) => {
  test.setTimeout(live ? 1_020_000 : 100_000)
  expect(baseURL).toBe('http://127.0.0.1:3017')
  page.setDefaultTimeout(15_000)
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const sidebar = page.locator('#sidebar')
  const nav = sidebar.locator('nav')
  const link = (name: string) => nav.getByRole('link', { name, exact: true })
  const toggle = page.locator('#toggleSide')
  const menu = [
    '工作台',
    'HR Agent',
    'JD 生成',
    '岗位管理',
    '简历筛选',
    '面试方案',
    '智能面试',
    '试卷生成',
    '考试管理',
    '成绩管理',
    '制度问答',
    '知识库管理',
    '邮箱管理',
  ]
  const input = page.getByTestId('intent-input')
  const capture = async (name: string, fullPage = true) => {
    await page.mouse.move(0, 0)
    await page.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage,
      animations: 'disabled',
      mask: [page.locator('#account, .resume-text')],
      maskColor: '#e4e8f2',
    })
  }

  // 只观察页面发出的请求，不拦截、不替换响应。日志不记录正文、账号或令牌。
  const submitted: string[] = []
  page.on('request', (req) => {
    const path = new URL(req.url()).pathname
    if (req.method() === 'POST' && /^\/api\/v1\/(?!auth\/|intent\/)/.test(path)) submitted.push(path)
  })
  async function response(path: string, method = 'GET', status = 200) {
    const res = await page.waitForResponse(
      (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
      { timeout: live ? 180_000 : 15_000 },
    )
    if (res.status() !== status) {
      const code = (await res.json().catch(() => null))?.code
      throw new Error(
        path + ' HTTP ' + res.status() + ' ' + (code || '') + ' ' + res.headers()['x-request-id'],
      )
    }
    return res
  }
  async function post(path: string, name: string, status = 200) {
    const [res] = await Promise.all([response(path, 'POST', status), button(name).click()])
    console.info(path, res.status(), res.headers()['x-request-id'])
    return res
  }
  async function generate(path: string, action: string) {
    const stream = await post('recruitment/' + path + '/generate', action)
    const body = await stream.text()
    expect(
      body.includes('event: final') && body.includes('event: done') && !body.includes('event: error'),
      action,
    ).toBe(true)
    await expect(page.locator('article')).toBeVisible()
  }
  async function navigate(text: string, intent: string, route: string, method = 'rule') {
    await input.fill(text)
    const [res] = await Promise.all([response('intent/route', 'POST'), input.press('Enter')])
    const result = await res.json()
    expect(result).toEqual({ intent, method, route, params: route ? { q: text } : {} })
    await expect(page).toHaveURL(route || '/dashboard')
    console.info('意图', result.method, result.intent)
  }
  async function dashboard(action: () => Promise<unknown>, score?: number, days = 7, analyzed = false) {
    const [res] = await Promise.all([response('stats/dashboard'), action()])
    const data: Dashboard = await res.json()
    expect(data).toMatchObject({ scope: 'personal', days, unavailable: [] })
    const n = score === undefined ? 0 : 1
    const expected = { jobs: n, resumes: n, interviews: Number(analyzed), conversations: 0 }
    for (const key of ['jobs', 'resumes', 'interviews', 'conversations'] as const) {
      const count = expected[key]
      expect(data.metrics[key]).toMatchObject({
        current: count,
        previous: 0,
        total: count,
        change_pct: null,
      })
      await expect(page.getByTestId('stat-' + key)).toHaveText(String(count))
    }
    expect(data.trend).toHaveLength(days)
    for (const key of ['jobs', 'resumes', 'interviews', 'conversations'] as const)
      expect(data.trend.reduce((sum, row) => sum + (row[key] ?? NaN), 0)).toBe(expected[key])
    if (!data.distribution) throw new Error('评分分布不可用')
    expect(data.distribution.total).toBe(n)
    const band = score === undefined ? '' : score >= 80 ? 'high' : score >= 60 ? 'middle' : 'low'
    expect(data.distribution.bands).toHaveLength(3)
    for (const item of data.distribution.bands) {
      expect(item.count).toBe(item.key === band ? 1 : 0)
      expect(item.percent).toBe(n ? (item.key === band ? 100 : 0) : null)
    }
    expect(data.funnel).toMatchObject(
      ['resumes', 'promoted', 'arranged', 'analyzed'].map((key) => {
        const numerator = key === 'resumes' ? n : Number(analyzed)
        return { key, numerator, denominator: n, percent: n ? numerator * 100 : null }
      }),
    )
    expect(data.ratios).toHaveLength(5)
    for (const item of data.ratios) {
      const count = item.key === 'interviews' ? Number(analyzed) : 0
      expect(item).toMatchObject({ numerator: count, denominator: count, percent: count ? 100 : null })
    }
    if (n) {
      await expect(page.getByTestId('stat-trend')).toBeVisible()
      await expect(page.getByTestId('stat-distribution')).toBeVisible()
    }
    console.info('工作台', days, '天，新增岗位', n, '简历', n, '分档', band || '空')
    return data
  }
  const home = () => link('工作台').click()
  const user = process.env.M12_USERNAME!
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('邮箱').fill(user + '@example.com')
  await page.getByLabel('用户名').fill(user)
  await page.getByLabel('密码').fill(process.env.M12_PASSWORD!)
  const [mode] = await Promise.all([
    response('recruitment/generator'),
    dashboard(() => button('注册并登录').click()),
  ])
  expect((await mode.json()).mode).toBe(live ? 'live' : 'demo')
  await expect(page).toHaveURL('/dashboard')
  await expect(page.getByText('暂无活动记录')).toBeVisible()
  await expect(nav.locator('a')).toHaveText(menu)
  await expect(sidebar).toContainText(
    /智能招聘.*岗位管理.*智能培训.*考试管理.*知识助理.*知识库管理.*系统管理.*邮箱管理/s,
  )
  await expect(sidebar).toHaveCSS('width', '240px')
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await capture('01-empty')
  await toggle.click()
  await expect(sidebar).toHaveCSS('width', '64px')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await dashboard(() => page.reload())
  await expect(sidebar).toHaveCSS('width', '64px')
  await capture('01-collapsed')
  await page.setViewportSize({ width: 1280, height: 680 })
  await nav.getByRole('button', { name: '系统管理' }).click()
  await expect(sidebar).toHaveCSS('width', '240px')
  await expect(link('邮箱管理')).toBeInViewport({ ratio: 1 })
  await page.setViewportSize({ width: 1440, height: 1100 })
  await navigate('打开系统设置，管理用户权限', 'unknown', '', 'fallback')
  await expect(page.getByTestId('intent-fallback')).toBeVisible()
  await capture('02-fallback')

  // 真实模式使用不含制度关键词的请求，必须看到服务端明确返回 model。
  const question = live ? '出差途中垫付的交通费该找谁核销，需要哪些票据？' : '出差报销制度是什么？'
  await navigate(question, 'kb_qa', '/knowledge/ask', live ? 'model' : 'rule')
  await expect(page.getByLabel('提问内容')).toHaveValue(question)
  await expect(page.locator('article.answer')).toHaveCount(0)
  await dashboard(home)
  const exam = '生成一套入职培训试卷，单选题 5 道'
  await navigate(exam, 'exam_generate', '/exams/new')
  await expect(page.getByLabel('出题需求')).toHaveValue(exam)
  await dashboard(home)

  await navigate(requirement, 'jd', '/recruitment/new')
  await expect(page.getByLabel('岗位需求')).toHaveValue(requirement)
  await expect(page.locator('#title')).toHaveValue('')
  expect(submitted).toEqual([])
  await capture('03-jd-prefill')
  await post('recruitment/requirements/parse', '解析需求')
  await expect(page.locator('#title')).toHaveValue('数据分析师')
  await generate('jd', '生成 JD')
  const job: Job = await (await post('job-descriptions', '保存 JD', 201)).json()
  expect(job.title).toBe('数据分析师')
  expect(job.content).toMatch(/SQL/i)
  await button('制定评分标准').click()
  await generate('scoring-criteria', '生成评分标准')
  const standard: Criteria = await (await post('scoring-criteria', '保存评分标准', 201)).json()
  expect(standard).toMatchObject({ job_description_id: job.id, version: 1, status: 'active' })
  await expect(page.locator('.summary')).toContainText('已启用 · v1')
  await link('岗位管理').click()
  await button('数据分析师 更多操作').click()
  await button('筛选此岗位的简历').click()
  await button('上传简历').click()
  await expect(page.locator('#upload-job')).toHaveValue(job.id)
  await page.locator('input[type=file]').setInputFiles('../docs/examples/screening/resume.txt')
  const result: Evaluation = await (await post('resume-evaluations', '开始评分', 201)).json()
  expect(result).toMatchObject({
    job_description_id: job.id,
    criteria_id: standard.id,
    status: 'pending',
    mode: live ? 'live' : 'demo',
  })
  const score = result.total_score
  await expect(page.locator('.score-total strong')).toHaveText(String(score))
  console.info('简历评分', score, result.mode)
  await expect(button('待办通知，1 项')).toBeVisible()
  await capture('04-resume')

  const [recent] = await Promise.all([response('stats/recent-activities'), dashboard(home, score)])
  const activities: ActivityPage = await recent.json()
  expect(activities.unavailable).toEqual([])
  expect(activities.items.map((item) => item.kind)).toEqual(['resume', 'jd'])
  const feed = page.getByRole('region', { name: '最近活动' })
  await expect(feed.locator('a[href="/recruitment/jd/' + job.id + '"]')).toBeVisible()
  await capture('05-dashboard')
  for (const days of [30, 90, 7])
    await dashboard(() => page.getByTestId('days-' + days).click(), score, days)
  await dashboard(() => page.getByTestId('stats-refresh').click(), score)
  const [download, exported] = await Promise.all([
    page.waitForEvent('download'),
    response('stats/export'),
    button('导出 CSV').click(),
  ])
  expect(new URL(exported.url()).searchParams.get('days')).toBe('7')
  const csv = info.outputPath('dashboard.csv')
  await download.saveAs(csv)
  await download.saveAs(process.env.M12_CSV!)
  const text = await readFile(csv, 'utf8')
  for (const privateValue of [user, job.id, result.id, '林清禾', requirement])
    expect(text.includes(privateValue)).toBe(false)

  const [notice] = await Promise.all([
    response('stats/notifications'),
    dashboard(() => page.reload(), score),
  ])
  const notifications: Notifications = await notice.json()
  expect(notifications.unavailable).toEqual([])
  expect(notifications.total).toBe(1)
  expect(notifications.items).toMatchObject([{ kind: 'pending_resume', count: 1 }])
  await page.getByRole('button', { name: /^待办通知/ }).click()
  const pending = page
    .getByRole('region', { name: '待办事项' })
    .locator('a[href="/recruitment/resumes?status=pending"]')
  await expect(pending).toBeVisible()
  await capture('06-notifications')
  await pending.click()
  await expect(page.getByLabel('按状态筛选')).toHaveValue('pending')
  await expect(page.locator('.score-total strong')).toHaveText(String(score))
  await dashboard(home, score)
  await feed.getByRole('link', { name: '查看全部' }).click()
  await expect(page).toHaveURL('/activities')
  await expect(page.getByRole('heading', { name: '活动记录' })).toBeVisible()
  const history = page.getByRole('region', { name: '活动记录' })
  await expect(history.locator('li')).toHaveCount(2)
  const [filtered] = await Promise.all([
    response('stats/recent-activities'),
    page.getByLabel('活动类型').selectOption('resume'),
  ])
  expect((await filtered.json()).items).toMatchObject([
    { kind: 'resume', params: { job: job.id, evaluation: result.id } },
  ])
  const detail = history.locator('a[href^="/recruitment/resumes?"]')
  await expect(detail).toBeVisible()
  await capture('07-history')
  await detail.click()
  await expect(page.locator('.score-total strong')).toHaveText(String(score))
  expect(new URL(page.url()).searchParams.get('evaluation')).toBe(result.id)
  await dashboard(home, score)
  await expect(feed.locator('li')).toHaveCount(2)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(input).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await capture('08-mobile')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await expect(link('邮箱管理')).toBeVisible()
  await expect(button('关闭菜单')).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await expect(sidebar.getByRole('link', { name: 'HR Agent 首页' })).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await expect(link('邮箱管理')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(toggle).toBeFocused()
  await toggle.click()
  await capture('08-drawer', false)
  const [mailboxes] = await Promise.all([response('email-configs'), link('邮箱管理').click()])
  expect(await mailboxes.json()).toEqual([])
  await expect(page).toHaveURL('/mailboxes')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(button('新增邮箱')).toBeVisible()
  await toggle.click()
  await dashboard(home, score)
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  expect(submitted).toEqual([
    '/api/v1/recruitment/requirements/parse',
    '/api/v1/recruitment/jd/generate',
    '/api/v1/job-descriptions',
    '/api/v1/recruitment/scoring-criteria/generate',
    '/api/v1/scoring-criteria',
    '/api/v1/resume-evaluations',
  ])
  console.info('通知、最近活动、分类筛选、明细回读、390 px 均通过')

  // 仍用同一份评价，先人工分流，再安排本地面试。上面下载的 CSV 保留分流前快照。
  await page.setViewportSize({ width: 1440, height: 1100 })
  await feed.locator('a[href^="/recruitment/resumes?"]').click()
  await expect(page.locator('.score-total strong')).toHaveText(String(score))
  expect(new URL(page.url()).searchParams.get('evaluation')).toBe(result.id)
  page.once('dialog', (dialog) => dialog.accept())
  const [updated] = await Promise.all([
    response('resume-evaluations/' + result.id + '/status', 'PATCH'),
    button('面试').click(),
  ])
  expect((await updated.json()).status).toBe('interview')
  await expect(page).toHaveURL('/recruitment/interview-plans?evaluation=' + result.id)
  await expect(button('待办通知，0 项')).toBeVisible()
  await button('安排面试').click()
  await expect(page.locator('#schedule-candidate')).toHaveValue(result.id)
  await expect(page.locator('#schedule-name')).toHaveValue('林清禾')
  const interview: Interview = await (await post('interviews', '确认安排', 201)).json()
  expect(interview).toMatchObject({
    resume_evaluation_id: result.id,
    plan_id: null,
    schedule_status: 'scheduled',
    analysis_status: 'not_started',
  })
  expect(interview.meeting == null).toBe(true)
  const path = 'interviews/' + interview.id
  await expect(page).toHaveURL('/recruitment/interviews?id=' + interview.id)
  await button('上传材料').click()
  await page.locator('#material-file').setInputFiles('../docs/examples/interview/transcript.txt')
  const [final] = await Promise.all([
    page.waitForResponse(
      async (r) => {
        if (r.request().method() !== 'GET' || new URL(r.url()).pathname !== '/api/v1/' + path)
          return false
        const row = await r.json().catch(() => null)
        return (
          row?.filename === 'transcript.txt' && ['completed', 'failed'].includes(row.analysis_status)
        )
      },
      { timeout: live ? 300_000 : 20_000 },
    ),
    post(path + '/materials', '开始分析', 202),
  ])
  const analyzed: Interview = await final.json()
  expect(analyzed.analysis_status, analyzed.analysis_error ?? '面试分析未完成').toBe('completed')
  expect(analyzed.evaluation?.mode).toBe(result.mode)
  expect(analyzed.evaluation?.insufficient).toBe(false)
  await expect(page.locator('.interview-report .total-score')).toHaveText(
    String(analyzed.evaluation?.total_score),
  )
  await dashboard(home, score, 7, true)
  await expect(page.locator('.funnel .stage b')).toHaveText(Array(4).fill('1 / 1'))
  await expect(
    page.locator('.rates > div').filter({ hasText: '面试分析完成率' }).locator('p'),
  ).toHaveText('100% 1 / 1')
  await expect(feed.locator('a[href="/recruitment/interviews?id=' + interview.id + '"]')).toBeVisible()
  await expect(button('待办通知，0 项')).toBeVisible()
  await capture('09-funnel')
  console.info('本地面试分析完成，待办 1 → 0，招聘漏斗 4 项与分析完成率均为 1/1')

  // 同一浏览器更换登录账号。保留历史 admin 角色的第二个账号也只读取自己的数据。
  page.once('dialog', (dialog) => dialog.accept())
  await page.locator('#account').click()
  await button('退出登录').click()
  await expect(page).toHaveURL('/login')
  await page.getByLabel('用户名').fill(process.env.M12_ADMIN!)
  await page.getByLabel('密码').fill(process.env.M12_ADMIN_PASSWORD!)
  const [secondRecent, summary] = await Promise.all([
    response('stats/recent-activities'),
    dashboard(() => button('登录').click()),
  ])
  await expect(page).toHaveURL('/dashboard')
  for (const sensitive of [job.id, job.title, result.id, user, '林清禾'])
    expect(JSON.stringify(summary).includes(sensitive)).toBe(false)
  expect(await secondRecent.json()).toMatchObject({ total: 0, items: [], unavailable: [] })
  await expect(nav.locator('a')).toHaveText(menu)
  await expect(page.getByText('个人数据')).toBeVisible()
  await expect(input).toBeVisible()
  await expect(feed.getByText('暂无活动记录')).toBeVisible()
  await expect(button('待办通知，0 项')).toBeVisible()
  await capture('10-second-account')
  await feed.getByRole('link', { name: '查看全部' }).click()
  await expect(page).toHaveURL('/activities')
  await expect(history.getByText('暂无活动记录')).toBeVisible()
  await link('岗位管理').click()
  await expect(page.getByText('还没有岗位')).toBeVisible()
  await link('邮箱管理').click()
  await expect(button('新增邮箱')).toBeEnabled()
  console.info('账号切换后侧栏一致，工作台、活动、岗位和邮箱均按本人隔离')
})
