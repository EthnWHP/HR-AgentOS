import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '../src/api'
import { activityApi, notificationRevision, type Notifications } from '../src/api/activity'
import NotificationBell from '../src/views/NotificationBell.vue'

const empty: Notifications = { total: 0, items: [], unavailable: [] }
const pending: Notifications = {
  total: 3,
  items: [
    {
      kind: 'pending_resume',
      title: '简历待定',
      count: 3,
      route: '/recruitment/resumes',
      params: { status: 'pending' },
    },
  ],
  unavailable: [],
}

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

async function view(initial = empty) {
  const notifications = vi.spyOn(activityApi, 'notifications').mockResolvedValue(initial)
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:rest(.*)*', component: { template: '<main />' } }],
  })
  await router.push('/dashboard')
  const page = mount(NotificationBell, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  const bell = page.get('button[aria-label^="待办通知"]')
  async function toggle() {
    await bell.trigger('click')
    await flushPromises()
  }
  return { page, bell, router, notifications, toggle }
}

test('挂载读取总数，展开重新查询，点击待办带上筛选参数并随路由更新角标', async () => {
  const { page, bell, router, notifications, toggle } = await view()
  expect(notifications).toHaveBeenCalledOnce()
  expect(bell.text()).toBe('')
  notifications.mockResolvedValueOnce(pending)
  await toggle()
  expect(bell.text()).toBe('3')
  expect(page.get('a').text()).toContain('简历待定')
  await page.get('a').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/recruitment/resumes?status=pending')
  expect(notifications).toHaveBeenCalledTimes(3)
  expect(bell.attributes('aria-expanded')).toBe('false')
  expect(bell.text()).toBe('')
})

test('管理员邮箱待办跳转到对应邮箱配置', async () => {
  const configId = '1282cf84-2be2-4308-9be3-c079024ca012'
  const { page, toggle } = await view({
    total: 1,
    items: [
      {
        kind: 'failed_mailbox',
        title: '邮箱连接失败',
        count: 1,
        route: '/mailboxes',
        params: { config_id: configId },
      },
    ],
    unavailable: [],
  })
  await toggle()
  expect(page.get('a').attributes('href')).toBe('/mailboxes?config_id=' + configId)
})

test('同页写入主动重读角标，不在前端自行加减数量', async () => {
  const { bell, notifications } = await view()
  notifications.mockResolvedValueOnce(pending)
  notificationRevision.value++
  await flushPromises()
  expect(bell.text()).toBe('3')
  notificationRevision.value++
  await flushPromises()
  expect(bell.text()).toBe('')
  expect(notifications).toHaveBeenCalledTimes(3)
})

test('未知的待办参数只保留文本，不能转到其他状态', async () => {
  const { page, toggle } = await view({
    ...pending,
    items: [{ ...pending.items[0], params: { status: 'rejected' } }],
  })
  await toggle()
  expect(page.text()).toContain('简历待定')
  expect(page.find('a').exists()).toBe(false)
})

test('有来源不可用时不误报暂无待办，重试后可查看其余来源', async () => {
  const { page, bell, notifications, toggle } = await view({ ...empty, unavailable: ['面试'] })
  await toggle()
  expect(bell.text()).toBe('!')
  expect(page.text()).not.toContain('暂无待办')
  notifications.mockResolvedValueOnce({ ...pending, unavailable: ['面试'] })
  await page.get('[role=status] button').trigger('click')
  await flushPromises()
  expect(page.get('[role=status]').text()).toContain('面试')
  expect(page.get('a').text()).toContain('简历待定')
  expect(bell.text()).toBe('3')
})

test('区分空集和请求异常，重试恢复真实数量', async () => {
  const { page, bell, notifications, toggle } = await view()
  await toggle()
  expect(page.text()).toContain('暂无待办')
  await toggle()
  notifications.mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络连接失败'))
  await toggle()
  expect(page.get('[role=alert]').text()).toContain('网络连接失败')
  expect(page.text()).not.toContain('暂无待办')
  expect(bell.text()).toBe('!')
  notifications.mockResolvedValueOnce(pending)
  await page.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(page.find('[role=alert]').exists()).toBe(false)
  expect(bell.text()).toBe('3')
})

test('点击外部或按 Escape 关闭弹层', async () => {
  const { page, bell, toggle } = await view(pending)
  expect(bell.text()).toBe('3')
  await toggle()
  expect(page.find('a').exists()).toBe(true)
  document.body.click()
  await flushPromises()
  expect(page.find('a').exists()).toBe(false)
  await toggle()
  const link = page.get('a')
  link.element.focus()
  await link.trigger('keydown', { key: 'Escape' })
  expect(page.find('a').exists()).toBe(false)
  expect(document.activeElement).toBe(bell.element)
})

test('切换页面时关闭弹层，前一页迟到的查询不能覆盖新角标', async () => {
  const { page, bell, notifications, toggle, router } = await view()
  let finish!: (data: Notifications) => void
  notifications.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  await toggle()
  expect(page.text()).toContain('正在更新')
  notifications.mockResolvedValueOnce(pending)
  await router.push('/knowledge')
  await flushPromises()
  expect(bell.attributes('aria-expanded')).toBe('false')
  expect(bell.text()).toBe('3')
  finish(empty)
  await flushPromises()
  expect(bell.text()).toBe('3')
})
