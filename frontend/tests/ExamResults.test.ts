import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError } from '../src/api'
import { examApi, type ExamResult, type ResultDetail } from '../src/api/exams'
import ExamResults from '../src/views/ExamResults.vue'

const route = { query: {} as Record<string, string> }
vi.mock('vue-router', () => ({ useRoute: () => route }))

const date = '2026-12-15T11:00:00Z'
const paper = {
  id: 'p1',
  title: '新员工培训',
  subject: '考勤',
  share_token: 'token',
  total_score: 20,
  question_count: 2,
  created_at: date,
  updated_at: date,
}
const row: ExamResult = {
  id: 'one',
  exam_id: 'p1',
  exam_name: '第一版培训',
  student_name: '陈明',
  department: '运营组',
  submit_time: date,
  score: 3,
  full_score: 20,
}
const second = { ...row, id: 'two', exam_id: 'old', exam_name: '旧卷', student_name: '李清' }
const answers = [
  {
    id: 'm',
    question_type: 'multiple_choice' as const,
    question_text: '应交哪些资料？',
    options: ['合同', '收据', '发票'],
    score: 3,
    full_score: 6,
    student_answer: ['C'],
    correct_answer: 'AC',
    scoring_method: '本地判分',
  },
  {
    id: 's',
    question_type: 'short_answer' as const,
    question_text: '描述办理流程。',
    options: [],
    score: 0,
    full_score: 14,
    student_answer: '',
    correct_answer: '',
    zero_reason: '模型超时',
  },
]
const detail: ResultDetail = { ...row, questions: answers }
const page = { items: [row, second], total: 2, size: 10, page: 1 }
const empty = { ...page, items: [], total: 0 }
const defaults = { exam_id: '', search: '', department: '' }
enableAutoUnmount(afterEach)

beforeEach(() => {
  route.query = {}
  vi.spyOn(examApi, 'papers').mockResolvedValue({ items: [paper], total: 1, page: 1, size: 100 })
  vi.spyOn(examApi, 'results').mockResolvedValue(page)
  vi.spyOn(examApi, 'result').mockImplementation(async (id) =>
    id === 'one' ? detail : { ...second, questions: answers },
  )
  vi.spyOn(examApi, 'exportResults').mockResolvedValue(new Blob(['合计']))
  vi.spyOn(examApi, 'removeResult').mockResolvedValue()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function view() {
  const pageView = mount(ExamResults, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  return pageView
}

test('从试卷列表进入保留筛选。明细按交卷版本展示，旧卷仍可选，内部评分状态不显示', async () => {
  route.query = { exam_id: 'p1' }
  const v = await view()
  expect(examApi.results).toHaveBeenCalledWith(1, 10, { ...defaults, exam_id: 'p1' })
  expect(v.get('select').text()).toContain('旧卷')
  expect(v.get('.detail h2').text()).toBe('第一版培训')
  expect(v.get('.score').text()).toContain('3 / 20')
  expect(v.findAll('article strong').map((el) => el.text())).toEqual(['3 / 6 分', '0 / 14 分'])
  expect(v.text()).toContain('A. 合同')
  expect(v.text()).toContain('未作答')
  expect(v.text()).not.toMatch(/本地判分|模型超时|待重评|评分方式|记零原因/)
  await v.findAll('button.record')[1].trigger('click')
  await flushPromises()
  expect(v.get('.detail h2').text()).toBe('旧卷')
  expect(v.get('.summary').text()).toContain('李清')
})

test('同卷多位考生从活动定位到指定答卷，删除只针对该答卷', async () => {
  const earlier = { ...row, id: 'earlier', student_name: '李清' }
  route.query = { exam_id: row.exam_id, result_id: earlier.id }
  vi.mocked(examApi.results).mockResolvedValueOnce({ ...page, items: [row, earlier] })
  vi.mocked(examApi.result).mockResolvedValueOnce({ ...earlier, questions: answers })
  const v = await view()
  expect(examApi.result).toHaveBeenCalledWith(earlier.id)
  expect(v.get('[aria-pressed=true]').text()).toContain('李清')
  expect(v.get('.summary').text()).toContain('李清')
  await v.get('.delete').trigger('click')
  await flushPromises()
  expect(examApi.removeResult).toHaveBeenCalledWith(earlier.id)
  expect(v.get('.summary').text()).toContain('陈明')
})

test('活动指定答卷不在第一页也按标识回读，列表重试保留目标，手动查询恢复首条', async () => {
  route.query = { exam_id: row.exam_id, result_id: 'earlier' }
  vi.mocked(examApi.results)
    .mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '暂不可用'))
    .mockResolvedValueOnce({ ...page, items: [row], total: 11 })
  vi.mocked(examApi.result).mockResolvedValueOnce({ ...detail, id: 'earlier', student_name: '李清' })
  const v = await view()
  await v.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(v.get('.detail').text()).toContain('不在当前列表页')
  expect(v.get('.summary').text()).toContain('李清')
  await v.get('form').trigger('submit')
  await flushPromises()
  expect(v.get('.summary').text()).toContain('陈明')
})

test('指定答卷不属于活动中的试卷或无权读取时不展示其他答卷和删除按钮', async () => {
  route.query = { exam_id: row.exam_id, result_id: second.id }
  const v = await view()
  expect(v.get('.detail').text()).toContain('答卷与指定考试不匹配')
  expect(v.find('.delete').exists()).toBe(false)
  vi.mocked(examApi.result).mockRejectedValueOnce(new ApiError('NOT_FOUND', '未找到成绩'))
  await v.get('.detail button').trigger('click')
  await flushPromises()
  expect(v.get('.detail').text()).toContain('未找到成绩')
  expect(v.find('.delete').exists()).toBe(false)
})

test('按试卷、姓名、部门筛选，翻页保留条件，未查询的新条件不可导出，重置清空筛选', async () => {
  vi.mocked(examApi.papers).mockResolvedValueOnce({ items: [paper], page: 1, total: 101, size: 100 })
  const v = await view()
  expect(examApi.papers).toHaveBeenCalledWith(2, 100, '')
  await v.get('select').setValue('old')
  await v.get('[aria-label=考生姓名]').setValue(' 李 ')
  await v.get('[aria-label=部门]').setValue(' 运营组 ')
  expect(v.get<HTMLButtonElement>('.top button').element.disabled).toBe(true)
  vi.mocked(examApi.results).mockResolvedValueOnce({ ...page, total: 11 })
  await v.get('form').trigger('submit')
  await flushPromises()
  const query = { search: '李', department: '运营组', exam_id: 'old' }
  expect(examApi.results).toHaveBeenLastCalledWith(1, 10, query)
  vi.mocked(examApi.results).mockResolvedValueOnce({ ...page, total: 11, page: 2 })
  await v.get('[aria-label=成绩下一页]').trigger('click')
  await flushPromises()
  expect(examApi.results).toHaveBeenLastCalledWith(2, 10, query)
  await v.get('.actions button[type=button]').trigger('click')
  await flushPromises()
  expect(examApi.results).toHaveBeenLastCalledWith(1, 10, defaults)
})

test('快速切换成绩时，迟到的详情不覆盖当前考生', async () => {
  let finish!: (result: ResultDetail) => void
  vi.mocked(examApi.result).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const v = await view()
  await v.findAll('button.record')[1].trigger('click')
  await flushPromises()
  finish(detail)
  await flushPromises()
  expect(v.get('.detail').text()).toContain('李清')
  expect(v.get('.detail').text()).not.toContain('陈明')
})

test('导出使用已应用的筛选条件，调用浏览器下载后释放链接，超限不产生残缺文件', async () => {
  const createObjectURL = vi.fn(() => 'blob:csv')
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  route.query = { exam_id: 'p1' }
  const v = await view()
  await v.get('.top button').trigger('click')
  await flushPromises()
  expect(examApi.exportResults).toHaveBeenCalledWith({ ...defaults, exam_id: 'p1' })
  expect(click).toHaveBeenCalledOnce()
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:csv')
  vi.mocked(examApi.exportResults).mockRejectedValueOnce(new ApiError('EXPORT_TOO_LARGE', '请分批导出'))
  await v.get('.top button').trigger('click')
  await flushPromises()
  expect(v.get('[role=alert]').text()).toContain('请分批导出')
  expect(createObjectURL).toHaveBeenCalledOnce()
})

test('删除需确认，删除失败可再次操作，删除最后一条时自动回到前页', async () => {
  vi.mocked(examApi.results)
    .mockResolvedValueOnce({ ...page, total: 11 })
    .mockResolvedValueOnce({ ...page, total: 11, page: 2, items: [row] })
  const v = await view()
  await v.get('[aria-label=成绩下一页]').trigger('click')
  await flushPromises()
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await v.get('.delete').trigger('click')
  expect(examApi.removeResult).not.toHaveBeenCalled()
  vi.mocked(examApi.removeResult).mockRejectedValueOnce(new ApiError('ERROR', '无法删除'))
  await v.get('.delete').trigger('click')
  await flushPromises()
  expect(v.get('[role=alert]').text()).toContain('无法删除')
  vi.mocked(examApi.results)
    .mockResolvedValueOnce({ ...empty, page: 2, total: 10 })
    .mockResolvedValueOnce({ ...page, total: 10 })
  await v.get('.delete').trigger('click')
  await flushPromises()
  expect(examApi.removeResult).toHaveBeenCalledWith('one')
  expect(examApi.results).toHaveBeenLastCalledWith(1, 10, defaults)
  expect(v.text()).toContain('成绩已删除')
})

test('无记录或无匹配成绩时禁用导出，可以清除条件', async () => {
  route.query = { exam_id: 'deleted' }
  vi.mocked(examApi.results).mockResolvedValue(empty)
  const v = await view()
  expect(v.text()).toContain('未找到符合条件的成绩')
  expect(v.get<HTMLButtonElement>('.top button').element.disabled).toBe(true)
  await v.get('.empty button').trigger('click')
  await flushPromises()
  expect(v.text()).toContain('暂无成绩')
  expect(examApi.result).not.toHaveBeenCalled()
})

test('试卷、列表和明细的加载异常均可单独重试，不回显未知错误原文', async () => {
  vi.mocked(examApi.papers).mockRejectedValueOnce(new Error('private error'))
  vi.mocked(examApi.results).mockRejectedValueOnce(new ApiError('ERROR', '成绩获取失败'))
  vi.mocked(examApi.result).mockRejectedValueOnce(new ApiError('ERROR', '明细获取失败'))
  const v = await view()
  expect(v.text()).toContain('成绩获取失败')
  expect(v.text()).not.toContain('private error')
  await v.get('[role=alert] button').trigger('click')
  await flushPromises()
  await v.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(v.text()).toContain('明细获取失败')
  await v.get('.detail button').trigger('click')
  await flushPromises()
  expect(v.text()).toContain('3 / 20')
  await v.get('.refresh').trigger('click')
  await flushPromises()
  expect(examApi.results).toHaveBeenCalledTimes(3)
})
