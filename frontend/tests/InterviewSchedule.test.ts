import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError, type Interview } from '../src/api'
import InterviewSchedule from '../src/views/InterviewSchedule.vue'

const requests = vi.hoisted(() => ({
  listEvaluations: vi.fn(),
  createInterview: vi.fn(),
  updateInterview: vi.fn(),
}))
vi.mock('../src/api', async (load) => ({
  ApiError: (await load<typeof import('../src/api')>()).ApiError,
  api: requests,
}))

const first = { id: 'e1', candidate_name: '林一', job_title: '数据分析师' }
const second = { ...first, id: 'e2', candidate_name: '周二' }
const record = {
  ...first,
  id: 'i1',
  resume_evaluation_id: first.id,
  start_at: new Date('2026-12-16T09:00').toISOString(),
  end_at: new Date('2026-12-16T10:00').toISOString(),
  schedule_status: 'scheduled',
  analysis_status: 'not_started',
  evaluation: null,
} as Interview

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  HTMLDialogElement.prototype.showModal = vi.fn()
  HTMLDialogElement.prototype.close = vi.fn()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  requests.listEvaluations.mockResolvedValue({ items: [first], total: 1 })
  requests.createInterview.mockResolvedValue(record)
  requests.updateInterview.mockResolvedValue(record)
})
afterEach(() => vi.restoreAllMocks())

async function open(edited?: Interview, id?: string) {
  const page = mount(InterviewSchedule, { global: { stubs: { RouterLink: RouterLinkStub } } })
  page.vm.open(edited, id)
  await flushPromises()
  return page
}

test('从方案页预选第二页的候选人，跨天排期按本机时区计算并传递绝对时间', async () => {
  vi.spyOn(Date, 'now').mockReturnValue(new Date('2026-12-15T23:14').getTime())
  requests.listEvaluations
    .mockResolvedValueOnce({ items: [first], total: 2 })
    .mockResolvedValueOnce({ items: [second], total: 2 })
  const page = await open(undefined, second.id)
  expect(requests.listEvaluations).toHaveBeenLastCalledWith({ status: 'interview', page: 2, size: 100 })
  expect(page.get<HTMLSelectElement>('select').element.value).toBe(second.id)
  expect(page.get<HTMLInputElement>('#schedule-name').element.value).toBe(second.candidate_name)
  expect(page.get<HTMLInputElement>('#schedule-start').element.value).toBe('2026-12-16T00:00')
  expect(page.get<HTMLInputElement>('#schedule-end').element.value).toBe('2026-12-16T01:00')
  await page.get('select').setValue(first.id)
  await page.get('.duration button').trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(requests.createInterview).toHaveBeenCalledWith({
    resume_evaluation_id: first.id,
    candidate_name: first.candidate_name,
    start_at: new Date('2026-12-16T00:00').toISOString(),
    end_at: new Date('2026-12-16T00:30').toISOString(),
  })
  expect(page.emitted('saved')).toEqual([[record]])
  expect(HTMLDialogElement.prototype.close).toHaveBeenCalled()
})

test('拦截空姓名和无效时段，排期冲突时保留输入以便调整重试', async () => {
  requests.createInterview.mockRejectedValueOnce(
    new ApiError('INTERVIEW_TIME_CONFLICT', '该候选人在所选时段已有面试'),
  )
  const page = await open()
  const form = page.get('form')
  const name = page.get<HTMLInputElement>('#schedule-name')
  await name.setValue('   ')
  await form.trigger('submit')
  expect(page.get('[role=alert]').text()).toContain('请填写候选人姓名')
  await name.setValue('林壹')
  await page.get('#schedule-start').setValue('2026-12-16T09:00')
  await page.get('#schedule-end').setValue('2026-12-16T09:00')
  await form.trigger('submit')
  expect(page.get('[role=alert]').text()).toContain('结束时间必须晚于开始时间')
  expect(requests.createInterview).not.toHaveBeenCalled()
  await page.get('#schedule-end').setValue('2026-12-16T10:00')
  await form.trigger('submit')
  await flushPromises()
  expect(HTMLDialogElement.prototype.close).not.toHaveBeenCalled()
  expect(page.get('[role=alert]').text()).toContain('所选时段已有面试')
  expect(name.element.value).toBe('林壹')
  expect(page.get<HTMLInputElement>('#schedule-start').element.value).toBe('2026-12-16T09:00')
  await page.get('#schedule-start').setValue('2026-12-16T09:30')
  await form.trigger('submit')
  await flushPromises()
  expect(requests.createInterview).toHaveBeenCalledTimes(2)
  expect(page.emitted('saved')).toHaveLength(1)
})

test('名单异常可重试，指定的候选人移出名单后不会误排其他人', async () => {
  requests.listEvaluations.mockRejectedValueOnce(new Error())
  const page = await open(undefined, second.id)
  expect(page.text()).toContain('面试名单读取失败')
  await page.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(page.text()).toContain('该候选人已不在面试名单')
  expect(page.get<HTMLSelectElement>('select').element.value).toBe('')
  expect(page.get('button[type=submit]').attributes('disabled')).toBeDefined()
  requests.listEvaluations.mockResolvedValueOnce({ items: [], total: 0 })
  page.vm.open()
  await flushPromises()
  expect(page.getComponent(RouterLinkStub).props('to')).toBe('/recruitment/resumes')
})

test('面试进行中只改时间无需确认，重复提交只发一次请求', async () => {
  let finish!: (saved: Interview) => void
  requests.updateInterview.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
  const page = await open({ ...record, schedule_status: 'ongoing', analysis_status: 'analyzing' })
  expect(requests.listEvaluations).not.toHaveBeenCalled()
  await page.get('#schedule-end').setValue('2026-12-16T10:30')
  await page.get('form').trigger('submit')
  await page.get('form').trigger('submit')
  expect(window.confirm).not.toHaveBeenCalled()
  expect(requests.updateInterview).toHaveBeenCalledTimes(1)
  expect(requests.updateInterview).toHaveBeenCalledWith(record.id, {
    start_at: record.start_at,
    end_at: new Date('2026-12-16T10:30').toISOString(),
  })
  expect(page.get('button[type=submit]').attributes('disabled')).toBeDefined()
  finish(record)
  await flushPromises()
  expect(page.emitted('saved')).toEqual([[record]])
})

test('分析中改名时说明本次分析会失效，用户可放弃操作', async () => {
  const page = await open({ ...record, analysis_status: 'analyzing' })
  await page.get('#schedule-name').setValue('林壹')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await page.get('form').trigger('submit')
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('本次分析会失效'))
  expect(requests.updateInterview).not.toHaveBeenCalled()
})

test('已结束面试改名时提示旧评价失效，用户确认后仅提交姓名', async () => {
  const page = await open({
    ...record,
    schedule_status: 'completed',
    analysis_status: 'completed',
    evaluation: { total_score: 82 } as Interview['evaluation'],
  })
  expect(page.get('#schedule-start').attributes('disabled')).toBeDefined()
  expect(page.find('.duration').exists()).toBe(false)
  await page.get('#schedule-name').setValue(' 林壹 ')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await page.get('form').trigger('submit')
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('评价失效'))
  expect(requests.updateInterview).not.toHaveBeenCalled()
  await page.get('form').trigger('submit')
  expect(requests.updateInterview).toHaveBeenCalledWith(record.id, { candidate_name: '林壹' })
})

test('迟到的名单不会覆盖后打开的面试，未修改内容时直接关闭', async () => {
  let finish!: (data: unknown) => void
  requests.listEvaluations.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
  const page = await open()
  expect(page.text()).toContain('读取面试名单')
  page.vm.open(record)
  finish({ items: [second], total: 1 })
  await flushPromises()
  expect(page.get<HTMLInputElement>('#schedule-name').element.value).toBe(first.candidate_name)
  await page.get('form').trigger('submit')
  expect(requests.updateInterview).not.toHaveBeenCalled()
  expect(HTMLDialogElement.prototype.close).toHaveBeenCalled()
})
