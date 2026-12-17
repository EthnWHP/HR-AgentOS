import { expect, test, type Response } from '@playwright/test'
import { createHash, randomUUID } from 'node:crypto'
import type { Criteria, Job, Parsed } from '../src/api/types'

// 仅手动运行。本用例调用外部模型，保留本次合成岗位和标准，以便独立核对数据库。
test.skip(process.env.LIVE_E2E !== '1', '需显式设置 LIVE_E2E=1')
test.use({ trace: 'off', video: 'off', screenshot: 'off' })

const sample =
  '招聘数据分析师，工作地点上海，月薪20K-30K，工作经验3年，学历本科。熟练使用 SQL 与 Python，负责经营指标体系建设、业务看板及指标异常归因。'
const hash = (text: string) => createHash('sha256').update(text).digest('hex')

test('真实 Dify 解析、生成 JD 与评分标准、保存和刷新回读', async ({ page }, info) => {
  test.setTimeout(480_000)
  page.setDefaultTimeout(15_000)
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const alert = page.getByRole('alert')
  const writes: string[] = []
  page.on('request', (req) => {
    const path = new URL(req.url()).pathname
    if (
      req.method() === 'POST' &&
      ['/api/v1/job-descriptions', '/api/v1/scoring-criteria'].includes(path)
    )
      writes.push(path)
  })
  const capture = async (name: string) =>
    page.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage: true,
      animations: 'disabled',
      mask: [page.locator('#account')],
    })
  // 只观察实际页面发起的请求。只记录接口名、状态、请求 ID 和合成结果摘要。
  async function response(method: string, path: string, expected = 200): Promise<Response> {
    const res = await page.waitForResponse(
      (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
      { timeout: 150_000 },
    )
    const requestId = res.headers()['x-request-id']
    console.info(method, path, res.status(), requestId)
    if (res.status() !== expected) {
      const err = await res.json().catch(() => null)
      throw new Error(
        path + ' 返回 ' + res.status() + ' ' + (err?.code || 'HTTP_ERROR') + '，请求 ID ' + requestId,
      )
    }
    return res
  }
  async function post(name: string, path: string, expected = 200) {
    const [res] = await Promise.all([response('POST', path, expected), button(name).click()])
    return res
  }
  async function generate(name: string, path: string) {
    const start = Date.now()
    const stream = await post(name, path)
    expect(stream.headers()['content-type']).toContain('text/event-stream')
    // 只有 SSE final + done 之后，页面才从流式预览切换到 article。
    await page.locator('article').or(alert).waitFor({ state: 'visible', timeout: 210_000 })
    if (await alert.isVisible()) throw new Error(name + '失败，' + (await alert.innerText()))
    expect(await stream.finished(), 'HTTP 流应正常结束').toBeNull()
    const frames = await stream.text()
    expect(frames).toContain('event: final')
    expect(frames.trimEnd()).toMatch(/event: done\r?\ndata: [^\n]+$/)
    expect(frames).not.toContain('event: error')
    await expect(page.locator('.summary')).toContainText('未保存')
    await button('编辑').click()
    const text = await page.locator('#body').inputValue()
    await button('预览').click()
    expect(text.trim().length).toBeGreaterThan(0)
    expect(/<\/?think>/i.test(text), '正文包含思考标签').toBe(false)
    console.info(name, { ms: Date.now() - start, chars: [...text].length, sha256: hash(text) })
    return { stream, text }
  }

  // 可用环境变量复用已有合成账号。凭据不进入日志、截图或跟踪文件。
  const existing = process.env.LIVE_E2E_USERNAME
  if (Boolean(existing) !== Boolean(process.env.LIVE_E2E_PASSWORD))
    throw new Error('复用账号时请同时指定用户名和密码')
  const username = existing || 'live_' + randomUUID().slice(0, 12)
  await page.goto('/')
  if (!existing) {
    await button('创建本地账号').click()
    await page.getByLabel('邮箱').fill(username + '@example.com')
    console.info('新建合成测试账号', username)
  }
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('密码').fill(process.env.LIVE_E2E_PASSWORD || randomUUID())
  const [mode] = await Promise.all([
    response('GET', 'recruitment/generator'),
    button(existing ? '登录' : '注册并登录').click(),
  ])
  expect((await mode.json()).mode).toBe('live')
  await expect(page.locator('.mode')).toHaveText('Dify 生成')

  await page.getByRole('link', { name: '新建岗位' }).click()
  await page.locator('#requirement').fill(sample)
  const parsed: Parsed = await (await post('解析需求', 'recruitment/requirements/parse')).json()
  expect(parsed.empty_fields).toEqual([])
  expect(parsed.job_title).toBe('数据分析师')
  expect(parsed.location).toContain('上海')
  expect(parsed.salary).toMatch(/20\s*[kK]?\s*[-~—–至]\s*30\s*[kK]|20000\s*[-~—–至]\s*30000/)
  expect(parsed.experience).toMatch(/[3三]\s*年/)
  expect(parsed.education).toContain('本科')
  const fields = {
    title: parsed.job_title,
    location: parsed.location,
    salary: parsed.salary,
    experience: parsed.experience,
    education: parsed.education,
  }
  for (const [key, value] of Object.entries(fields))
    await expect(page.locator('#' + key)).toHaveValue(value)
  console.info('五字段回填', fields)
  await capture('01-parsed')

  const jd = await generate('生成 JD', 'recruitment/jd/generate')
  expect(jd.stream.request().postDataJSON().requirement_text).toContain(sample)
  for (const pattern of [
    /数据分析师/,
    /职责|工作内容/,
    /要求|资格|条件/,
    /SQL/i,
    /Python/i,
    /指标|看板/,
  ]) {
    expect(pattern.test(jd.text), 'JD 缺少 ' + pattern).toBe(true)
  }
  expect(/请(?:先)?(?:提供|补充).{0,15}(?:职位|岗位)(?:名|信息)/.test(jd.text), 'JD 仍在追问岗位').toBe(
    false,
  )
  expect(writes).toEqual([])
  const job: Job = await (await post('保存 JD', 'job-descriptions', 201)).json()
  expect(job).toMatchObject({ ...fields, status: 'draft', has_criteria: false })
  expect(hash(job.content)).toBe(hash(jd.text))
  await expect(button('制定评分标准')).toBeVisible()
  await expect(page).toHaveURL('/recruitment/jd/' + job.id)
  console.info('JD 已保存', job.id)
  await capture('02-jd')

  await button('制定评分标准').click()
  const rubric = await generate('生成评分标准', 'recruitment/scoring-criteria/generate')
  expect(hash(rubric.stream.request().postDataJSON().jd_content)).toBe(hash(job.content))
  expect(/SQL|Python|数据分析|指标/i.test(rubric.text), '标准未体现岗位要求').toBe(true)
  expect(writes).toEqual(['/api/v1/job-descriptions'])
  const saved: Criteria & { content_hash: string } = await (
    await post('保存评分标准', 'scoring-criteria', 201)
  ).json()
  expect(saved).toMatchObject({
    job_description_id: job.id,
    version: 1,
    status: 'active',
    content_hash: hash(rubric.text),
  })
  expect(saved.id).not.toBe(job.id)
  expect(hash(saved.content)).toBe(hash(rubric.text))
  expect(saved.stats?.detected_total).toBe(100)
  expect(saved.stats?.detected_dimensions).toBeGreaterThanOrEqual(4)
  await expect(page.locator('.summary')).toContainText('已启用 · v1')
  console.info('标准已保存', saved.id, saved.stats)
  await capture('03-criteria')

  const path = 'job-descriptions/' + job.id
  const [jdRead, criteriaRead] = await Promise.all([
    response('GET', path),
    response('GET', path + '/scoring-criteria'),
    page.reload(),
  ])
  const rereadJob: Job = await jdRead.json()
  const rereadCriteria: Criteria = await criteriaRead.json()
  expect(rereadJob).toMatchObject({ id: job.id, ...fields, has_criteria: true })
  expect(rereadCriteria).toMatchObject({
    id: saved.id,
    job_description_id: job.id,
    status: 'active',
    version: 1,
  })
  expect(hash(rereadJob.content)).toBe(hash(jd.text))
  expect(hash(rereadCriteria.content)).toBe(hash(rubric.text))
  await expect(page.locator('.mode')).toHaveText('Dify 生成')
  await expect(page.locator('article')).toContainText('数据分析师')
  await button('查看评分标准').click()
  await expect(page.locator('.summary')).toContainText('已启用 · v1')
  await expect(page.locator('.summary')).toContainText(
    '总分 100 · ' + saved.stats!.detected_dimensions + ' 个维度',
  )
  await capture('04-reloaded')
  await button('编辑').click()
  expect(hash(await page.locator('#body').inputValue())).toBe(hash(rubric.text))
  expect(writes).toEqual(['/api/v1/job-descriptions', '/api/v1/scoring-criteria'])
  console.info('刷新回读匹配', {
    jd_id: job.id,
    criteria_id: saved.id,
    jd_sha256: hash(rereadJob.content),
    criteria_sha256: hash(rereadCriteria.content),
  })
})
