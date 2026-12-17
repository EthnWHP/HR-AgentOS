import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { reactive } from 'vue'
import { api, ApiError, type Job, type Evaluation, type EvaluationSummary } from '../src/api'
import ResumeScreening from '../src/views/ResumeScreening.vue'
import { notificationRevision } from '../src/api/activity'

const { push, session } = vi.hoisted(() => ({ push: vi.fn(), session: { mode: 'live' } }))
const route = reactive({ query: {} as Record<string, string> })
vi.mock('vue-router', () => ({ useRouter: () => ({ push }), useRoute: () => route }))
vi.mock('../src/stores/session', () => ({ useSession: () => session }))
vi.mock('../src/api', async (load) => ({
  ApiError: (await load<typeof import('../src/api')>()).ApiError,
  api: {
    listJobs: vi.fn(),
    listEvaluations: vi.fn(),
    getEvaluation: vi.fn(),
    evaluateResume: vi.fn(),
    setEvaluationStatus: vi.fn(),
    deleteEvaluation: vi.fn(),
    downloadResume: vi.fn(),
    exportResumes: vi.fn(),
  },
}))

const requests = vi.mocked(api)
const job: Job = {
  id: 'jd-1',
  title: '数据分析师',
  location: '上海',
  salary: '20K-30K',
  experience: '3年',
  education: '本科',
  content: '负责经营指标分析',
  status: 'draft',
  has_criteria: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}
const noCriteria = { ...job, id: 'jd-2', title: '数据工程师', has_criteria: false }
const jobs = { items: [job, noCriteria], size: 100, page: 1, total: 2 }

const summary: EvaluationSummary = {
  id: 'e1',
  job_description_id: job.id,
  job_title: job.title,
  criteria_id: 'c1',
  criteria_version: 2,
  filename: '林一.TXT',
  candidate_name: '林一',
  candidate_position: '运营分析',
  work_years: 3,
  education: '本科',
  school: '示例大学',
  total_score: 80,
  model_score: 88,
  status: 'pending',
  mode: 'live',
  created_at: job.created_at,
  updated_at: job.updated_at,
}
const other = {
  ...summary,
  id: 'e2',
  filename: '李二.md',
  candidate_name: '李二',
  criteria_id: null,
  criteria_version: null,
  model_score: 76,
  total_score: 76,
}
const history = { items: [summary, other], total: 2, page: 1, size: 10 }
const first: Evaluation = {
  ...summary,
  metrics: [{ name: '技能', score: 88, max: 110, reason: '掌握窗口函数' }],
  resume_text: '经营指标分析<script>unsafe()</script>',
  jd_content: job.content,
  criteria_content: '技能满分 110',
}
const second: Evaluation = {
  ...first,
  ...other,
  metrics: [{ name: '技能', score: 76, max: 100, reason: '构建数据仓库' }],
  resume_text: '有 Spark 实战经验',
  criteria_content: '内置通用标准',
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  route.query = {}
  session.mode = 'live'
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  HTMLDialogElement.prototype.showModal = vi.fn()
  HTMLDialogElement.prototype.close = vi.fn()
  requests.listJobs.mockResolvedValue(jobs)
  requests.listEvaluations.mockResolvedValue(history)
  requests.getEvaluation.mockImplementation(async (id) => (id === first.id ? first : second))
  requests.evaluateResume.mockResolvedValue(first)
  requests.deleteEvaluation.mockResolvedValue(undefined)
  requests.downloadResume.mockResolvedValue(new Blob(['附件']))
  requests.exportResumes.mockResolvedValue(new Blob(['压缩包']))
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function openPage() {
  const page = mount(ResumeScreening, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  function button(label: string) {
    const match = page
      .findAll('button')
      .find((b) => b.text() === label || b.attributes('aria-label') === label)
    if (!match) throw new Error(`没有找到按钮「${label}」`)
    return match
  }
  async function click(label: string) {
    await button(label).trigger('click')
    await flushPromises()
  }
  async function chooseFiles(...files: File[]) {
    const input = page.get('dialog input[type=file]')
    Object.defineProperty(input.element, 'files', { value: files, configurable: true })
    await input.trigger('change')
  }
  return { page, button, click, chooseFiles }
}

test('从待办进入时，仅用合法的待定状态筛选首屏', async () => {
  route.query.status = 'pending'
  const { page } = await openPage()
  expect(page.get<HTMLSelectElement>('[aria-label="按状态筛选"]').element.value).toBe('pending')
  expect(requests.listEvaluations).toHaveBeenCalledWith(
    expect.objectContaining({ page: 1, status: 'pending' }),
  )
})

test('同页点击待办会清除旧岗位和指定评价，重新加载待定列表', async () => {
  route.query = { job: job.id, evaluation: second.id }
  const { page } = await openPage()
  route.query = { status: 'pending' }
  await flushPromises()
  expect(requests.listEvaluations).toHaveBeenLastCalledWith(
    expect.objectContaining({ status: 'pending', job_description_id: undefined }),
  )
  expect(page.get('.details').text()).toContain(first.candidate_name)
})

test('智能助手的简历评价链接按评价 ID 进入，不默认选择第一页第一份', async () => {
  route.query = { job: job.id, evaluation: second.id }
  requests.listEvaluations.mockResolvedValue({ ...history, items: [summary] })
  const { page } = await openPage()
  expect(requests.getEvaluation).toHaveBeenCalledWith(second.id)
  expect(page.get('.details').text()).toContain(second.candidate_name)
})

test('优先显示招聘岗位，保留简历自述、标准版本、原文和归一化分数', async () => {
  const { page, click } = await openPage()
  expect(requests.getEvaluation).toHaveBeenCalledWith(first.id)
  for (const text of [first.job_title, first.candidate_position, 'v2']) {
    expect(page.get('.details').text()).toContain(text)
  }
  expect(page.get('.details .status').text()).toBe('待定')
  expect(page.get('.resume-text').text()).toContain('经营指标分析')
  expect(page.get('.metrics').text()).toContain('掌握窗口函数')
  expect(page.get('.score-total').text()).toContain('80')
  expect(page.get('.metrics').text()).toContain('原始得分 88')
  expect(page.find('script').exists()).toBe(false)
  expect(requests.setEvaluationStatus).not.toHaveBeenCalled()
  await click('查看评分标准')
  expect(page.get('dialog[aria-label="评分依据"]').text()).toContain(first.criteria_content)
  await page.get('dialog[aria-label="评分依据"] button').trigger('click')
})

test('岗位加载错误可重试，翻页读取全部岗位，上传选项保留归档标识', async () => {
  requests.listJobs
    .mockRejectedValueOnce(new ApiError('FAIL', '岗位暂不可用'))
    .mockResolvedValueOnce({ ...jobs, items: [{ ...job, status: 'archived' }] })
    .mockResolvedValueOnce({ ...jobs, items: [noCriteria], page: 2 })
  const { page, click, button } = await openPage()
  expect(page.get('[role=alert]').text()).toContain('岗位暂不可用')
  expect(button('上传简历').attributes('disabled')).toBeDefined()
  await click('重新加载')
  expect(requests.listJobs).toHaveBeenLastCalledWith(2, 100, '', '')
  await click('上传简历')
  expect(page.get('#upload-job').text()).toContain(noCriteria.title)
  expect(page.get('#upload-job').text()).toContain(job.title + '（已归档）')
})

test('从岗位进入后按该岗位筛选，上传默认选中它且回读不混入其他岗位', async () => {
  route.query.job = job.id
  const { page, click, chooseFiles } = await openPage()
  expect(requests.listEvaluations).toHaveBeenCalledWith(
    expect.objectContaining({ job_description_id: job.id }),
  )
  await click('上传简历')
  expect(page.get<HTMLSelectElement>('#upload-job').element.value).toBe(job.id)
  await chooseFiles(new File(['林一'], '候选人.txt'))
  const revision = notificationRevision.value
  await click('开始评分')
  expect(notificationRevision.value).toBe(revision + 1)
  expect(requests.listEvaluations).toHaveBeenCalledTimes(2)
  expect(requests.listEvaluations).toHaveBeenLastCalledWith(
    expect.objectContaining({ job_description_id: job.id }),
  )
})

test('筛选列表和详情的读取失败分别重试，不重复上传', async () => {
  requests.listEvaluations.mockRejectedValueOnce(new ApiError('FAIL', '列表读取失败'))
  requests.getEvaluation.mockRejectedValueOnce(new ApiError('FAIL', '评价详情读取失败'))
  const { page, click } = await openPage()
  expect(page.get('[role=alert]').text()).toContain('列表读取失败')
  await click('重新加载')
  expect(page.get('[role=alert]').text()).toContain('评价详情读取失败')
  await click('重试')
  expect(page.get('.metrics').text()).toContain('掌握窗口函数')
  expect(requests.listEvaluations).toHaveBeenCalledTimes(2)
  expect(requests.evaluateResume).not.toHaveBeenCalled()
})

test('上传时间使用本地日历，筛选为空时允许清除条件', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2026, 0, 2, 0, 15))
  try {
    const { page, click } = await openPage()
    requests.listEvaluations.mockResolvedValueOnce({ ...history, items: [], total: 0 })
    await page.get('select[aria-label="上传时间"]').setValue('3')
    await flushPromises()
    expect(requests.listEvaluations).toHaveBeenLastCalledWith(
      expect.objectContaining({ start_date: '2025-12-31' }),
    )
    expect(page.text()).toContain('没有符合条件的简历')
    await click('清除筛选')
    expect(requests.listEvaluations.mock.lastCall?.[0].start_date).toBeUndefined()
    expect(page.findAll('.candidate')).toHaveLength(2)
  } finally {
    vi.useRealTimers()
  }
})

test('服务端分页，搜索和组合筛选回到第一页', async () => {
  requests.listEvaluations.mockResolvedValue({ ...history, total: 32 })
  const { page, click } = await openPage()
  await click('下一页')
  expect(requests.listEvaluations).toHaveBeenLastCalledWith(
    expect.objectContaining({ page: 2, size: 10 }),
  )
  await click('上一页')
  await page.get('input[type=search]').setValue('  林  ')
  await page.get('form').trigger('submit')
  await flushPromises()
  for (const [label, value] of [
    ['按状态筛选', 'pending'],
    ['按岗位筛选', job.id],
    ['最低分', '80'],
    ['每页条数', '20'],
  ]) {
    await page.get(`select[aria-label="${label}"]`).setValue(value)
    await flushPromises()
  }
  expect(requests.listEvaluations).toHaveBeenLastCalledWith(
    expect.objectContaining({
      page: 1,
      size: 20,
      status: 'pending',
      search: '林',
      job_description_id: job.id,
      min_score: 80,
    }),
  )
})

test('晚到的旧评价不能覆盖新选择的详情', async () => {
  let finish!: (item: Evaluation) => void
  requests.getEvaluation.mockReturnValueOnce(
    new Promise<Evaluation>((resolve) => {
      finish = resolve
    }),
  )
  const { page } = await openPage()
  await page.findAll('.candidate')[1].trigger('click')
  await flushPromises()
  expect(requests.getEvaluation).toHaveBeenLastCalledWith(second.id)
  finish(first)
  await flushPromises()
  expect(page.text()).toContain('构建数据仓库')
  expect(page.text()).not.toContain('掌握窗口函数')
})

test('没有岗位评分标准时，不得静默使用通用标准', async () => {
  const { page, click, button, chooseFiles } = await openPage()
  await click('上传简历')
  await page.get('#upload-job').setValue(noCriteria.id)
  const file = new File(['姓名 林一'], '林一.md')
  await chooseFiles(file)
  expect(page.text()).toContain('评分会将简历正文发送给已配置的模型服务')
  expect(button('开始评分').attributes('disabled')).toBeDefined()
  expect(requests.evaluateResume).not.toHaveBeenCalled()
  await page.get('dialog input[type=checkbox]').setValue(true)
  await page.get('#upload-job').setValue(job.id)
  await page.get('#upload-job').setValue(noCriteria.id)
  expect(button('开始评分').attributes('disabled')).toBeDefined()
  await page.get('dialog input[type=checkbox]').setValue(true)
  await click('开始评分')
  expect(requests.evaluateResume).toHaveBeenCalledWith(noCriteria.id, file, true)
  expect(HTMLDialogElement.prototype.close).toHaveBeenCalled()
})

test('离线演示标明模式，移除文件后不能发起评分', async () => {
  session.mode = 'demo'
  requests.listEvaluations.mockResolvedValueOnce({ ...history, items: [], total: 0 })
  const { page, click, button, chooseFiles } = await openPage()
  await click('上传第一份简历')
  expect(page.text()).toContain('离线演示')
  await page.get('#upload-job').setValue(job.id)
  await chooseFiles(new File(['林一'], '简历.docx'), new File([], '空白.txt'))
  expect(button('开始评分').attributes('disabled')).toBeUndefined()
  await click('移除 简历.docx')
  expect(page.text()).toContain('文件为空')
  expect(button('开始评分').attributes('disabled')).toBeDefined()
  await click('取消')
  expect(requests.evaluateResume).not.toHaveBeenCalled()
})

test('扩展名异常和超限文件在本地拦截，混合上传逐项显示结果', async () => {
  requests.evaluateResume.mockRejectedValueOnce(new ApiError('NO_TEXT', '该文件无可提取正文'))
  const { page, click, chooseFiles } = await openPage()
  await click('上传简历')
  await page.get('#upload-job').setValue(job.id)
  const invalid = new File(['X'], '附件.csv')
  const large = new File(['X'], '超限.pdf')
  Object.defineProperty(large, 'size', { value: 10 * 1024 * 1024 + 1 })
  const scan = new File(['%PDF'], '扫描件.pdf')
  const ok = new File(['姓名 林一'], '林一.TXT')
  await chooseFiles(invalid, large, scan, ok)
  await click('开始评分')
  expect(requests.evaluateResume.mock.calls.map(([id, file]) => [id, file.name])).toEqual([
    [job.id, scan.name],
    [job.id, ok.name],
  ])
  for (const message of ['不支持该格式', '文件超过 10 MiB', '该文件无可提取正文', '80 分 · 已保存']) {
    expect(page.get('dialog[aria-labelledby="upload-title"]').text()).toContain(message)
  }
  expect(requests.listEvaluations).toHaveBeenCalledTimes(2)
  await click('重试未完成项')
  expect(requests.evaluateResume).toHaveBeenCalledTimes(3)
  expect(requests.evaluateResume).toHaveBeenLastCalledWith(job.id, scan, false)
})

test('批量评分时页面已卸载，不再发送后续文件', async () => {
  let finish!: (item: Evaluation) => void
  requests.evaluateResume.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  const { page, click } = await openPage()
  await click('上传简历')
  await page.get('#upload-job').setValue(job.id)
  await page.get('.dropzone').trigger('drop', {
    dataTransfer: { files: [new File(['林一'], '林一.txt'), new File(['李二'], '李二.txt')] },
  })
  await click('开始评分')
  expect(requests.evaluateResume).toHaveBeenCalledTimes(1)
  page.unmount()
  finish(first)
  await flushPromises()
  expect(requests.evaluateResume).toHaveBeenCalledTimes(1)
})

test('人工确认后才标为不通过或进入面试，失败时留在当前简历', async () => {
  const revision = notificationRevision.value
  requests.setEvaluationStatus
    .mockRejectedValueOnce(new ApiError('FAIL', '未能保存分流'))
    .mockResolvedValueOnce({ ...first, status: 'rejected' })
    .mockResolvedValueOnce({ ...first, status: 'interview' })
  const { page, click } = await openPage()
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('不通过')
  expect(requests.setEvaluationStatus).not.toHaveBeenCalled()
  await click('面试')
  expect(page.text()).toContain('未能保存分流')
  expect(notificationRevision.value).toBe(revision)
  expect(push).not.toHaveBeenCalled()
  await click('不通过')
  expect(requests.setEvaluationStatus).toHaveBeenLastCalledWith(first.id, 'rejected')
  expect(notificationRevision.value).toBe(revision + 1)
  await click('面试')
  expect(requests.setEvaluationStatus).toHaveBeenLastCalledWith(first.id, 'interview')
  expect(push).toHaveBeenCalledWith('/recruitment/interview-plans?evaluation=' + first.id)
})

test('单独下载所选简历，批量导出只包括勾选的记录', async () => {
  const clickLink = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const revoke = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:resume'), revokeObjectURL: revoke })
  const { page, click } = await openPage()
  await click('下载原件')
  expect(requests.downloadResume).toHaveBeenCalledWith(first.id)
  await page.get('[aria-label="全选本页"]').setValue(true)
  requests.exportResumes.mockRejectedValueOnce(new ApiError('FAIL', '导出失败'))
  await click('导出选中（2）')
  expect(page.get('[role=alert]').text()).toContain('导出失败')
  expect(clickLink).toHaveBeenCalledTimes(1)
  await click('导出选中（2）')
  expect(requests.exportResumes).toHaveBeenCalledWith([first.id, second.id])
  expect(clickLink).toHaveBeenCalledTimes(2)
  expect(revoke).toHaveBeenCalledTimes(2)
})

test('取消删除时保留记录，成功删除后移除旧详情', async () => {
  const { page, click } = await openPage()
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await click('删除')
  expect(requests.deleteEvaluation).not.toHaveBeenCalled()
  requests.listEvaluations.mockResolvedValue({ ...history, items: [second], total: 1 })
  await click('删除')
  expect(requests.deleteEvaluation).toHaveBeenCalledWith(first.id)
  expect(page.text()).not.toContain('掌握窗口函数')
})
