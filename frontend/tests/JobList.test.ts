import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { beforeEach, afterEach, test, vi, expect } from 'vitest'
import JobList from '../src/views/JobList.vue'
import { api, ApiError, type Job } from '../src/api'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))

const job: Job = {
  id: 'abc',
  title: '数据分析师',
  location: '上海',
  salary: '30K',
  experience: null,
  education: null,
  status: 'draft',
  content: 'SQL',
  has_criteria: true,
  created_at: '2026-12-01',
  updated_at: '2026-12-02',
}
const first = { items: [job], page: 1, total: 11, size: 10 }
const empty = { ...first, total: 0, items: [] }
function view() {
  return mount(JobList, { global: { stubs: { RouterLink: RouterLinkStub } } })
}
beforeEach(() => {
  vi.spyOn(api, 'listJobs').mockResolvedValue(first)
  vi.spyOn(api, 'getJob').mockResolvedValue(job)
  vi.spyOn(api, 'saveJob').mockResolvedValue({ ...job, id: 'copied' })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  HTMLDialogElement.prototype.showModal = vi.fn()
  HTMLDialogElement.prototype.close = vi.fn()
})
afterEach(() => {
  vi.restoreAllMocks()
})

test('加载失败可重试，分页与筛选在服务端完成，重置后回第一页', async () => {
  vi.mocked(api.listJobs).mockRejectedValueOnce(new ApiError('FAIL', '加载中断'))
  const wrapper = view()
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('加载中断')
  await wrapper.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('已启用')
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(api.listJobs).toHaveBeenLastCalledWith(2, 10, '', '')
  await wrapper.get('[aria-label="上一页"]').trigger('click')
  await flushPromises()
  await wrapper.findAll('.tabs button')[1].trigger('click')
  await flushPromises()
  expect(api.listJobs).toHaveBeenLastCalledWith(1, 10, 'draft', '')
  vi.mocked(api.listJobs).mockResolvedValueOnce(empty)
  await wrapper.get('input').setValue(' 北京 ')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(api.listJobs).toHaveBeenLastCalledWith(1, 10, 'draft', '北京')
  expect(wrapper.text()).toContain('没有符合条件')
  await wrapper.get('.empty button').trigger('click')
  await flushPromises()
  expect(api.listJobs).toHaveBeenLastCalledWith(1, 10, '', '')
})

test('简历入口将当前岗位带到简历筛选页', async () => {
  const wrapper = view()
  await flushPromises()
  await wrapper.get('.tools button').trigger('click')
  await wrapper
    .findAll('fieldset button')
    .find((b) => b.text().includes('筛选此岗位'))!
    .trigger('click')
  expect(push).toHaveBeenLastCalledWith({ path: '/recruitment/resumes', query: { job: job.id } })
  expect(api.saveJob).not.toHaveBeenCalled()
})

test('复制仅新建 JD，发布时更新原 ID', async () => {
  const wrapper = view()
  await flushPromises()
  await wrapper.get('.tools button').trigger('click')
  await wrapper
    .findAll('fieldset button')
    .find((b) => b.text().includes('标记为已发布'))!
    .trigger('click')
  await flushPromises()
  expect(api.saveJob).toHaveBeenCalledWith({ ...job, status: 'published' }, '', job.id)
  await wrapper.get('.tools button').trigger('click')
  await wrapper
    .findAll('fieldset button')
    .find((b) => b.text().includes('复制'))!
    .trigger('click')
  await flushPromises()
  expect(api.saveJob).toHaveBeenLastCalledWith(
    { ...job, title: '数据分析师（副本）' },
    expect.any(String),
  )
  expect(push).toHaveBeenCalledWith('/recruitment/jd/copied')
})

test('取消不删，失败报告列出受影响记录，成功后显示删除版本数', async () => {
  const failed = [{ kind: 'scoring_criteria', id: '00000000-1234', reason: '事务已回滚' }]
  vi.spyOn(api, 'deleteJob')
    .mockRejectedValueOnce(new ApiError('DELETE_FAILED', '删除失败', { failed }))
    .mockResolvedValue({
      deleted: [
        { kind: 'scoring_criteria', id: 'a' },
        { kind: 'job_description', id: job.id },
      ],
      failed: [],
    })
  const wrapper = view()
  await flushPromises()
  await wrapper.get('.tools button').trigger('click')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await wrapper.get('.remove').trigger('click')
  expect(api.deleteJob).not.toHaveBeenCalled()
  await wrapper.get('.remove').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('标准 00000000 事务已回滚')
  await wrapper.get('.tools button').trigger('click')
  vi.mocked(api.listJobs).mockResolvedValue(empty)
  await wrapper.get('.remove').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('删除 1 版评分标准')
  expect(wrapper.text()).toContain('还没有岗位')
})
