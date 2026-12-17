import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError, type Interview } from '../src/api'
import InterviewMeeting from '../src/views/InterviewMeeting.vue'

const api = vi.hoisted(() => ({
  createMeeting: vi.fn(),
  syncMeeting: vi.fn(),
  fetchMeetingTranscript: vi.fn(),
  getInterview: vi.fn(),
}))
vi.mock('../src/api', async (load) => ({
  ApiError: (await load<typeof import('../src/api')>()).ApiError,
  api,
}))

const local = {
  id: 'i1',
  candidate_name: '林一',
  job_title: '数据分析师',
  start_at: '2030-05-01T02:00:00Z',
  end_at: '2030-05-01T03:00:00Z',
  schedule_status: 'scheduled',
  analysis_status: 'not_started',
} as Interview
const meeting: NonNullable<Interview['meeting']> = {
  meeting_id: 'remote',
  meeting_code: '123456789',
  join_url: 'https://meeting.tencent.com/dm/test',
  status: 'scheduled',
  operation: 'create',
  state: 'succeeded',
  error: null,
  record: false,
  subject: '测试面试',
  updated_at: '2030-04-30T00:00:00Z',
}
const bound = { ...local, meeting }
const create = '[data-action=create]'
const sync = '[data-action=sync]'
const transcript = '[data-action=transcript]'
const copy = '[data-action=copy]'

function render(interview: Interview = local, enabled = true) {
  return mount(InterviewMeeting, { props: { interview, enabled, disabled: false } })
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  api.createMeeting.mockResolvedValue(bound)
  api.syncMeeting.mockResolvedValue(bound)
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('仅授权用户的待开始排期可创建，首次打开默认不开录制', async () => {
  const page = render(local, false)
  expect(page.text()).toContain('配置')
  expect(page.find(create).exists()).toBe(false)
  for (const schedule_status of ['cancelled', 'completed', 'ongoing'] as const) {
    await page.setProps({ enabled: true, interview: { ...local, schedule_status } })
    expect(page.find(create).exists()).toBe(false)
  }
  await page.setProps({ interview: local, disabled: true })
  expect(page.get(create).attributes('disabled')).toBeDefined()
  await page.setProps({ disabled: false })
  await page.get('form').trigger('submit')
  expect(api.createMeeting).not.toHaveBeenCalled()
  await page.get(create).trigger('click')
  expect(page.get<HTMLInputElement>('#meeting-record').element.checked).toBe(false)
  expect(api.createMeeting).not.toHaveBeenCalled()
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.createMeeting).toHaveBeenCalledWith('i1', false)
  expect(page.emitted('busy')).toEqual([[true], [false]])
  expect(page.emitted('saved')).toEqual([[bound]])
})

test('选择录制后必须单独确认授权，关闭再开启录制时不沿用授权', async () => {
  const page = render()
  await page.get(create).trigger('click')
  const record = page.get('#meeting-record')
  await record.setValue(true)
  expect(page.get('button[type=submit]').attributes('disabled')).toBeDefined()
  await page.get('form').trigger('submit')
  expect(api.createMeeting).not.toHaveBeenCalled()
  await page.get('#record-consent').setValue(true)
  await record.setValue(false)
  await record.setValue(true)
  expect(page.get<HTMLInputElement>('#record-consent').element.checked).toBe(false)
  await page.get('#record-consent').setValue(true)
  await page.get('form').trigger('submit')
  expect(api.createMeeting).toHaveBeenCalledWith('i1', true)
})

test('已绑定的会议只复制安全链接，会议结束或取消后不再展示入会入口', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  const page = render(bound)
  expect(page.find(create).exists()).toBe(false)
  expect(page.get('a').attributes('href')).toBe(meeting.join_url)
  expect(page.get('a').attributes('rel')).toContain('noreferrer')
  await page.get(copy).trigger('click')
  expect(writeText).toHaveBeenCalledWith(meeting.join_url)
  writeText.mockRejectedValueOnce(new Error())
  await page.get(copy).trigger('click')
  await flushPromises()
  expect(page.get('[role=status]').text()).toContain('复制失败')
  for (const status of ['completed', 'cancelled'] as const) {
    await page.setProps({ interview: { ...local, meeting: { ...meeting, status } } })
    expect(page.find('a').exists()).toBe(false)
    expect(page.find(copy).exists()).toBe(false)
  }
})

test.each([
  'javascript:alert(1)',
  'http://meeting.tencent.com/dm/test',
  'https://meeting.tencent.com.fake.invalid/',
  'https://user@meeting.tencent.com/',
  'https://meeting.tencent.com:443/',
])('不展示或复制不安全入会链接 %s', (join_url) => {
  const page = render({ ...local, meeting: { ...meeting, join_url } })
  expect(page.find('a').exists()).toBe(false)
  expect(page.find(copy).exists()).toBe(false)
})

test('创建超时后只回读状态，结果未明时允许核对，明确失败后允许重新创建', async () => {
  const pending = { ...meeting, meeting_id: null, meeting_code: null, join_url: null }
  const unknown = { ...local, meeting: { ...pending, state: 'unknown' as const } }
  api.createMeeting.mockRejectedValue(new ApiError('MEETING_UNKNOWN', '创建结果未知'))
  api.getInterview.mockResolvedValue(unknown)
  const page = render()
  await page.get(create).trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.createMeeting).toHaveBeenCalledTimes(1)
  expect(api.getInterview).toHaveBeenCalledWith('i1')
  expect(api.syncMeeting).not.toHaveBeenCalled()
  expect(page.emitted('saved')).toEqual([[unknown]])
  await page.setProps({ interview: unknown })
  expect(page.find(create).exists()).toBe(false)
  await page.get(sync).trigger('click')
  await flushPromises()
  expect(api.syncMeeting).toHaveBeenCalledWith('i1')
  await page.setProps({ interview: { ...local, meeting: { ...pending, state: 'pending' } } })
  expect(page.find(create).exists()).toBe(false)
  await page.setProps({ interview: { ...local, meeting: { ...pending, state: 'failed' } } })
  expect(page.find(create).exists()).toBe(true)
})

test.each([
  { status: 409, readFailed: false, retry: true },
  { status: 503, readFailed: false, retry: false },
  { status: 503, readFailed: true, retry: false },
])(
  '创建返回 $status 且回读失败为 $readFailed 时只允许明确拒绝后重试',
  async ({ status, readFailed, retry }) => {
    const page = render()
    api.createMeeting.mockRejectedValue(new ApiError('MEETING_FAILED', '创建未完成', {}, status))
    if (readFailed) api.getInterview.mockRejectedValue(new Error('内部错误'))
    else api.getInterview.mockResolvedValue(local)
    await page.get(create).trigger('click')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(api.createMeeting).toHaveBeenCalledTimes(1)
    expect(page.find(create).exists()).toBe(retry)
    expect(page.get('[role=alert]').text()).toContain('创建未完成')
    expect(page.text()).not.toContain('内部错误')
  },
)

test('创建响应断开但回读已关联时仅呈现实际结果，不提示重复创建', async () => {
  api.createMeeting.mockRejectedValue(new ApiError('NETWORK_ERROR', '请重试'))
  api.getInterview.mockResolvedValue(bound)
  const page = render()
  await page.get(create).trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.createMeeting).toHaveBeenCalledTimes(1)
  expect(page.emitted('saved')).toEqual([[bound]])
  await page.setProps({ interview: bound })
  expect(page.find('[role=alert]').exists()).toBe(false)
  expect(page.text()).toContain('创建成功')
})

test('未授权云录制的会议没有取稿入口', () => {
  expect(render(bound).find(transcript).exists()).toBe(false)
})

test('旧的限额提示不冒充最新状态，手动同步超额时提示可仅删本地', async () => {
  const stale = {
    ...local,
    meeting: { ...meeting, state: 'failed' as const, error: '腾讯会议调用过于频繁或额度已用尽' },
  }
  const page = render(stale)
  expect(page.text()).toContain('上次获取的状态')
  expect(page.text()).toContain('手动同步')
  expect(page.get('[role=alert]').text()).toContain('上次调用受限')
  expect(page.text()).toContain('仅删除本地记录')
  api.syncMeeting.mockRejectedValue(
    new ApiError(
      'MEETING_QUOTA_EXHAUSTED',
      '腾讯会议今日调用额度已用尽（500246），每日 0 点重置。',
      {},
      429,
    ),
  )
  api.getInterview.mockResolvedValue(stale)
  await page.get(sync).trigger('click')
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain('500246')
  expect(page.text()).toContain('仅删除本地记录')
  expect(api.syncMeeting).toHaveBeenCalledOnce()
  expect(page.get('[data-meeting-status]').text()).toBe('已预约')
})

test('逐字稿拉取只提交本地面试 ID，已有未处理草稿时禁止覆盖', async () => {
  const draft = {
    id: 'd1',
    source: 'tencent' as const,
    filename: '会议.txt',
    text: '待校对',
    created_at: meeting.updated_at,
  }
  const recorded = { ...bound, meeting: { ...meeting, record: true } }
  const result = { ...recorded, draft }
  const page = render(recorded)
  api.fetchMeetingTranscript.mockResolvedValue(result)
  await page.get(transcript).trigger('click')
  await flushPromises()
  expect(api.fetchMeetingTranscript).toHaveBeenCalledWith('i1')
  expect(page.emitted('saved')).toEqual([[result]])
  await page.setProps({ interview: result })
  expect(page.get(transcript).attributes('disabled')).toBeDefined()
  await page.get(transcript).trigger('click')
  expect(api.fetchMeetingTranscript).toHaveBeenCalledTimes(1)
})

test('同步期间禁止重复请求，切换面试后忽略旧响应', async () => {
  let resolve!: (data: Interview) => void
  api.syncMeeting.mockReturnValue(new Promise<Interview>((done) => (resolve = done)))
  const page = render(bound)
  await page.get(sync).trigger('click')
  await page.get(sync).trigger('click')
  expect(api.syncMeeting).toHaveBeenCalledTimes(1)
  await page.setProps({ interview: { ...local, id: 'i2' } })
  resolve(bound)
  await flushPromises()
  expect(page.emitted('saved')).toBeUndefined()
  expect(page.get(create).attributes('disabled')).toBeUndefined()
})
