import { expect, test } from '@playwright/test'
import { createHash, randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import type { Criteria, Evaluation, InterviewPlan, Job } from '../src/api/types'

// 仅合成账号和样本，LIVE_E2E=1 才允许向真实模型提交简历。两种模式均保留结果供核对。
test.use({ trace: 'off', video: 'off', screenshot: 'off' })
const live = process.env.LIVE_E2E === '1'
const resume = `姓名：林清禾
应聘岗位：数据分析师
工作经验：4年
学历：本科
2022 年至 2026 年，在样例零售公司负责经营指标体系建设。用 SQL 窗口函数和多表关联计算门店复购率，用 Python 检查重复订单并定位异常波动。
项目一：建立销售看板，统一销售额和退款率口径，按日生成门店经营报表。
项目二：分析促销期间的毛利率异常，按品类拆解价格和销量影响，协同业务核验结果。`
const sha = (value: string | Buffer) => createHash('sha256').update(value).digest('hex')

test('简历评分、人工分流、原件导出与面试方案保存回读', async ({ page }, info) => {
  test.setTimeout(live ? 420_000 : 90_000)
  page.setDefaultTimeout(15_000)
  page.on('dialog', (dialog) => dialog.accept())
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const capture = async (name: string) => {
    if (live || process.env.CAPTURE)
      await page.screenshot({
        path: info.outputPath(name + '.png'),
        fullPage: true,
        animations: 'disabled',
        mask: [page.locator('#account')],
      })
  }

  // 观察页面发出的真实请求，不拦截或替换响应。失败时只输出路径、错误码及请求 ID。
  async function response(method: string, path: string, status = 200) {
    const res = await page.waitForResponse(
      (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
      { timeout: live ? 180_000 : 20_000 },
    )
    const requestId = res.headers()['x-request-id']
    console.info(method, path, res.status(), requestId)
    if (res.status() !== status) {
      const error = await res.json().catch(() => null)
      throw new Error(path + ' ' + (error?.code || 'HTTP_ERROR') + '，请求 ID ' + requestId)
    }
    return res
  }
  async function create<T>(path: string, action: string): Promise<T> {
    const [res] = await Promise.all([response('POST', path, 201), button(action).click()])
    return res.json()
  }

  const username = 'screen_' + randomUUID().slice(0, 12)
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('邮箱').fill(username + '@example.com')
  await page.getByLabel('密码').fill(randomUUID())
  const [mode] = await Promise.all([
    response('GET', 'recruitment/generator'),
    button('注册并登录').click(),
  ])
  expect((await mode.json()).mode).toBe(live ? 'live' : 'demo')
  await expect(page.locator('.mode')).toHaveText(live ? 'Dify 生成' : '离线模板')

  // 默认复用上次核对过的岗位和标准。完整联调额外调用解析、JD 和标准三个模型任务。
  const generate = live && process.env.FULL_FLOW === '1'
  const example = (name: string) =>
    readFile(new URL('../../docs/examples/screening/' + name + '.md', import.meta.url), 'utf8')
  await page.getByRole('link', { name: '新建岗位' }).click()
  if (generate) {
    await page
      .locator('#requirement')
      .fill(
        '招聘数据分析师，工作地点上海，月薪20K-30K，工作经验3年，学历本科。熟练使用 SQL 与 Python，负责经营指标体系建设、业务看板及指标异常归因。',
      )
    await button('解析需求').click()
    await expect(page.locator('#title')).toHaveValue('数据分析师', { timeout: 140000 })
    await button('生成 JD').click()
    await expect(page.locator('article')).toContainText('SQL', { timeout: 140000 })
  } else {
    await page.locator('#title').fill('数据分析师')
    await page.locator('#body').fill(await example('jd'))
  }
  const job = await create<Job>('job-descriptions', '保存 JD')
  await button('制定评分标准').click()
  if (generate) {
    await button('生成评分标准').click()
    await expect(page.locator('.summary')).toContainText('总分 100', { timeout: 140000 })
  } else {
    await page.locator('#body').fill(await example('criteria'))
  }
  const criteria = await create<Criteria>('scoring-criteria', '保存评分标准')
  await expect(page.locator('.summary')).toContainText('已启用 · v1')

  const screening = '/recruitment/resumes?job=' + job.id
  await page.locator('#sidebar nav').getByRole('link', { name: '岗位管理', exact: true }).click()
  await button('数据分析师 更多操作').click()
  await button('筛选此岗位的简历').click()
  await expect(page).toHaveURL(screening)
  await button('上传简历').click()
  await expect(page.locator('#upload-job')).toHaveValue(job.id)
  await page.locator('input[type=file]').setInputFiles({
    name: 'lin-data.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from(resume),
  })
  const result = await create<Evaluation>('resume-evaluations', '开始评分')
  expect(result).toMatchObject({
    job_description_id: job.id,
    job_title: job.title,
    criteria_id: criteria.id,
    criteria_version: criteria.version,
    candidate_name: '林清禾',
    status: 'pending',
    mode: live ? 'live' : 'demo',
  })
  expect(sha(result.resume_text)).toBe(sha(resume))
  expect(sha(result.jd_content)).toBe(sha(job.content))
  expect(sha(result.criteria_content)).toBe(sha(criteria.content))
  expect(result.total_score).toBeGreaterThanOrEqual(0)
  expect(result.total_score).toBeLessThanOrEqual(100)
  expect(result.metrics.length).toBeGreaterThan(0)
  await expect(page.locator('.details .status')).toContainText('待定')
  await expect(page.locator('.compare .resume-text')).toHaveText(resume)
  await expect(page.locator('.metric')).toHaveCount(result.metrics.length)
  await expect(page.locator('.metric').first()).toContainText(result.metrics[0].name)
  await expect(page.locator('.score-total strong')).toHaveText(String(result.total_score))
  console.info('评分结果', {
    job_id: job.id,
    criteria_id: criteria.id,
    evaluation_id: result.id,
    score: result.total_score,
    dimensions: result.metrics.length,
  })
  await capture('01-evaluation')
  await button('查看评分标准').click()
  const evidence = page.getByRole('dialog', { name: '评分依据' })
  await expect(evidence).toContainText(criteria.id)
  await expect(evidence.locator(':scope > .snapshot')).toHaveText(criteria.content)
  await evidence.getByText('查看评分时的 JD').click()
  await expect(evidence.locator('details .snapshot')).toHaveText(job.content)
  await evidence.getByRole('button', { name: '关闭' }).click()

  const [original] = await Promise.all([page.waitForEvent('download'), button('下载原件').click()])
  expect(sha(await readFile(await original.path()))).toBe(sha(resume))
  await page.getByLabel('全选本页').check()
  const [archive] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: /导出选中/ }).click(),
  ])
  const zip = await readFile(await archive.path())
  expect(zip.readUInt32LE(0)).toBe(0x04034b50)
  expect(zip.includes(Buffer.from('lin-data.txt'))).toBe(true)

  const detail = 'resume-evaluations/' + result.id
  async function decide(status: 'interview' | 'rejected') {
    const [res] = await Promise.all([
      response('PATCH', detail + '/status'),
      button(status === 'interview' ? '面试' : '不通过').click(),
    ])
    expect(await res.json()).toMatchObject({ id: result.id, status })
    if (status === 'interview')
      await expect(page).toHaveURL('/recruitment/interview-plans?evaluation=' + result.id)
  }
  await decide('interview')
  const editor = page.locator('#plan-body')
  const edit = button('编辑方案')
  async function verifyPlan(expected: InterviewPlan) {
    const [read] = await Promise.all([response('GET', 'interview-plans'), page.reload()])
    expect(new URL(read.url()).searchParams.get('resume_evaluation_id')).toBe(result.id)
    const plans: InterviewPlan[] = await read.json()
    expect(plans).toHaveLength(1)
    expect(plans[0].id).toBe(expected.id)
    expect(sha(plans[0].content)).toBe(sha(expected.content))
    await edit.click()
    expect(sha(await editor.inputValue())).toBe(sha(expected.content))
  }

  const [plan, generated] = await Promise.all([
    create<InterviewPlan>('interview-plans', '生成面试方案'),
    response('POST', 'recruitment/interview-plans/generate').then(async (stream) => {
      expect(stream.headers()['content-type']).toContain('text/event-stream')
      expect(await stream.finished()).toBeNull()
      const frames = await stream.text()
      expect(frames.includes('event: error')).toBe(false)
      expect(/event: done\r?\ndata: [^\n]+$/.test(frames.trimEnd())).toBe(true)
      const final = frames.match(/event: final\r?\ndata: ([^\n]+)/)
      if (!final) throw new Error('面试方案未返回 final 帧')
      return JSON.parse(final[1]).response as string
    }),
  ])
  expect(plan.resume_evaluation_id).toBe(result.id)
  expect(plan.question_count).toBeGreaterThanOrEqual(15)
  // 与编辑页一致，保存时会移除正文首尾的空白。
  expect(sha(plan.content)).toBe(sha(generated.trim()))
  expect(/<\/?think>/i.test(plan.content)).toBe(false)
  if (live) expect(/SQL|复购率|毛利率|经营指标/i.test(plan.content)).toBe(true)
  await expect(edit).toBeEnabled()
  await capture('02-interview-plan')
  await verifyPlan(plan)
  const revision = plan.content + '\n\n面试官备注：请重点核验促销期毛利率分析案例。'
  await editor.fill(revision)
  const updated = await create<InterviewPlan>('interview-plans', '保存修改')
  expect(updated.id).toBe(plan.id)
  expect(sha(updated.content)).toBe(sha(revision))
  await expect(edit).toBeEnabled()
  await verifyPlan(updated)
  await button('取消编辑').click()
  await capture('03-plan-reloaded')
  console.info('面试方案回读匹配', {
    plan_id: plan.id,
    questions: plan.question_count,
    generated_sha256: sha(plan.content),
    edited_sha256: sha(updated.content),
  })

  // 手动拒绝并刷新，最后恢复面试状态，保留这次已验证的面试方案。
  await page.goto(screening)
  await expect(page.locator('.details .status')).toContainText('已选面试')
  await decide('rejected')
  await expect(page.locator('.details .status')).toContainText('未通过')
  const [read] = await Promise.all([response('GET', detail), page.reload()])
  expect(await read.json()).toMatchObject({ id: result.id, status: 'rejected' })
  await decide('interview')
  await expect(edit).toBeEnabled()
})
