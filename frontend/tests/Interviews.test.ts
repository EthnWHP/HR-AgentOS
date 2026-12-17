import { defineComponent } from 'vue'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { api, ApiError, type Interview, type InterviewEvaluation } from '../src/api'
import Interviews from '../src/views/Interviews.vue'
import { notificationRevision } from '../src/api/activity'

const session = vi.hoisted(() => ({ mode: 'live' }))
vi.mock('../src/stores/session', () => ({ useSession: () => session }))
vi.mock('../src/api', async (load) => ({
  ApiError: (await load<typeof import('../src/api')>()).ApiError,
  api: {
    interviewCapabilities: vi.fn(),
    listInterviews: vi.fn(),
    getInterview: vi.fn(),
    updateInterview: vi.fn(),
    deleteInterview: vi.fn(),
    analyzeInterview: vi.fn(),
    uploadInterviewMaterial: vi.fn(),
  },
}))

const requests = vi.mocked(api)
const openSchedule = vi.fn()
const schedule = defineComponent({
  emits: ['saved'],
  methods: { open: openSchedule },
  template: '<div />',
})
const report = defineComponent({
  props: ['interview', 'disabled'],
  emits: ['saved'],
  template: '<div>{{ interview.evaluation.summary }}</div>',
})

const first: Interview = {
  id: 'i1',
  resume_evaluation_id: 'e1',
  candidate_name: '林一',
  job_title: '数据分析师',
  job_source: 'jd',
  start_at: '2030-01-01T04:00:00Z',
  end_at: '2030-01-01T05:00:00Z',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  schedule_status: 'scheduled',
  analysis_status: 'not_started',
  analysis_started_at: null,
  analysis_error: null,
  plan_id: 'p1',
  plan_content: '# 复购率的计算口径',
  filename: null,
  transcript: null,
  evaluation: null,
  analysis_history: [],
}
const second: Interview = {
  ...first,
  id: 'i2',
  resume_evaluation_id: 'e2',
  job_source: 'resume',
  candidate_name: '李二',
  plan_content: null,
  plan_id: null,
  job_title: '数据工程师',
}
const transcript = '面试官：如何优化慢查询？\n林一：查看执行计划。<script>示例</script>'
const ready: Interview = {
  ...first,
  analysis_status: 'transcript_ready',
  filename: '记录.txt',
  transcript,
}
const evaluation: InterviewEvaluation = {
  summary: '举例说明了索引设计与场景限制。',
  rule_version: 'v1.1',
  prompt_version: 'test',
  total_score: 75,
  score_basis: '按可评分维度折算',
  mode: 'live',
  recommendation: '待定',
  confidence: '中',
  insufficient: false,
  strengths: [],
  risks: [],
  risk_signals: [],
  notes: [],
  dimensions: [],
  qa_pairs: [],
  execution: {
    question_count: 3,
    followup_count: 1,
    deep_count: 1,
    followup_rate: 0.33,
    depth_level: '一般',
    depth_score: 2,
    sufficient: true,
    note: '',
  },
}
const completed: Interview = { ...ready, analysis_status: 'completed', evaluation }
const list = { items: [first, second], page: 1, size: 8, total: 2 }
const path = '/recruitment/interviews'

function delayed<T>() {
  let finish!: (value: T) => void
  const promise = new Promise<T>((resolve) => {
    finish = resolve
  })
  return { promise, finish }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  requests.interviewCapabilities.mockResolvedValue({ meeting_enabled: false, asr_enabled: true })
  session.mode = 'live'
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true
  })
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false
  })
  requests.listInterviews.mockImplementation(async () => structuredClone(list))
  requests.getInterview.mockImplementation(async (id) => (id === first.id ? first : second))
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

async function open(query = '') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path, component: Interviews },
      { path: '/recruitment/interview-plans', component: { template: '<div />' } },
    ],
  })
  await router.push(path + query)
  const page = mount(RouterView, {
    global: { plugins: [router], stubs: { InterviewSchedule: schedule, InterviewReport: report } },
  })
  await flushPromises()
  async function click(label: string) {
    const button = page
      .findAll('button')
      .find((b) => b.text() === label || b.attributes('aria-label') === label)
    if (!button) throw new Error('缺少操作「' + label + '」')
    await button.trigger('click')
    await flushPromises()
  }
  async function choose(index: number) {
    await page.findAll('.record-list .record')[index].trigger('click')
    await flushPromises()
  }
  async function pick(file: File) {
    const input = page.get('#material-file')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
  }
  async function submit() {
    await page.get('#material-dialog form').trigger('submit')
    await flushPromises()
  }
  return { page, router, click, choose, pick, submit }
}

describe('列表、详情与面试排期', () => {
  it('同页点击待办切换指定面试，保留打开的编辑弹窗', async () => {
    const { page, router } = await open('?id=i1')
    const dialog = document.createElement('dialog')
    dialog.open = true
    document.body.append(dialog)
    try {
      await router.push(path + '?id=i2')
      expect(router.currentRoute.value.query.id).toBe(first.id)
    } finally {
      dialog.remove()
    }
    await router.push(path + '?id=i2')
    await flushPromises()
    expect(page.get('#interview-detail').text()).toContain(second.candidate_name)
    expect(requests.getInterview).toHaveBeenCalledTimes(2)
  })

  it('从方案进入时将评价 ID 带入排期，创建成功后展示新记录及快照', async () => {
    requests.listInterviews.mockResolvedValueOnce({ ...list, items: [], total: 0 })
    const { page, router, click } = await open('?evaluation=e1')
    expect(openSchedule).toHaveBeenCalledWith(undefined, 'e1')
    page.getComponent(schedule).vm.$emit('saved', first)
    await flushPromises()
    expect(router.currentRoute.value.query.id).toBe(first.id)
    await click('方案快照')
    expect(page.get('#interview-detail').text()).toContain('复购率的计算口径')
    await click('调整排期')
    expect(openSchedule.mock.calls.at(-1)?.[0].id).toBe(first.id)
  })

  it('从 URL 读取指定面试，切换后展示逐字稿原文，不解析其中 HTML', async () => {
    requests.getInterview.mockImplementation(async (id) => (id === 'i1' ? ready : second))
    const { page, router, choose, click } = await open('?id=i2')
    expect(page.get('#interview-detail').text()).toContain(second.candidate_name)
    await click('方案快照')
    expect(page.get('#interview-detail').text()).toContain('没有已保存的方案')
    await choose(0)
    expect(router.currentRoute.value.query.id).toBe(first.id)
    await click('逐字稿')
    expect(page.get('#interview-detail').text()).toContain('<script>示例</script>')
    expect(page.find('script').exists()).toBe(false)
  })

  it('延迟到达的面试评价不会覆盖当前候选人', async () => {
    const old = delayed<Interview>()
    requests.getInterview.mockReturnValueOnce(old.promise)
    const { page, choose } = await open()
    await choose(1)
    old.finish(completed)
    await flushPromises()
    expect(page.get('#interview-detail').text()).toContain(second.candidate_name)
    expect(page.findComponent(report).exists()).toBe(false)
  })

  it('快速连续搜索仅显示最后一次请求对应的列表和详情', async () => {
    const { page } = await open()
    const slow = delayed<typeof list>()
    requests.listInterviews
      .mockReturnValueOnce(slow.promise)
      .mockResolvedValueOnce({ ...list, items: [second], total: 1 })
    const form = page.get('form[role=search]')
    await form.get('input').setValue(first.candidate_name)
    await form.trigger('submit')
    await form.get('input').setValue(second.candidate_name)
    await form.trigger('submit')
    await flushPromises()
    slow.finish({ ...list, items: [first], total: 1 })
    await flushPromises()
    expect(page.get('.record-list').text()).toContain(second.candidate_name)
    expect(page.get('#interview-detail').text()).toContain(second.candidate_name)
  })

  it('加载失败后可重试，翻页时保留姓名与排期状态筛选', async () => {
    requests.listInterviews
      .mockRejectedValueOnce(new ApiError('FAIL', '暂时无法查询'))
      .mockResolvedValue({ ...structuredClone(list), total: 20 })
    const { page, click } = await open()
    expect(page.text()).toContain('暂时无法查询')
    await click('重试')
    const form = page.get('form[role=search]')
    await form.get('input[type=search]').setValue(' 林 ')
    await form.trigger('submit')
    await flushPromises()
    await form.get('select').setValue('scheduled')
    await flushPromises()
    await click('下一页')
    expect(requests.listInterviews).toHaveBeenLastCalledWith(
      expect.objectContaining({
        page: 2,
        size: 8,
        search: '林',
        schedule_status: 'scheduled',
      }),
    )
    await click('上一页')
    expect(requests.listInterviews).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1 }))
    requests.listInterviews.mockResolvedValueOnce({ ...list, items: [], total: 0 })
    await form.trigger('submit')
    await flushPromises()
    await click('清除筛选')
    expect(requests.listInterviews).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 1, search: '', schedule_status: '' }),
    )
  })

  it('取消面试仅改变排期，原评价不丢失，删除必须二次确认', async () => {
    const cancelled: Interview = { ...completed, schedule_status: 'cancelled' }
    requests.getInterview.mockResolvedValue(completed)
    requests.updateInterview.mockResolvedValue(cancelled)
    const { page, click } = await open()
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('取消面试')
    expect(requests.updateInterview).not.toHaveBeenCalled()
    requests.getInterview.mockResolvedValue(cancelled)
    await click('取消面试')
    expect(requests.updateInterview).toHaveBeenCalledWith(first.id, { schedule_status: 'cancelled' })
    expect(page.get('#interview-detail [data-status]').attributes('data-status')).toBe('cancelled')
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('删除记录')
    expect(requests.deleteInterview).not.toHaveBeenCalled()
    requests.listInterviews.mockResolvedValue({ ...list, items: [], total: 0 })
    await click('删除记录')
    expect(requests.deleteInterview).toHaveBeenCalledWith(first.id)
    expect(page.findComponent(report).exists()).toBe(false)
  })
})

describe('删除关联腾讯会议的面试', () => {
  const dialog = '#delete-interview-dialog'
  const remote = 'input[value="cancel_and_delete"]'
  const local = 'input[value="local_only"]'
  const meeting: NonNullable<Interview['meeting']> = {
    meeting_id: 'meeting1',
    meeting_code: '123456789',
    join_url: null,
    status: 'scheduled',
    operation: 'create',
    state: 'succeeded',
    record: false,
    subject: '测试预约',
    updated_at: first.updated_at,
    error: null,
  }
  const linked = { ...completed, meeting, updated_at: '2030-01-01T01:02:03.456789+08:00' }
  beforeEach(() => {
    requests.interviewCapabilities.mockResolvedValue({ meeting_enabled: true, asr_enabled: true })
    requests.getInterview.mockImplementation(async (id) => (id === first.id ? linked : second))
  })

  it('取消失败时由用户明确选择仅删除本地，保留时间精度并阻止重复提交', async () => {
    requests.getInterview.mockResolvedValueOnce({
      ...linked,
      meeting: {
        ...meeting,
        operation: 'cancel',
        state: 'failed',
        error: '腾讯会议调用过于频繁或额度已用尽',
      },
    })
    const { page, click } = await open()
    await click('删除记录')
    const form = page.get(dialog + ' form')
    expect(form.text()).toContain(first.candidate_name)
    expect(form.find('input:checked').exists()).toBe(false)
    expect(form.get('button[type=submit]').attributes('disabled')).toBeDefined()
    await form.trigger('submit')
    expect(requests.deleteInterview).not.toHaveBeenCalled()
    const response = delayed<void>()
    requests.deleteInterview.mockReturnValueOnce(response.promise)
    requests.listInterviews.mockResolvedValueOnce({ ...list, items: [second], total: 1 })
    await form.get(local).setValue()
    await form.trigger('submit')
    await form.trigger('submit')
    expect(requests.deleteInterview).toHaveBeenCalledTimes(1)
    expect(requests.deleteInterview).toHaveBeenCalledWith(first.id, {
      mode: 'local_only',
      expected_updated_at: linked.updated_at,
    })
    expect(requests.updateInterview).not.toHaveBeenCalled()
    response.finish()
    await flushPromises()
    expect(page.get('#interview-detail').text()).toContain(second.candidate_name)
  })

  it('取消超额时保留报告，回读详情，不自动改为删除本地记录', async () => {
    const { page, click } = await open()
    requests.deleteInterview.mockRejectedValueOnce(
      new ApiError('MEETING_QUOTA_EXHAUSTED', '腾讯会议今日额度已用尽', {}, 429),
    )
    requests.getInterview.mockClear()
    await click('删除记录')
    await page.get(dialog).get(remote).setValue()
    await page.get(dialog + ' form').trigger('submit')
    await flushPromises()
    expect(requests.deleteInterview).toHaveBeenCalledTimes(1)
    expect(requests.deleteInterview).toHaveBeenCalledWith(first.id, {
      mode: 'cancel_and_delete',
      expected_updated_at: linked.updated_at,
    })
    expect(requests.updateInterview).not.toHaveBeenCalled()
    expect(requests.getInterview).toHaveBeenCalledWith(first.id)
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
    expect(page.find(dialog + '[open]').exists()).toBe(false)
    expect(page.text()).toContain('今日额度已用尽')
    expect(page.text()).toContain('仅删除本地记录')
    await click('删除记录')
    expect(page.get(dialog).find('input:checked').exists()).toBe(false)
  })

  it.each([
    [false, meeting],
    [true, { ...meeting, state: 'unknown' }],
    [true, { ...meeting, state: 'unknown', meeting_id: null }],
    [true, { ...meeting, state: 'pending' }],
  ] as const)('未授权或操作结果未确定时禁用远端取消（用例 %#）', async (enabled, info) => {
    requests.interviewCapabilities.mockResolvedValue({ meeting_enabled: enabled, asr_enabled: true })
    requests.getInterview.mockResolvedValueOnce({ ...linked, meeting: info })
    const { page, click } = await open()
    await click('删除记录')
    expect(page.get(dialog).get(remote).element.matches(':disabled')).toBe(true)
    expect(page.get(dialog).get(local).element.matches(':disabled')).toBe(false)
    await page.get(dialog).get('button[type=button]').trigger('click')
    expect(page.find(dialog + '[open]').exists()).toBe(false)
    expect(requests.deleteInterview).not.toHaveBeenCalled()
  })

  it('切换面试后关闭旧弹窗，不沿用删除选择', async () => {
    const { page, click, choose } = await open()
    await click('删除记录')
    await page.get(dialog).get(local).setValue()
    await choose(1)
    expect(page.find(dialog + '[open]').exists()).toBe(false)
    expect(requests.deleteInterview).not.toHaveBeenCalled()
  })

  it('会议操作刚开始时禁止两种删除，满一分钟后仅允许本地删除', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    requests.getInterview.mockResolvedValueOnce({
      ...linked,
      meeting: { ...meeting, state: 'pending', updated_at: new Date().toISOString() },
    })
    const { page, click } = await open()
    await click('删除记录')
    const form = page.get(dialog)
    expect(form.get(local).element.matches(':disabled')).toBe(true)
    expect(form.get(remote).element.matches(':disabled')).toBe(true)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(form.get(local).element.matches(':disabled')).toBe(false)
    expect(form.get(remote).element.matches(':disabled')).toBe(true)
    expect(requests.deleteInterview).not.toHaveBeenCalled()
  })

  it('确认期间收到新报告，必须核对新版本并重新选择', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    requests.getInterview.mockResolvedValueOnce({
      ...linked,
      analysis_status: 'analyzing',
      analysis_started_at: new Date().toISOString(),
      updated_at: first.updated_at,
      evaluation: null,
    })
    const { page, click } = await open()
    await click('删除记录')
    const form = page.get(dialog + ' form')
    await form.get(local).setValue()
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(form.get('[role=alert]').text()).toContain('已更新')
    await form.trigger('submit')
    expect(requests.deleteInterview).not.toHaveBeenCalled()
    await form.get('button[type=button]').trigger('click')
    await click('删除记录')
    expect(form.find('input:checked').exists()).toBe(false)
    expect(form.get(local).element.matches(':disabled')).toBe(false)
  })

  it.each(['cancelled', 'completed'] as const)('已确认会议为 %s 时沿用原删除确认', async (status) => {
    requests.getInterview.mockResolvedValueOnce({ ...linked, meeting: { ...meeting, status } })
    const { click } = await open()
    await click('删除记录')
    expect(window.confirm).toHaveBeenCalledOnce()
    expect(requests.deleteInterview).toHaveBeenCalledWith(first.id)
  })
})

describe('面试材料、异步分析与复核', () => {
  function analyzing(secondsAgo = 0): Interview {
    return {
      ...ready,
      analysis_status: 'analyzing',
      analysis_started_at: new Date(Date.now() - 1000 * secondsAgo).toISOString(),
    }
  }

  it('排期保存触发的列表刷新迟到时，不覆盖新逐字稿及分析状态', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    const refresh = delayed<typeof list>()
    requests.listInterviews
      .mockResolvedValueOnce({ ...list, items: [], total: 0 })
      .mockReturnValueOnce(refresh.promise)
    requests.uploadInterviewMaterial.mockResolvedValue(analyzing())
    requests.getInterview.mockResolvedValue(completed)
    const { page, click, pick, submit } = await open()
    await click('安排面试')
    expect(openSchedule).toHaveBeenCalled()
    page.getComponent(schedule).vm.$emit('saved', first)
    await flushPromises()
    await click('上传材料')
    await pick(new File([transcript], '记录.txt'))
    await submit()
    await vi.advanceTimersByTimeAsync(2000)
    await click('逐字稿')
    const oldList = structuredClone(list)
    oldList.items.reverse()
    refresh.finish(oldList)
    await flushPromises()
    expect(page.get('.record[aria-pressed=true]').text()).toContain('已分析')
    expect(page.get('#interview-detail').text()).toContain('查看执行计划')
    await click('面试评价')
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
  })

  it('离线模式明确标注示例分析，拖入材料后需主动提交', async () => {
    session.mode = 'demo'
    const { page, click } = await open()
    await click('上传材料')
    const dialog = page.get('#material-dialog')
    expect(dialog.text()).toContain('离线模式仅展示示例分析')
    const file = new File([transcript], '面试记录.txt')
    await dialog.get('.drop').trigger('drop', { dataTransfer: { files: [file] } })
    expect(dialog.text()).toContain(file.name)
    expect(requests.uploadInterviewMaterial).not.toHaveBeenCalled()
    await click('取消')
    await click('上传材料')
    expect(dialog.text()).not.toContain(file.name)
  })

  it('拦截音视频、空文件及超限文件，上传失败时保留有效选择便于重试', async () => {
    const { page, click, pick, submit } = await open()
    await click('上传材料')
    const dialog = page.get<HTMLDialogElement>('#material-dialog')
    expect(dialog.element.open).toBe(true)
    expect(dialog.text()).toContain('发送给已配置的模型服务')
    await pick(new File(['录音'], '面试.mp3'))
    expect(dialog.get('[role=alert]').text()).toContain('暂不支持音视频')
    await pick(new File([], '面试.pdf'))
    expect(dialog.get('[role=alert]').text()).toContain('文件为空')
    const oversized = new File(['正文'], '面试.docx')
    Object.defineProperty(oversized, 'size', { value: 10 * 1024 * 1024 + 1 })
    await pick(oversized)
    expect(dialog.get('[role=alert]').text()).toContain('10 MiB')
    await submit()
    expect(requests.uploadInterviewMaterial).not.toHaveBeenCalled()

    requests.uploadInterviewMaterial
      .mockRejectedValueOnce(new ApiError('INVALID_INPUT', '请检查材料'))
      .mockResolvedValue(completed)
    const file = new File([transcript], '记录.MD')
    await pick(file)
    await submit()
    expect(dialog.get('[role=alert]').text()).toBe('请检查材料')
    expect(dialog.text()).toContain(file.name)
    await submit()
    expect(requests.uploadInterviewMaterial).toHaveBeenLastCalledWith(first.id, file)
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
  })

  it('粘贴的文本转为 TXT，上传后自动轮询，分析成功后停止并展示可复核报告', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    requests.uploadInterviewMaterial.mockResolvedValue(analyzing())
    const { page, click, submit } = await open()
    await click('上传材料')
    await click('粘贴文本')
    const textarea = page.get('#material-text')
    await textarea.setValue('   ')
    await submit()
    expect(requests.uploadInterviewMaterial).not.toHaveBeenCalled()
    await textarea.setValue('  ' + transcript + '\n')
    await submit()
    const [id, file] = requests.uploadInterviewMaterial.mock.calls[0]
    expect(id).toBe(first.id)
    expect(file.name).toMatch(/\.txt$/)
    expect(file.type).toBe('text/plain')
    const reader = new FileReader()
    const content = new Promise((resolve, reject) => {
      reader.onload = () => resolve(reader.result)
      reader.onerror = () => reject(reader.error)
      reader.readAsText(file)
    })
    expect(await content).toBe(transcript)
    expect(requests.analyzeInterview).not.toHaveBeenCalled()
    expect(page.get('#interview-detail [data-analysis]').attributes('data-analysis')).toBe('analyzing')
    requests.getInterview.mockClear().mockResolvedValue({ ...completed })
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(requests.getInterview).toHaveBeenCalledWith(first.id)
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
    await vi.advanceTimersByTimeAsync(4000)
    expect(requests.getInterview).toHaveBeenCalledTimes(1)
    page.getComponent(report).vm.$emit('saved', { ...evaluation, summary: '已完成人工复核' })
    await flushPromises()
    expect(page.getComponent(report).text()).toContain('已完成人工复核')
  })

  it('上传中的材料不允许重复提交，取消后重开弹窗不会沿用旧文本', async () => {
    const { page, click, submit, pick } = await open()
    await click('上传材料')
    await click('粘贴文本')
    await page.get('#material-text').setValue(transcript)
    await click('取消')
    await click('上传材料')
    await click('粘贴文本')
    expect(page.get<HTMLTextAreaElement>('#material-text').element.value).toBe('')
    await click('选择文件')
    await pick(new File([transcript], '面试.docx'))
    const upload = delayed<Interview>()
    requests.uploadInterviewMaterial.mockReturnValueOnce(upload.promise)
    await submit()
    expect(page.get('#material-dialog button[type=submit]').attributes('disabled')).toBeDefined()
    await submit()
    expect(requests.uploadInterviewMaterial).toHaveBeenCalledTimes(1)
    upload.finish(completed)
    await flushPromises()
    expect(page.get<HTMLDialogElement>('#material-dialog').element.open).toBe(false)
  })

  it('切换到其他面试后停止轮询旧记录', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    requests.getInterview.mockResolvedValueOnce(analyzing())
    const { page, choose } = await open()
    await choose(1)
    requests.getInterview.mockClear()
    await vi.advanceTimersByTimeAsync(6000)
    expect(requests.getInterview).not.toHaveBeenCalled()
    expect(page.get('#interview-detail').text()).toContain(second.candidate_name)
  })

  it('分析失败保留原因，手动重试失败后可再次提交，不重复上传', async () => {
    requests.getInterview.mockResolvedValue({
      ...ready,
      analysis_status: 'failed',
      analysis_error: '模型未返回有效评价',
    })
    requests.analyzeInterview
      .mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '连接已断开'))
      .mockResolvedValue(completed)
    const { page, click } = await open()
    expect(page.get('#interview-detail').text()).toContain('模型未返回有效评价')
    const revision = notificationRevision.value
    await click('重试分析')
    expect(page.text()).toContain('连接已断开')
    expect(notificationRevision.value).toBe(revision)
    await click('重试分析')
    expect(notificationRevision.value).toBe(revision + 1)
    expect(requests.analyzeInterview).toHaveBeenLastCalledWith(first.id)
    expect(requests.uploadInterviewMaterial).not.toHaveBeenCalled()
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
  })

  it('分析超时不自动重新调用模型，用户可以手动重试', async () => {
    requests.getInterview.mockResolvedValue(analyzing(601))
    requests.analyzeInterview.mockResolvedValue(completed)
    const { click } = await open()
    expect(requests.analyzeInterview).not.toHaveBeenCalled()
    await click('重试分析')
    expect(requests.analyzeInterview).toHaveBeenCalledWith(first.id)
  })

  it('其他窗口已发起分析时恢复查询，轮询断网后只重读详情', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    requests.getInterview
      .mockResolvedValueOnce(ready)
      .mockResolvedValueOnce(analyzing())
      .mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络中断'))
      .mockResolvedValue(completed)
    requests.analyzeInterview.mockRejectedValueOnce(new ApiError('ANALYSIS_RUNNING', '分析正在进行'))
    const { page, click } = await open()
    await click('开始分析')
    expect(page.get('#interview-detail [data-analysis]').attributes('data-analysis')).toBe('analyzing')
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(page.text()).toContain('网络中断')
    await click('重试')
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
    expect(page.text()).not.toContain('分析正在进行')
    expect(requests.analyzeInterview).toHaveBeenCalledTimes(1)
  })

  it('放弃替换或重新分析时保留现有报告', async () => {
    requests.getInterview.mockResolvedValue(completed)
    const { page, click, pick, submit } = await open()
    vi.mocked(window.confirm).mockReturnValue(false)
    await click('重新分析')
    expect(requests.analyzeInterview).not.toHaveBeenCalled()
    await click('上传材料')
    await pick(new File(['新的文本'], '更新.txt'))
    await submit()
    expect(requests.uploadInterviewMaterial).not.toHaveBeenCalled()
    expect(page.getComponent(report).text()).toContain(evaluation.summary)
  })

  it('改名后保留逐字稿，旧评价归入变更记录，等待人工发起分析', async () => {
    const renamed: Interview = {
      ...ready,
      schedule_status: 'completed',
      candidate_name: '林奕',
      analysis_history: [
        {
          reason: '修改候选人姓名',
          at: ready.updated_at,
          candidate_name: first.candidate_name,
          filename: ready.filename,
          transcript,
          evaluation,
        },
      ],
    }
    requests.getInterview.mockResolvedValue({ ...completed, schedule_status: 'completed' })
    const { page, click } = await open()
    await click('修改姓名')
    expect(openSchedule.mock.calls.at(-1)?.[0].id).toBe(first.id)
    requests.getInterview.mockResolvedValue(renamed)
    page.getComponent(schedule).vm.$emit('saved', renamed)
    await flushPromises()
    expect(page.get('#interview-detail').text()).toContain(renamed.candidate_name)
    expect(page.findComponent(report).exists()).toBe(false)
    expect(requests.analyzeInterview).not.toHaveBeenCalled()
    await click('变更记录')
    const history = page.get('#interview-detail').text()
    expect(history).toContain('修改候选人姓名')
    expect(history).toContain(first.candidate_name)
    expect(history).toContain(evaluation.summary)
    await click('逐字稿')
    expect(page.get('#interview-detail').text()).toContain('查看执行计划')
    await click('面试评价')
    requests.analyzeInterview.mockResolvedValue({ ...completed, candidate_name: renamed.candidate_name })
    await click('开始分析')
    expect(requests.analyzeInterview).toHaveBeenCalledWith(first.id)
  })
})
