import { enableAutoUnmount, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView, useRouter } from 'vue-router'
import { onIntentPrefill, openIntent, type IntentResult } from '../src/utils/intent'

const pages = [
  ['resume_screening', '/recruitment/resumes'],
  ['interview_plan', '/recruitment/interview-plans'],
  ['interview', '/recruitment/interviews'],
  ['jobs', '/recruitment'],
  ['exams', '/exams'],
  ['results', '/exams/results'],
  ['knowledge', '/knowledge'],
  ['mailbox', '/mailboxes'],
]
const jd: IntentResult = {
  intent: 'jd',
  route: '/recruitment/new',
  params: { q: '岗位要求' },
  method: 'rule',
}
const kb = { intent: 'kb_qa', route: '/knowledge/ask' }
const id = '769fed11-1b63-4d9c-b369-1de1330b01f1'
const empty = { template: '<div />' }

enableAutoUnmount(afterEach)
afterEach(() => vi.restoreAllMocks())

async function workbench() {
  const fill = vi.fn()
  const target = defineComponent({
    setup() {
      onIntentPrefill(useRouter(), fill)
      return () => null
    },
  })
  const history = createMemoryHistory()
  const router = createRouter({
    history,
    routes: [
      { path: '/dashboard', component: empty },
      ...pages.map(([, path]) => ({ path, component: empty })),
      { path: jd.route, component: target },
      { path: kb.route, component: target },
      { path: '/agent', component: empty },
    ],
  })
  await router.push('/dashboard')
  mount(RouterView, { global: { plugins: [router] } })
  return { router, history, fill }
}

test.each(pages)('%s 仅允许无参数跳转至 %s', async (intent, route) => {
  const { router } = await workbench()
  expect(await openIntent(router, { ...jd, intent, route })).toBe(false)
  expect(router.currentRoute.value.fullPath).toBe('/dashboard')
  expect(await openIntent(router, { intent, route, params: {}, method: 'rule' })).toBe(true)
  expect(router.currentRoute.value.fullPath).toBe(route)
})

test('意图、路径、分类方式和参数逐一校验，异常时不发起导航', async () => {
  const { router, fill } = await workbench()
  const push = vi.spyOn(router, 'push')
  const invalid = [
    null,
    { ...jd, intent: 'unknown', route: '', method: 'fallback' },
    { ...jd, intent: 'unknown' },
    { ...jd, intent: 'constructor' },
    { ...jd, method: 'other' },
    { ...jd, method: 'fallback' },
    { ...jd, route: kb.route },
    { ...jd, route: '//outside.example' },
    { ...jd, route: jd.route + '?q=extra' },
    ...[
      null,
      'text',
      [],
      {},
      { q: 42 },
      { q: '  ' },
      { q: '字\0' },
      { q: '字'.repeat(2001) },
      { q: '岗位', kb_id: id },
      { q: '岗位', to: '/login' },
    ].map((params) => ({ ...jd, params })),
    ...[null, undefined, [], '', id + '/more'].map((kb_id) => ({
      ...jd,
      ...kb,
      params: { q: '提问', kb_id },
    })),
  ]
  for (const result of invalid) expect(await openIntent(router, result as IntentResult)).toBe(false)
  expect(push).not.toHaveBeenCalled()
  expect(fill).not.toHaveBeenCalled()
})

test('2000 字原文与知识库只传给表单，不写入历史或本地存储', async () => {
  const { router, fill, history } = await workbench()
  const write = vi.spyOn(Storage.prototype, 'setItem')
  const push = vi.spyOn(history, 'push')
  const q = '📝'.repeat(2000)
  const request = { ...kb, params: { q, kb_id: id }, method: 'model' } as const
  expect(await openIntent(router, await Response.json(request).json())).toBe(true)
  expect(fill).toHaveBeenCalledWith(request.params)
  expect(await openIntent(router, request)).toBe(false)
  expect(fill).toHaveBeenCalledTimes(1)
  expect(push).toHaveBeenCalledWith(kb.route, undefined)
  expect(write).not.toHaveBeenCalled()
})

test('取消、重定向、加载失败或页面未接入时返回失败，普通导航不继承旧原文', async () => {
  const { router, fill } = await workbench()
  const cancel = router.beforeEach(() => false)
  expect(await openIntent(router, jd)).toBe(false)
  cancel()
  const redirect = router.beforeEach((to) => (to.path === jd.route ? kb.route : true))
  expect(await openIntent(router, jd)).toBe(false)
  redirect()
  vi.spyOn(router, 'push').mockRejectedValueOnce(new Error('加载失败'))
  expect(await openIntent(router, jd)).toBe(false)
  expect(await openIntent(router, { ...jd, intent: 'agent', route: '/agent' })).toBe(false)
  await router.push(jd.route)
  expect(fill).not.toHaveBeenCalled()
})

test('较慢的跳转被新请求取代，原需求不串入同一目标', async () => {
  const { router, fill } = await workbench()
  let release!: () => void
  let enter!: () => void
  const entered = new Promise<void>((resolve) => {
    enter = resolve
  })
  const pending = new Promise<void>((resolve) => {
    release = resolve
  })
  const guard = router.beforeEach(() => {
    enter()
    return pending
  })
  const first = openIntent(router, jd)
  await entered
  guard()
  const second = openIntent(router, { ...jd, params: { q: '第二次请求' } })
  expect(await second).toBe(true)
  release()
  expect(await first).toBe(false)
  expect(fill).toHaveBeenCalledTimes(1)
  expect(fill).toHaveBeenCalledWith({ q: '第二次请求' })
})
