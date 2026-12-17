import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '../src/api'
import { activityApi, activityTarget, type ActivityPage } from '../src/api/activity'
import Activities from '../src/views/Activities.vue'

const id = '6698b4b8-965d-4ba0-a170-ae54dc713fef'
const job = '209dd607-3598-401a-9199-b8346ef6c1ea'
const row = {
  id: 'resume:' + id,
  kind: 'resume',
  title: '完成简历评价',
  description: '候选人甲 · 数据分析师',
  route: '/recruitment/resumes',
  params: { job, evaluation: id },
  created_at: '2026-12-15T11:52:00Z',
}
const first: ActivityPage = { items: [row], total: 1, size: 20, page: 1, unavailable: [] }
const empty = { ...first, items: [], total: 0 }

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function view(compact = false) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:rest(.*)*', component: { template: '<main />' } }],
  })
  await router.push(compact ? '/dashboard' : '/activities')
  const page = mount(Activities, { props: { compact }, global: { plugins: [router] } })
  await flushPromises()
  return { page, router }
}

test('首页只请求最近四条，可查看全部，也可定位到具体评价', async () => {
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...first, size: 4 }))
    .mockResolvedValueOnce(Response.json({ items: [], total: 0, unavailable: [] }))
  vi.stubGlobal('fetch', request)
  const { page, router } = await view(true)
  expect(request.mock.calls[0][0]).toBe('/api/v1/stats/recent-activities?page=1&size=4')
  expect(page.get('h2').text()).toBe('最近活动')
  expect(page.find('select').exists()).toBe(false)
  expect(page.get('a[href="/activities"]').text()).toBe('查看全部')
  expect(page.get('time').text()).toContain('19:52')
  await page.get('li a').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe(row.route)
  expect(router.currentRoute.value.query).toEqual(row.params)
  await activityApi.notifications()
  expect(request.mock.calls[1][0]).toBe('/api/v1/stats/notifications')
})

test('活动按服务端顺序展示，翻页由接口处理，筛选回到第一页', async () => {
  const other = {
    ...row,
    id: 'jd:' + job,
    kind: 'jd',
    title: '创建岗位',
    route: '/recruitment/jd/' + job,
    params: {},
  }
  const recent = vi
    .spyOn(activityApi, 'recent')
    .mockResolvedValueOnce({ ...first, total: 21, items: [row, other] })
    .mockResolvedValueOnce({ ...first, total: 21, page: 2 })
    .mockResolvedValueOnce(empty)
  const { page } = await view()
  expect(page.findAll('li strong').map((node) => node.text())).toEqual(['完成简历评价', '创建岗位'])
  expect(page.get('small').text()).toBe('共 21 条')
  await page.get('[aria-label="活动下一页"]').trigger('click')
  await flushPromises()
  expect(recent).toHaveBeenLastCalledWith({ page: 2, size: 20 })
  expect(page.get<HTMLButtonElement>('[aria-label="活动下一页"]').element.disabled).toBe(true)
  await page.get('select').setValue('document')
  await flushPromises()
  expect(recent).toHaveBeenLastCalledWith({ page: 1, size: 20, kind: 'document' })
  expect(page.text()).toContain('该类型暂无活动')
  expect(page.find('li').exists()).toBe(false)
})

test('切换筛选后，晚到的旧查询不能覆盖列表，记录删除后自动退回最后一页', async () => {
  let finish!: (data: ActivityPage) => void
  const recent = vi
    .spyOn(activityApi, 'recent')
    .mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    .mockResolvedValueOnce({ ...first, total: 21 })
    .mockResolvedValueOnce({ ...empty, total: 1, page: 2 })
    .mockResolvedValueOnce(first)
  const { page } = await view()
  expect(page.text()).toContain('正在加载')
  await page.get('select').setValue('resume')
  await flushPromises()
  finish(empty)
  await flushPromises()
  await page.get('[aria-label="活动下一页"]').trigger('click')
  await flushPromises()
  expect(recent).toHaveBeenLastCalledWith({ page: 1, size: 20, kind: 'resume' })
  expect(page.get('li').text()).toContain(row.description)
  expect(page.get('small').text()).toBe('共 1 条')
})

test('下一页出错后，重试仍然请求原页', async () => {
  const recent = vi
    .spyOn(activityApi, 'recent')
    .mockResolvedValueOnce({ ...first, total: 21 })
    .mockRejectedValueOnce(new Error('timeout'))
    .mockResolvedValueOnce({ ...first, total: 21, page: 2 })
  const { page } = await view()
  await page.get('[aria-label="活动下一页"]').trigger('click')
  await flushPromises()
  await page.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(recent).toHaveBeenLastCalledWith({ page: 2, size: 20 })
  expect(page.get('li').text()).toContain(row.title)
})

test('部分来源不可用、全失败和真正空集分别展示，支持重试', async () => {
  vi.spyOn(activityApi, 'recent')
    .mockResolvedValueOnce({ ...first, unavailable: ['邮件', '试卷'] })
    .mockResolvedValueOnce({ ...empty, unavailable: ['文档'] })
    .mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络未连接'))
    .mockResolvedValueOnce(empty)
  const { page } = await view()
  expect(page.get('[role=status]').text()).toContain('邮件、试卷')
  expect(page.get('li').text()).toContain(row.title)
  async function retry() {
    await page.get('p button').trigger('click')
    await flushPromises()
  }
  await retry()
  expect(page.get('[role=status]').text()).toContain('文档')
  expect(page.text()).not.toContain('暂无活动记录')
  await retry()
  expect(page.get('[role=alert]').text()).toContain('网络未连接')
  await retry()
  expect(page.text()).toContain('暂无活动记录')
  expect(page.get('small').text()).toBe('共 0 条')
})

test('不可信路径、附加参数及未知类型只展示文本，不导航', async () => {
  vi.spyOn(activityApi, 'recent').mockResolvedValueOnce({
    ...first,
    total: 4,
    items: [
      { ...row, route: '//example.org', description: '<script>demo</script>' },
      { ...row, id: '2', params: { ...row.params, redirect: '/login' } },
      { ...row, id: '3', params: { ...row.params, evaluation: 'x?next=/' } },
      { ...row, id: '4', kind: 'other', created_at: 'bad' },
    ],
  })
  const { page } = await view()
  expect(page.findAll('li')).toHaveLength(4)
  expect(page.find('a').exists()).toBe(false)
  expect(page.find('script').exists()).toBe(false)
  expect(page.text()).toContain('时间未知')
})

test.each<[string, string, Record<string, string>]>([
  ['conversation', '/knowledge/ask', { conversation_id: id }],
  ['conversation', '/agent', { conversation_id: id }],
  ['email', '/agent', { conversation_id: id }],
  ['plan', '/recruitment/interview-plans', { evaluation: id }],
  ['interview', '/recruitment/interviews', { id }],
  ['document', '/knowledge', { kb_id: id }],
  ['exam', '/exams/' + id + '/edit', {}],
  ['result', '/exams/results', { exam_id: id }],
  ['result', '/exams/results', { exam_id: job, result_id: id }],
])('%s 只允许约定路径 %s 与对应参数', (kind, route, params) => {
  const item = { kind, route, params, title: '测试记录' }
  expect(activityTarget(item)).toEqual({ path: route, query: params })
  expect(activityTarget({ ...item, route: route + '?extra=1' })).toBeUndefined()
})
