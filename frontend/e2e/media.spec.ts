import { expect, test, type Page } from '@playwright/test'
import type { Interview, InterviewEvaluation } from '../src/api'

// 只访问本机前端资源。Chrome 合成音轨，录音和云会议请求全部由本文件拦截。
test.use({
  serviceWorkers: 'block',
  permissions: [],
  trace: 'off',
  video: 'off',
  screenshot: 'off',
})

const raw = '[说话人0] 如何核对复购率？\n[说话人1] 先核对统计周期。'
const corrected = '面试官：如何核对复购率？\n林清禾：先核对统计周期。'
const id = '1be48b05-b62b-46c6-9f1a-effe2e991f3b'
const draftId = '7dd6bb16-1cb3-44f2-8516-d722b89569a0'
const stamp = '2030-01-01T08:00:00Z'
// 与会议的更新时间区分，验证删除请求原样保留面试版本的时区和微秒。
const version = '2030-01-01T16:30:00.123456+08:00'
const scheduled = {
  meeting_id: 'mock-meeting',
  meeting_code: '123456789',
  join_url: 'https://meeting.tencent.com/mock',
  status: 'scheduled',
  operation: 'create',
  state: 'succeeded',
  record: false,
  subject: '合成测试',
  updated_at: stamp,
  error: null,
} satisfies NonNullable<Interview['meeting']>
const quota = {
  code: 'MEETING_QUOTA_EXHAUSTED',
  message: '腾讯会议今日调用额度已用尽（500246），每日 0 点重置。请在额度恢复后再同步。',
}
const report: InterviewEvaluation = {
  total_score: null,
  mode: 'demo',
  score_basis: '有效证据不足',
  dimensions: [],
  qa_pairs: [],
  risk_signals: [],
  summary: '已收到校对后的逐字稿',
  strengths: [],
  risks: [],
  recommendation: '待定',
  confidence: '低',
  insufficient: true,
  notes: ['逐字稿不足 800 字'],
  prompt_version: 'mock',
  rule_version: 'v1.1',
  execution: {
    question_count: 0,
    followup_count: 0,
    deep_count: 0,
    followup_rate: null,
    depth_score: null,
    depth_level: '未知',
    sufficient: false,
    note: '有效问答不足',
  },
}

async function open(
  page: Page,
  baseURL: string | undefined,
  asr: boolean,
  deletion?: 'sync-limited' | 'cancel-limited' | 'success',
) {
  const origin = new URL(baseURL!)
  expect(['127.0.0.1', 'localhost']).toContain(origin.hostname)
  const row: Interview = {
    id,
    candidate_name: '林清禾',
    job_title: '数据分析师',
    job_source: 'jd',
    resume_evaluation_id: 'e1',
    plan_id: null,
    plan_content: null,
    start_at: stamp,
    end_at: '2030-01-01T09:00:00Z',
    schedule_status: 'scheduled',
    analysis_status: 'not_started',
    analysis_error: null,
    analysis_started_at: null,
    created_at: stamp,
    updated_at: version,
    filename: null,
    transcript: null,
    evaluation: null,
    analysis_history: [],
    draft: null,
    meeting: deletion ? { ...scheduled } : null,
  }
  if (deletion) {
    row.analysis_status = 'completed'
    row.transcript = corrected
    row.evaluation = report
  }
  if (deletion === 'sync-limited') {
    row.meeting = {
      ...scheduled,
      operation: 'cancel',
      state: 'failed',
      error: '腾讯会议调用过于频繁或额度已用尽',
    }
  }
  let deleted = false
  const writes: string[] = []
  const unexpected: string[] = []
  await page.route('**/*', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== origin.origin) return route.abort()
    if (url.protocol === 'blob:') return route.continue()
    if (!url.pathname.startsWith('/api/')) {
      if (
        request.method() === 'GET' &&
        ['document', 'script', 'stylesheet', 'image', 'font'].includes(request.resourceType())
      )
        return route.continue()
      return route.abort()
    }
    const path = url.pathname.replace('/api/v1/', '').replace('interviews/' + id, 'detail')
    const key = request.method() + ' ' + path
    const reply = (json: unknown, status = 200) => route.fulfill({ json, status })
    if (key === 'POST auth/refresh') return reply({ access_token: 'mock-session' })
    if (key === 'GET auth/me') return reply({ id: 'u1', username: '模拟操作人', roles: ['user'] })
    if (key === 'GET recruitment/generator') return reply({ mode: 'demo' })
    if (key === 'GET stats/notifications') return reply({ total: 0, items: [], unavailable: [] })
    if (key === 'GET interviews/capabilities') return reply({ asr_enabled: asr, meeting_enabled: true })
    if (key === 'GET interviews') {
      const items = deleted ? [] : [row]
      return reply({ items, total: items.length, page: 1, size: 8 })
    }
    if (key === 'GET detail') {
      if (deleted) return reply({ code: 'NOT_FOUND', message: '面试不存在' }, 404)
      if (row.analysis_status === 'analyzing') {
        row.analysis_status = 'completed'
        row.evaluation = report
      }
      return reply(row)
    }

    writes.push(key)
    if (key === 'DELETE detail' && deletion) {
      const mode = url.searchParams.get('mode')
      if (mode === 'cancel_and_delete' && deletion === 'cancel-limited') {
        row.meeting = { ...scheduled, operation: 'cancel', state: 'failed', error: quota.message }
        return reply(quota, 429)
      }
      deleted = true
      return route.fulfill({ status: 204 })
    }
    if (key === 'POST detail/meeting') {
      row.meeting = { ...scheduled, record: request.postDataJSON().record }
      return reply(row)
    }
    if (key === 'PATCH detail' && row.meeting) {
      if (request.postDataJSON().schedule_status === 'cancelled') {
        row.meeting = { ...row.meeting, operation: 'cancel', status: 'cancelled', join_url: null }
        row.schedule_status = 'cancelled'
        return reply(row)
      }
      row.meeting = { ...row.meeting, operation: 'reschedule', state: 'unknown' }
      return reply({ code: 'MEETING_UNKNOWN', message: '未收到改期结果' }, 502)
    }
    if (key === 'POST detail/meeting/sync' && row.meeting) {
      if (deletion === 'sync-limited') return reply(quota, 429)
      const status = row.meeting.state === 'unknown' ? 'scheduled' : 'completed'
      row.meeting = { ...row.meeting, operation: 'sync', status, state: 'succeeded' }
      return reply(row)
    }
    if (key === 'POST detail/media' || key === 'POST detail/transcript/tencent') {
      const media = key === 'POST detail/media'
      row.draft = {
        id: draftId,
        source: media ? 'media' : 'tencent',
        provider: media ? 'dashscope' : null,
        filename: media ? '面试录音.webm' : '腾讯逐字稿.txt',
        created_at: stamp,
        text: media ? raw : corrected,
      }
      return reply(row)
    }
    if (key === 'POST detail/draft/confirm' && row.draft) {
      row.transcript = request.postDataJSON().text
      row.filename = row.draft.filename
      row.draft = null
      row.analysis_status = 'analyzing'
      row.analysis_started_at = new Date().toISOString()
      return reply(row, 202)
    }
    unexpected.push(key)
    return route.abort()
  })
  await page.goto('/recruitment/interviews?id=' + id)
  await expect(page.locator('#interview-detail h2').first()).toHaveText('林清禾')
  return { writes, unexpected }
}

const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

async function confirmDeletion(page: Page, mode: 'cancel_and_delete' | 'local_only') {
  const [request] = await Promise.all([
    page.waitForRequest((req) => req.method() === 'DELETE'),
    button(page, '确认删除').click(),
  ])
  const url = new URL(request.url())
  expect(url.pathname).toBe('/api/v1/interviews/' + id)
  expect(Object.fromEntries(url.searchParams)).toEqual({ mode, expected_updated_at: version })
}

async function expectDeleted(page: Page) {
  await expect(page.getByText('尚未安排面试', { exact: true })).toBeVisible()
  await page.reload()
  await expect(page.getByText('尚未安排面试', { exact: true })).toBeVisible()
  await expect(page.getByText('林清禾', { exact: true })).toHaveCount(0)
}

async function submitDraft(page: Page) {
  const [request] = await Promise.all([
    page.waitForRequest('**/interviews/' + id + '/draft/confirm'),
    button(page, '确认并分析').click(),
  ])
  expect(request.postDataJSON()).toEqual({ draft_id: draftId, text: corrected })
  await expect(page.locator('.interview-report')).toContainText(report.summary)
  await page.reload()
  await expect(page.locator('.interview-report')).toContainText('暂不计分')
  await expect(button(page, '校对逐字稿')).toHaveCount(0)
  await button(page, '逐字稿').click()
  await expect(page.locator('.transcript')).toHaveText(corrected)
}

test('模拟麦克风经授权录音、试听、转写，刷新后补发言人并回读', async ({ page, baseURL }) => {
  // 替换输入为浏览器生成的音轨，保留真实 MediaRecorder、Blob 和试听控件。
  await page.addInitScript(() => {
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async function syntheticTrack() {
        const context = new AudioContext()
        const out = context.createMediaStreamDestination()
        const tone = context.createOscillator()
        tone.connect(out)
        tone.start()
        await context.resume()
        return out.stream
      },
    })
  })
  const { writes, unexpected } = await open(page, baseURL, true)
  expect(await page.evaluate(() => navigator.mediaDevices.getUserMedia.name)).toBe('syntheticTrack')
  await button(page, '音视频转写').click()
  await button(page, '浏览器录音').click()
  await expect(button(page, '开始录音')).toBeDisabled()
  await page.locator('#audio-consent').check()
  await button(page, '开始录音').click()
  const dialog = page.locator('#transcription-dialog')
  await expect(dialog.locator('.recording')).toContainText(/0:0[1-9]/)
  await button(page, '停止录音').click()
  const audio = dialog.locator('audio')
  await expect(audio).toHaveAttribute('src', /^blob:/)
  await expect.poll(() => audio.evaluate((el: HTMLAudioElement) => el.readyState)).toBeGreaterThan(0)
  await expect(dialog.getByRole('link', { name: '下载录音' })).toHaveAttribute('download', /\.webm$/)
  await expect(button(page, '开始转写')).toHaveAccessibleDescription(/本机提取音轨.*阿里云 DashScope/)
  expect(writes).toEqual([])
  const [upload] = await Promise.all([
    page.waitForRequest('**/interviews/' + id + '/media'),
    button(page, '开始转写').click(),
  ])
  expect(upload.headers()['content-type']).toContain('multipart/form-data')
  const editor = page.locator('#transcript-draft')
  await expect(editor).toHaveValue(raw)
  page.once('dialog', (d) => d.accept())
  await dialog.getByRole('button', { name: '关闭' }).click()
  await page.reload()
  await button(page, '校对逐字稿').click()
  await expect(dialog.locator('.source')).toContainText('阿里云 DashScope')
  await expect(editor).toHaveValue(raw)
  expect(writes).toEqual(['POST detail/media'])
  await editor.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(0, 0))
  await button(page, '标为面试官').click()
  await button(page, '标为林清禾').click()
  await expect(editor).toHaveValue(corrected)
  await submitDraft(page)
  expect(writes).toEqual(['POST detail/media', 'POST detail/draft/confirm'])
  expect(unexpected).toEqual([])
})

test('模拟腾讯会议须同意云录制，同步和取稿后无需 DashScope 也能校对', async ({ page, baseURL }) => {
  const { writes, unexpected } = await open(page, baseURL, false)
  await button(page, '创建腾讯会议').click()
  await expect(page.locator('#meeting-record')).not.toBeChecked()
  await page.locator('#meeting-record').check()
  await expect(button(page, '确认创建')).toBeDisabled()
  expect(writes).toEqual([])
  await page.locator('#record-consent').check()
  const [create] = await Promise.all([
    page.waitForRequest('**/interviews/' + id + '/meeting'),
    button(page, '确认创建').click(),
  ])
  expect(create.postDataJSON()).toEqual({ record: true, consent: true })
  await expect(page.getByRole('link', { name: '加入会议' })).toHaveAttribute(
    'href',
    'https://meeting.tencent.com/mock',
  )
  await button(page, '同步会议状态').click()
  await expect(page.locator('[data-meeting-status]')).toHaveText('已结束')
  await button(page, '获取腾讯逐字稿').click()
  await expect(page.locator('[data-action=transcript]')).toBeDisabled()
  await page.reload()
  await button(page, '校对逐字稿').click()
  await expect(page.locator('#transcript-draft')).toHaveValue(corrected)
  await expect(page.locator('#transcription-dialog .source')).toContainText('腾讯会议')
  expect(writes).toEqual([
    'POST detail/meeting',
    'POST detail/meeting/sync',
    'POST detail/transcript/tencent',
  ])
  await submitDraft(page)
  expect(writes).toHaveLength(4)
  expect(unexpected).toEqual([])
})

test('模拟腾讯改期超时，自动回读、阻止重发，同步后可取消', async ({ page, baseURL }) => {
  const { writes, unexpected } = await open(page, baseURL, false)
  page.on('dialog', (d) => d.accept())
  await button(page, '创建腾讯会议').click()
  await button(page, '确认创建').click()
  await expect(page.locator('[data-meeting-status]')).toHaveText('已预约')
  await button(page, '调整排期').click()
  await button(page, '30 分钟').click()
  await button(page, '保存修改').click()
  await expect(page.locator('[data-operation-state]')).toHaveText('改期结果未知')
  await expect(button(page, '调整排期')).toBeDisabled()
  await expect(button(page, '取消面试')).toBeDisabled()
  await button(page, '同步会议状态').click()
  await expect(button(page, '取消面试')).toBeEnabled()
  await button(page, '取消面试').click()
  await expect(page.locator('[data-meeting-status]')).toHaveText('已取消')
  await expect(page.getByRole('link', { name: '加入会议' })).toHaveCount(0)
  expect(writes).toEqual([
    'POST detail/meeting',
    'PATCH detail',
    'POST detail/meeting/sync',
    'PATCH detail',
  ])
  expect(unexpected).toEqual([])
})

test('同步额度耗尽后可仅删除本地记录，返回不提交，确认后不再请求腾讯', async ({
  page,
  baseURL,
}, info) => {
  const { writes, unexpected } = await open(page, baseURL, false, 'sync-limited')
  await button(page, '同步会议状态').click()
  await expect(page.getByText(/今日调用额度已用尽/).first()).toBeVisible()
  const local = page.getByRole('radio', { name: /仅删除本地记录/ })
  await button(page, '删除记录').click()
  await expect(local).not.toBeChecked()
  await expect(button(page, '确认删除')).toBeDisabled()
  await local.check()
  await button(page, '返回').click()
  await expect(page.locator('.interview-report')).toContainText(report.summary)
  await button(page, '删除记录').click()
  await expect(local).not.toBeChecked()
  await local.check()
  expect(writes).toEqual(['POST detail/meeting/sync'])
  if (process.env.CAPTURE) {
    await page.locator('#delete-interview-dialog').screenshot({
      path: info.outputPath('delete-options.png'),
      animations: 'disabled',
    })
  }
  await confirmDeletion(page, 'local_only')
  await expectDeleted(page)
  expect(writes).toEqual(['POST detail/meeting/sync', 'DELETE detail'])
  expect(unexpected).toEqual([])
})

test('取消腾讯会议并删除失败时，保留面试与报告，不自动改为本地删除', async ({ page, baseURL }) => {
  const { writes, unexpected } = await open(page, baseURL, false, 'cancel-limited')
  await button(page, '删除记录').click()
  await page.getByRole('radio', { name: /取消腾讯会议并删除本地记录/ }).check()
  await confirmDeletion(page, 'cancel_and_delete')
  await expect(page.getByText(/今日调用额度已用尽/).first()).toBeVisible()
  await page.reload()
  await expect(page.locator('.interview-report')).toContainText(report.summary)
  await button(page, '逐字稿').click()
  await expect(page.locator('.transcript')).toHaveText(corrected)
  expect(writes).toEqual(['DELETE detail'])
  expect(unexpected).toEqual([])
})

test('取消腾讯会议并删除本地记录成功只提交一次', async ({ page, baseURL }) => {
  const { writes, unexpected } = await open(page, baseURL, false, 'success')
  await button(page, '删除记录').click()
  const cancel = page.getByRole('radio', { name: /取消腾讯会议并删除本地记录/ })
  await expect(cancel).not.toBeChecked()
  await expect(button(page, '确认删除')).toBeDisabled()
  await cancel.check()
  expect(writes).toEqual([])
  await confirmDeletion(page, 'cancel_and_delete')
  await expectDeleted(page)
  expect(writes).toEqual(['DELETE detail'])
  expect(unexpected).toEqual([])
})
