import { expect, test, type Locator } from '@playwright/test'
import { createHash, randomUUID } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import type {
  Criteria,
  Evaluation,
  Interview,
  InterviewEvaluation,
  InterviewPlan,
  Job,
} from '../src/api/types'

// 仅使用合成样本。上传前检查服务模式，避免误调用模型。
const live = process.env.LIVE_E2E === '1'
const generate = live && process.env.FULL_FLOW === '1'
const mode = live ? 'live' : 'demo'
const timeout = live ? 300_000 : 20_000
const sample = (file: string) =>
  readFile(new URL('../../docs/examples/' + file, import.meta.url), 'utf8')
const sha = (value: string) => createHash('sha256').update(value).digest('hex')
test.use({ trace: 'off', video: 'off', screenshot: 'off' })

test('面试排期、材料分析、人工修订、刷新回读与冲突处理', async ({ page }, info) => {
  test.setTimeout(live ? 720_000 : 100_000)
  page.setDefaultTimeout(15_000)
  page.on('dialog', (d) => d.accept())
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const capture = async (name: string) => {
    if (live || process.env.CAPTURE)
      await page.screenshot({
        path: info.outputPath(name + '.png'),
        fullPage: true,
        animations: 'disabled',
        maskColor: '#dbe1ee',
        mask: [page.locator('#account'), page.locator('.revision small')],
      })
  }

  // 只观察浏览器实际请求。响应失败时仅记录状态、错误码与请求 ID。
  async function observe<T>(
    method: string,
    path: string,
    status: number,
    action: () => Promise<unknown>,
  ) {
    const [res] = await Promise.all([
      page.waitForResponse(
        (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
        { timeout },
      ),
      action(),
    ])
    const id = res.headers()['x-request-id']
    console.info(method, path, res.status(), id)
    const data = await res.json().catch(() => null)
    if (res.status() !== status || !data)
      throw new Error(path + ' ' + (data?.code || 'HTTP_ERROR') + '，请求 ID ' + id)
    return data as T
  }
  const create = <T>(path: string, name: string) =>
    observe<T>('POST', path, 201, () => button(name).click())

  const username = 'interview_' + randomUUID().slice(0, 12)
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('用户名').fill(username)
  await page.getByLabel('邮箱').fill(username + '@example.com')
  await page.getByLabel('密码').fill(randomUUID())
  const generator = await observe<{ mode: string }>('GET', 'recruitment/generator', 200, () =>
    button('注册并登录').click(),
  )
  expect(generator.mode).toBe(mode)
  await expect(page.locator('.mode')).toHaveText(live ? 'Dify 生成' : '离线模板')

  // FULL_FLOW 从自然语言需求开始。其余情形复用 M06 的合成岗位与标准。
  await page.getByRole('link', { name: '新建岗位' }).click()
  if (generate) {
    await button('填入示例').click()
    await observe('POST', 'recruitment/requirements/parse', 200, () => button('解析需求').click())
    await expect(page.locator('#title')).toHaveValue('数据分析师')
    await button('生成 JD').click()
    await expect(page.locator('article')).toContainText('SQL', { timeout })
  } else {
    await page.locator('#title').fill('数据分析师')
    await page.locator('#body').fill(await sample('screening/jd.md'))
  }
  const job = await create<Job>('job-descriptions', '保存 JD')
  await button('制定评分标准').click()
  if (generate) {
    await button('生成评分标准').click()
    await expect(page.locator('.summary')).toContainText('总分 100', { timeout })
  } else {
    await page.locator('#body').fill(await sample('screening/criteria.md'))
  }
  const criteria = await create<Criteria>('scoring-criteria', '保存评分标准')
  await expect(page.locator('.summary')).toContainText('已启用 · v1')
  await page.goto('/recruitment/resumes?job=' + job.id)
  await button('上传简历').click()
  await expect(page.locator('#upload-job')).toHaveValue(job.id)
  await page.locator('input[type=file]').setInputFiles({
    name: 'lin-data.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from(await sample('screening/resume.txt')),
  })
  const resume = await create<Evaluation>('resume-evaluations', '开始评分')
  expect(resume).toMatchObject({
    job_description_id: job.id,
    jd_content: job.content,
    criteria_content: criteria.content,
    criteria_id: criteria.id,
    candidate_name: '林清禾',
    status: 'pending',
    mode,
  })
  await observe('PATCH', 'resume-evaluations/' + resume.id + '/status', 200, () =>
    button('面试').click(),
  )
  const [generated, plan] = await Promise.all([
    page
      .waitForResponse('**/api/v1/recruitment/interview-plans/generate', { timeout })
      .then(async (response) => {
        expect(response.headers()['content-type']).toContain('text/event-stream')
        const frames = await response.text()
        expect(frames.includes('event: error')).toBe(false)
        const final = frames.match(/event: final\r?\ndata: ([^\n]+)/)
        if (!final) throw new Error('生成方案时未返回最终正文')
        return (JSON.parse(final[1]).response as string).trim()
      }),
    create<InterviewPlan>('interview-plans', '生成面试方案'),
  ])
  expect(sha(plan.content)).toBe(sha(generated))
  expect(plan.resume_evaluation_id).toBe(resume.id)
  expect(plan.question_count).toBeGreaterThanOrEqual(15)
  await expect(button('编辑方案')).toBeEnabled()
  await button('安排面试').click()

  const detail = page.locator('#interview-detail')
  const report = detail.locator('.interview-report')
  const scheduling = page.getByRole('dialog', { name: '安排面试' })
  await expect(scheduling.locator('#schedule-candidate')).toHaveValue(resume.id)
  await expect(scheduling.locator('#schedule-name')).toHaveValue('林清禾')
  const interview = await create<Interview>('interviews', '确认安排')
  const path = 'interviews/' + interview.id
  const url = '/recruitment/interviews?id=' + interview.id
  await expect(page).toHaveURL(url)
  expect(interview).toMatchObject({
    candidate_name: '林清禾',
    job_title: job.title,
    job_source: 'jd',
    resume_evaluation_id: resume.id,
    plan_id: plan.id,
    schedule_status: 'scheduled',
    analysis_status: 'not_started',
  })
  const initial = await observe<Interview>('GET', path, 200, () => page.reload())
  expect(sha(initial.plan_content!)).toBe(sha(plan.content))
  await button('方案快照').click()
  await expect(detail.locator('article')).not.toBeEmpty()
  await capture('01-scheduled')
  await button('面试评价').click()
  console.info('排期与方案快照', {
    job: job.id,
    criteria: criteria.id,
    evaluation: resume.id,
    plan: plan.id,
    plan_questions: plan.question_count,
    interview: interview.id,
    plan_sha256: sha(plan.content),
    resume_score: resume.total_score,
  })

  // 可选真机语音验收。需自备带口述角色的合成样本并显式指定摘要。
  const voice = process.env.SYNTHETIC_INTERVIEW_MP3
  if (live && voice) {
    // 此分支会把音轨发给 DashScope，先核对获授权样本的摘要。
    const mp3 = await readFile(voice)
    expect(createHash('sha256').update(mp3).digest('hex')).toBe(process.env.SYNTHETIC_INTERVIEW_SHA256)
    await button('音视频转写').click()
    await expect(page.locator('#transcription-dialog')).toContainText('DashScope')
    await page.locator('#media-file').setInputFiles({
      name: 'interview.mp3',
      mimeType: 'audio/mpeg',
      buffer: mp3,
    })
    const started = Date.now()
    const draft = await observe<Interview>('POST', path + '/media', 200, () =>
      button('开始转写').click(),
    )
    expect(draft.draft?.source).toBe('media')
    expect(draft.draft?.provider).toBe('dashscope')
    expect(draft.evaluation).toBeNull()
    const raw = draft.draft!.text
    await writeFile(info.outputPath('dashscope-raw.txt'), raw)
    console.info('语音转写', {
      elapsed: Date.now() - started,
      chars: raw.length,
      lines: raw.split('\n').length,
    })
    await expect(page.locator('#transcript-draft')).toHaveValue(raw)
    await capture('06-draft')
    const again = await observe<Interview>('GET', path, 200, () => page.reload())
    expect(again.draft).toEqual(draft.draft)
    await button('校对逐字稿').click()
    // 只把合成音频中口述的“面试官提问”和“候选人回答”改成行首角色，保留 ASR 实际正文。
    const annotated = raw
      .replace(/^\[说话人[^\]]+\]\s*/gm, '')
      .replace(/\s+/g, '')
      .replace(/面[试試]官(?:提[问問])?[，,。：:、]?/g, '\n面试官：')
      .replace(/[候侯][选選]人(?:回答)?[，,。：:、]?/g, '\n候选人：')
      .trim()
    expect(annotated.length).toBeGreaterThanOrEqual(800)
    expect((annotated.match(/面试官：/g) || []).length).toBeGreaterThanOrEqual(3)
    expect((annotated.match(/候选人：/g) || []).length).toBeGreaterThanOrEqual(3)
    await page.locator('#transcript-draft').fill(annotated)
    await capture('07-confirm')
    await observe<Interview>('POST', path + '/draft/confirm', 202, () => button('确认并分析').click())
    await expect(report.locator('.total-score')).toBeVisible({ timeout })
    const completed = await observe<Interview>('GET', path, 200, () => page.reload())
    expect(completed.draft).toBeNull()
    expect(completed.transcript).toBe(annotated)
    expect(completed.evaluation).toMatchObject({ mode: 'live', insufficient: false })
    const voiceReport = completed.evaluation!
    expect(voiceReport.qa_pairs.length).toBeGreaterThanOrEqual(3)
    for (const pair of voiceReport.qa_pairs) {
      expect(annotated.includes(pair.question) && annotated.includes(pair.answer)).toBe(true)
    }
    await expect(report.locator('.total-score')).toHaveText(String(voiceReport.total_score))
    await writeFile(info.outputPath('dashscope-transcript.txt'), annotated + '\n')
    await writeFile(
      info.outputPath('dashscope-report.json'),
      JSON.stringify(voiceReport, null, 2) + '\n',
    )
    await capture('08-speech-report')
    console.info('语音评价回读', {
      id: interview.id,
      pairs: voiceReport.qa_pairs.length,
      score: voiceReport.total_score,
      hash: sha(annotated),
    })
    return
  }

  async function analyze(filename: string) {
    const text = (await sample('interview/' + filename)).trim()
    await button('上传材料').click()
    await page.locator('#material-file').setInputFiles({
      name: filename,
      mimeType: 'text/plain',
      buffer: Buffer.from(text),
    })
    const [final, accepted] = await Promise.all([
      page.waitForResponse(
        async (r) => {
          if (r.request().method() !== 'GET' || new URL(r.url()).pathname !== '/api/v1/' + path)
            return false
          const row = await r.json().catch(() => null)
          return row?.filename === filename && ['completed', 'failed'].includes(row.analysis_status)
        },
        { timeout },
      ),
      observe<Interview>('POST', path + '/materials', 202, () => button('开始分析').click()),
    ])
    expect(accepted.id).toBe(interview.id)
    const result: Interview = await final.json()
    expect(result.analysis_status, result.analysis_error ?? '未完成分析').toBe('completed')
    expect(sha(result.transcript!)).toBe(sha(text))
    expect(result.evaluation?.mode).toBe(mode)
    await expect(report).toBeVisible()
    return result
  }

  const short = await analyze('short.txt')
  expect(short.evaluation).toMatchObject({
    insufficient: true,
    total_score: null,
    recommendation: '待定',
  })
  await expect(report).toContainText('待定')
  await expect(button('修订分数')).toBeDisabled()
  await capture('02-insufficient')
  const full = await analyze('transcript.txt')
  expect(full.analysis_history.some((entry) => entry.evaluation?.insufficient)).toBe(true)
  const original = full.evaluation!
  expect(original).toMatchObject({ insufficient: false, rule_version: 'v1.1' })
  expect(original.total_score).not.toBeNull()
  expect(original.dimensions).toHaveLength(4)
  expect(original.qa_pairs).toHaveLength(8)
  expect(original.execution.sufficient).toBe(true)
  for (const pair of original.qa_pairs) {
    expect(full.transcript!.includes(pair.question) && full.transcript!.includes(pair.answer)).toBe(true)
    expect(['none', 'surface', 'deep']).toContain(pair.followup)
  }
  await expect(report.locator('.dimension')).toHaveCount(4)
  await expect(report.locator('.qa-pair')).toHaveCount(8)
  await expect(report.locator('.total-score')).toHaveText(String(original.total_score))
  await capture('03-report')
  const first = report.locator('.qa-pair').first()
  await first.locator('summary').click()
  await expect(first).toContainText(original.qa_pairs[0].answer)
  await capture('04-evidence')
  await button('逐字稿').click()
  await expect(detail.locator('.transcript')).toHaveText(full.transcript!)
  await button('面试评价').click()

  // 改动一档，并用同一份权重独立核对重算结果，不对模型原始得分作固定假设。
  const dimension = original.dimensions.find((d) => d.name === '问答一致性')!
  const next = dimension.score === 4 ? 3 : dimension.score + 1
  const note = '合成复核测试，核对复购率与跨店归属两轮回答，验证调整一档后可追溯原值。'
  await button('修订分数').click()
  const editor = page.getByRole('dialog', { name: '修订面试评分' })
  await editor.getByLabel('问答一致性修订分数').selectOption(String(next))
  await button('保存修订').click()
  await expect(editor.getByRole('alert')).toContainText('请填写修订原因')
  await editor.getByLabel('修订原因').fill(note)
  const saved = await observe<InterviewEvaluation>('PATCH', path + '/evaluation', 200, () =>
    button('保存修订').click(),
  )
  const weights: Record<string, number> = {
    问答一致性: 35,
    事实信息量: 35,
    逻辑条理性: 15,
    表达组织能力: 15,
  }
  const scored = original.dimensions.filter((d) => d.status === 'scored')
  const max = scored.reduce((sum, d) => sum + weights[d.name], 0)
  const weighted = scored.reduce(
    (sum, d) => sum + ((d === dimension ? next : d.score) / 4) * weights[d.name],
    0,
  )
  expect(Math.abs(saved.total_score! - (weighted * 100) / max)).toBeLessThanOrEqual(0.051)
  expect(saved.total_score).not.toBe(original.total_score)
  expect(saved.manual_override).toMatchObject({
    count: 1,
    original_total_score: original.total_score,
    history: [
      {
        note,
        total_before: original.total_score,
        total_after: saved.total_score,
        changes: [{ name: dimension.name, ai_score: dimension.score, manual_score: next }],
      },
    ],
  })
  await expect(editor).not.toBeVisible()
  const reread = await observe<Interview>('GET', path, 200, () => page.reload())
  expect(reread.evaluation).toEqual(saved)
  await expect(report.locator('.total-score')).toHaveText(String(saved.total_score))
  await report.locator('.manual-history summary').click()
  await expect(report.locator('.manual-history .revision')).toContainText(note)
  await capture('05-reviewed')
  console.info('评价回读匹配', {
    interview: interview.id,
    questions: original.qa_pairs.length,
    followups: original.execution.followup_count,
    deep: original.execution.deep_count,
    model: original.total_score,
    reviewed: saved.total_score,
    before: dimension.score,
    after: next,
    transcript_sha256: sha(full.transcript!),
    version: original.rule_version,
  })

  // 在另一个时段做改期、取消，保留第一场已复核面试。
  const fillTimes = async (dialog: Locator, minutes: number) => {
    for (const [field, time] of [
      ['start', initial.start_at],
      ['end', initial.end_at],
    ]) {
      const d = new Date(Date.parse(time) + minutes * 60_000)
      const local = new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
      await dialog.locator('#schedule-' + field).fill(local)
    }
  }
  await button('安排面试').click()
  await scheduling.locator('#schedule-candidate').selectOption(resume.id)
  await fillTimes(scheduling, 0)
  const conflict = await observe<{ code: string }>('POST', 'interviews', 409, () =>
    button('确认安排').click(),
  )
  expect(conflict.code).toBe('INTERVIEW_TIME_CONFLICT')
  await expect(scheduling.getByRole('alert')).toBeVisible()
  await fillTimes(scheduling, 120)
  const second = await create<Interview>('interviews', '确认安排')
  const secondPath = 'interviews/' + second.id
  expect(second.id).not.toBe(interview.id)
  await expect(page).toHaveURL('/recruitment/interviews?id=' + second.id)
  await button('调整排期').click()
  await fillTimes(page.getByRole('dialog', { name: '编辑面试' }), 180)
  const changed = await observe<Interview>('PATCH', secondPath, 200, () => button('保存修改').click())
  expect(Date.parse(changed.start_at) - Date.parse(initial.start_at)).toBe(180 * 60_000)
  await observe('PATCH', secondPath, 200, () => button('取消面试').click())
  await expect(detail.locator('[data-status=cancelled]')).toBeVisible()
  const cancelled = await observe<Interview>('GET', secondPath, 200, () => page.reload())
  expect(cancelled).toMatchObject({ schedule_status: 'cancelled', analysis_status: 'not_started' })
  const retained = await observe<Interview>('GET', path, 200, () => page.goto(url))
  expect(retained.evaluation).toEqual(saved)
  console.info('重叠拒绝、同人另场改期取消且首场复核保留', second.id)
})
