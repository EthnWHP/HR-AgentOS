import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { openIntent, type IntentResult } from '../src/utils/intent'

const kb = 'c3170831-f05b-4f9e-91bc-2ad339c311ce'
const scope = 'select[aria-label="检索范围"]'
const base = { id: kb, name: '员工手册', is_searchable: true, is_owner: false, document_count: 1 }

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.unstubAllGlobals()
})

async function open(result: IntentResult) {
  // 仅允许页面初始化时读取知识库目录和历史会话，捕获任何意外的解析、生成或发送。
  const requests: string[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const path = url.split('?')[0]
    requests.push(`${init.method ?? 'GET'} ${path}`)
    const items = path === '/api/v1/knowledge-bases' ? [base] : []
    return Response.json({ items, total: items.length, size: 100, page: 1, chat_model: 'demo' })
  })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/dashboard',
        alias: ['/recruitment', '/exams', '/knowledge'],
        component: { template: '<div />' },
      },
      {
        path: '/recruitment/jd/:id?',
        alias: '/recruitment/new',
        component: () => import('../src/views/JobEditor.vue'),
      },
      { path: '/exams/new', component: () => import('../src/views/ExamEditor.vue') },
      { path: '/knowledge/ask', component: () => import('../src/views/KnowledgeAssistant.vue') },
      { path: '/agent', component: () => import('../src/views/AgentWorkspace.vue') },
    ],
  })
  await router.push('/dashboard')
  const page = mount(RouterView, { global: { plugins: [router] } })
  expect(await openIntent(router, result)).toBe(true)
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe(result.route)
  function checkReadOnly() {
    for (const request of requests)
      expect(['GET /api/v1/knowledge-bases', 'GET /api/v1/conversations']).toContain(request)
  }
  return { page, router, checkReadOnly }
}

test.each<[string, string, string, string, string?]>([
  ['jd', '/recruitment/new', '岗位需求', '上海招聘数据分析师，要求 SQL & Python。'],
  ['exam_generate', '/exams/new', '出题需求', '生成培训考试\n单选 5 题，共 100 分'],
  ['email_notification', '/agent', '输入消息', '请给 candidate@example.com 起草面试邀请'],
  ['agent', '/agent', '输入消息', '帮我整理本周的招聘任务'],
  ['kb_qa', '/knowledge/ask', '提问内容', '《员工手册》规定的年假有几天？', kb],
  ['kb_qa', '/knowledge/ask', '提问内容', '试用期如何转正？'],
])(
  '%s 在懒加载后仅预填一次，可修改且不会自动提交（%s · %s · %s）',
  async (intent, route, label, q, id) => {
    const params: IntentResult['params'] = id ? { q, kb_id: id } : { q }
    const { page, router, checkReadOnly } = await open({ intent, route, params, method: 'rule' })
    const field = () => page.get<HTMLTextAreaElement>(`textarea[aria-label="${label}"]`)
    expect(field().element.value).toBe(q)
    expect(field().element.matches(':disabled')).toBe(false)
    if (intent === 'kb_qa') expect(page.get<HTMLSelectElement>(scope).element.value).toBe(id ?? '')
    await field().setValue('修改后的需求')
    expect(field().element.value).toBe('修改后的需求')
    await router.push('/dashboard')
    await router.push(route)
    await flushPromises()
    expect(field().element.value).toBe('')
    if (intent === 'kb_qa') expect(page.get<HTMLSelectElement>(scope).element.value).toBe('')
    checkReadOnly()
  },
)

test('预选知识库不可用时保留问题并阻止直接发送，用户可手动切换范围', async () => {
  const q = '出差费用如何报销？'
  const { page, checkReadOnly } = await open({
    intent: 'kb_qa',
    route: '/knowledge/ask',
    params: { q, kb_id: '26b4e72e-5afa-4de8-a49d-b3ab9017e9dc' },
    method: 'model',
  })
  expect(page.get('[role="alert"]').text()).toContain('该知识库不可用')
  expect(page.get('textarea').element.value).toBe(q)
  expect(page.get<HTMLButtonElement>('form button').element.disabled).toBe(true)
  await page.get(scope).setValue(kb)
  expect(page.get('textarea').element.value).toBe(q)
  expect(page.get<HTMLButtonElement>('form button').element.disabled).toBe(false)
  checkReadOnly()
})

test('制度问答预填后新建会话，问题和预选库标识都不进入地址栏', async () => {
  const route = '/knowledge/ask'
  const { page, router, checkReadOnly } = await open({
    intent: 'kb_qa',
    route,
    params: { q: '问'.repeat(1999) + '📝', kb_id: kb.toUpperCase() },
    method: 'rule',
  })
  expect(page.get<HTMLSelectElement>(scope).element.value).toBe(kb)
  expect(page.get('.actions').text()).toContain('2000 / 2000')
  await page.get('header.top button').trigger('click')
  await flushPromises()
  expect(page.get('textarea').element.value).toBe('')
  expect(router.currentRoute.value.fullPath).toBe(route)
  checkReadOnly()
})

test('原有岗位链接仍可单独预填，不重放工作台原文或自动提交', async () => {
  const route = '/recruitment/new'
  const { page, router, checkReadOnly } = await open({
    intent: 'jd',
    route,
    params: { q: '生成产品经理 JD' },
    method: 'model',
  })
  await router.push('/dashboard')
  await router.push({ path: route, query: { q: '外部链接中的岗位需求' } })
  await flushPromises()
  expect(page.get<HTMLTextAreaElement>('#requirement').element.value).toBe('外部链接中的岗位需求')
  checkReadOnly()
})
