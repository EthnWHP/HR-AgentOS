import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App.vue'
import { api, ApiError } from '../src/api'
import { router } from '../src/router'
import { useSession } from '../src/stores/session'

// 保留真实 Pinia、路由守卫和登录表单，只替换 HTTP 调用和跳转后的业务页。
vi.mock('../src/views/Dashboard.vue', () => ({ default: { template: '<h1>运营概览</h1>' } }))
vi.mock('../src/views/NotificationBell.vue', () => ({ default: { template: '<button>待办</button>' } }))
vi.mock('../src/views/JobList.vue', () => ({ default: { template: '<h1>岗位列表</h1>' } }))
vi.mock('../src/views/KnowledgeBase.vue', () => ({ default: { template: '<h1>文档与知识库</h1>' } }))
vi.mock('../src/views/Mailboxes.vue', () => ({ default: { template: '<h1>招聘邮箱</h1>' } }))
vi.mock('../src/views/KnowledgeAssistant.vue', () => ({ default: { template: '<h1>制度问答</h1>' } }))
vi.mock('../src/api', async (original) => ({
  ApiError: (await original<typeof import('../src/api')>()).ApiError,
  api: {
    register: vi.fn(),
    login: vi.fn(),
    refresh: vi.fn(),
    me: vi.fn(),
    mode: vi.fn(),
    logout: vi.fn(),
  },
}))

const calls = vi.mocked(api)
const user = { id: 'test-id', username: 'demo', roles: ['user'] }
enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  calls.refresh.mockRejectedValue(new ApiError('REFRESH_INVALID', '刷新凭据无效'))
  calls.me.mockResolvedValue(user)
  calls.mode.mockResolvedValue('demo')
})
afterEach(() => vi.restoreAllMocks())

async function visit(path = '/recruitment') {
  const pinia = createPinia()
  setActivePinia(pinia)
  await router.push(path)
  const page = mount(App, { global: { plugins: [pinia, router] } })
  await flushPromises()
  async function submit() {
    await page.get('#username').setValue(' demo ')
    await page.get('#password').setValue('test-only')
    await page.get('form').trigger('submit')
    await flushPromises()
  }
  return { page, submit, session: useSession(pinia) }
}

describe('账号与招聘工作台', () => {
  it('未登录进入登录页，注册成功后自动登录，只提交一次', async () => {
    const { page, submit, session } = await visit()
    expect(router.currentRoute.value.path).toBe('/login')
    expect(page.find('[role="alert"]').exists()).toBe(false)
    await page.get('#password').setValue('old-value')
    await page.get('button[type="button"]').trigger('click')
    expect(page.get<HTMLInputElement>('#password').element.value).toBe('')
    await page.get('#email').setValue(' demo@example.com ')
    let finish!: () => void
    calls.register.mockReturnValueOnce(
      new Promise<void>((done) => {
        finish = done
      }),
    )
    await submit()
    expect(page.get<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)
    await page.get('form').trigger('submit')
    expect(calls.register).toHaveBeenCalledOnce()
    expect(calls.register).toHaveBeenCalledWith('demo', 'demo@example.com', 'test-only')
    expect(calls.login).not.toHaveBeenCalled()
    finish()
    await flushPromises()
    expect(calls.login).toHaveBeenCalledWith('demo', 'test-only')
    expect(session.username).toBe('demo')
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/dashboard'))
    expect(page.text()).toContain('运营概览')
    expect(page.text()).toContain('离线模板')
    await router.push('/recruitment')
    expect(page.text()).toContain('岗位列表')
  })

  it.each([
    ['AUTH_INVALID_CREDENTIALS', '用户名或密码错误'],
    ['ACCOUNT_DISABLED', '账号已停用'],
  ])('登录失败 %s 时保持未登录并展示具体原因', async (code, message) => {
    calls.login.mockRejectedValueOnce(new ApiError(code, message))
    const { page, submit, session } = await visit()
    await submit()
    expect(page.get('[role="alert"]').text()).toContain(message)
    expect(session.username).toBe('')
    expect(calls.me).not.toHaveBeenCalled()
  })

  it('注册格式错误允许改正，切换回登录清空错误', async () => {
    const { page, submit } = await visit()
    await page.get('button[type="button"]').trigger('click')
    calls.register.mockRejectedValueOnce(new ApiError('INVALID_INPUT', '参数校验失败'))
    await submit()
    expect(page.get('[role="alert"]').text()).toContain('请检查用户名、邮箱和密码格式')
    expect(calls.login).not.toHaveBeenCalled()
    await page.get('button[type="button"]').trigger('click')
    expect(page.find('[role="alert"]').exists()).toBe(false)
    expect(page.find('#email').exists()).toBe(false)
  })

  it('刷新恢复会话后跳过登录，取消退出不会注销，确认退出后不可再访问岗位页', async () => {
    calls.refresh.mockResolvedValueOnce(undefined)
    calls.mode.mockResolvedValueOnce('live')
    const { page, session } = await visit('/login')
    expect(router.currentRoute.value.path).toBe('/dashboard')
    expect(page.text()).toContain('Dify 生成')
    vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    await page.get('#account').trigger('click')
    const logout = page.get('[aria-label="退出登录"]')
    await logout.trigger('click')
    expect(calls.logout).not.toHaveBeenCalled()
    await logout.trigger('click')
    await flushPromises()
    expect(calls.logout).toHaveBeenCalledOnce()
    expect(session.username).toBe('')
    await router.push('/recruitment')
    expect(router.currentRoute.value.path).toBe('/login')
    expect(calls.refresh).toHaveBeenCalledOnce()
  })

  it('从招聘页进入知识库后隐藏 Dify 标记，返回后重新展示', async () => {
    calls.refresh.mockResolvedValueOnce(undefined)
    calls.mode.mockResolvedValueOnce('live')
    const { page } = await visit()
    expect(page.text()).toContain('Dify 生成')
    await page.get('nav a[href="/knowledge"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/knowledge'))
    expect(page.get('h1').text()).toBe('文档与知识库')
    expect(page.text()).not.toContain('Dify')
    await page.get('nav a[href="/knowledge/ask"]').trigger('click')
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/knowledge/ask'))
    expect(page.get('h1').text()).toBe('制度问答')
    expect(page.text()).not.toContain('Dify')
    await router.push('/recruitment')
    expect(page.text()).toContain('Dify 生成')
  })

  it.each([
    { roles: ['user'] },
    { roles: ['admin'] },
    { roles: [] },
    { roles: ['admin', 'user'] },
    { roles: ['other'] },
  ])('历史标记 $roles 不影响邮箱直达和招聘、培训、知识助理入口', async ({ roles }) => {
    calls.refresh.mockResolvedValueOnce(undefined)
    calls.me.mockResolvedValueOnce({ ...user, roles })
    const { page } = await visit('/mailboxes')
    expect(router.currentRoute.value.path).toBe('/mailboxes')
    expect(page.get('h1').text()).toBe('招聘邮箱')
    expect(page.get('#crumb').text()).toContain('系统管理邮箱管理')
    expect(page.findAll('nav button').map((b) => b.attributes('aria-label'))).toEqual([
      '智能招聘',
      '智能培训',
      '知识助理',
      '系统管理',
    ])
    expect(page.findAll('nav a').map((a) => a.text())).toEqual([
      '工作台',
      'HR Agent',
      'JD 生成',
      '岗位管理',
      '简历筛选',
      '面试方案',
      '智能面试',
      '试卷生成',
      '考试管理',
      '成绩管理',
      '制度问答',
      '知识库管理',
      '邮箱管理',
    ])
    expect(page.get('nav .selected').text()).toBe('邮箱管理')
    expect(page.text()).not.toMatch(/管理员|普通用户/)
    await router.push('/recruitment')
    expect(page.get('h1').text()).toBe('岗位列表')
    expect(calls.mode).toHaveBeenCalledOnce()
    expect(calls.logout).not.toHaveBeenCalled()
  })

  it('旧 admin 登录也进入工作台，侧栏可折叠并定位分组，当前问答链接保留会话', async () => {
    calls.me.mockResolvedValueOnce({ ...user, roles: ['admin'] })
    const { page, submit } = await visit()
    await submit()
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/dashboard'))
    expect(page.get('#crumb b').text()).toBe('运营概览')
    const group = page.get('nav button[aria-label="知识助理"]')
    await group.trigger('click')
    expect(group.attributes('aria-expanded')).toBe('false')
    await page.get('#toggleSide').trigger('click')
    expect(page.get('#sidebar').classes()).toContain('collapsed')
    await group.trigger('click')
    expect(group.attributes('aria-expanded')).toBe('true')
    expect(page.get('#sidebar').classes()).not.toContain('collapsed')
    await group.trigger('click')
    await router.push('/knowledge/ask?conversation=test')
    expect(group.attributes('aria-expanded')).toBe('true')
    expect(page.get('nav .selected').attributes('href')).toBe('/knowledge/ask?conversation=test')
    await page.get('#account').trigger('click')
    await page.get('#account').trigger('keydown', { key: 'Escape' })
    expect(page.get('#account').attributes('aria-expanded')).toBe('false')
  })

  it('恢复失败可重新登录，登出超时清除本地身份并告知服务端结果未确认', async () => {
    calls.refresh.mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络连接失败'))
    const { page, submit, session } = await visit()
    expect(page.get('[role="alert"]').text()).toContain('网络连接失败')
    await submit()
    expect(session.username).toBe('demo')
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    calls.logout.mockRejectedValueOnce(new Error('网络连接失败'))
    await page.get('#account').trigger('click')
    await page.get('[aria-label="退出登录"]').trigger('click')
    await flushPromises()
    expect(session.username).toBe('')
    expect(page.get('[role="alert"]').text()).toContain('服务端登出未确认')
  })
})
