import { nextTick, onScopeDispose } from 'vue'
import type { Router } from 'vue-router'

export interface IntentResult {
  intent: string
  route: string
  params: Record<string, string>
  method: 'rule' | 'model' | 'fallback'
}

const destinations = new Map<string, { path: string; prefill?: boolean }>([
  ['jd', { path: '/recruitment/new', prefill: true }],
  ['exam_generate', { path: '/exams/new', prefill: true }],
  ['kb_qa', { path: '/knowledge/ask', prefill: true }],
  ['email_notification', { path: '/agent', prefill: true }],
  ['agent', { path: '/agent', prefill: true }],
  ['resume_screening', { path: '/recruitment/resumes' }],
  ['interview_plan', { path: '/recruitment/interview-plans' }],
  ['interview', { path: '/recruitment/interviews' }],
  ['jobs', { path: '/recruitment' }],
  ['exams', { path: '/exams' }],
  ['results', { path: '/exams/results' }],
  ['knowledge', { path: '/knowledge' }],
  ['mailbox', { path: '/mailboxes' }],
])
const uuid = /^[a-f\d]{8}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{12}$/i

type Prefill = (params: { q: string; kb_id?: string }) => void
// 只登记当前页面的接收函数。原文始终留在发起导航的调用内，失败后不会流入下一次访问。
const receivers = new WeakMap<Router, Prefill>()

export function onIntentPrefill(router: Router, fill: Prefill) {
  receivers.set(router, fill)
  onScopeDispose(() => {
    if (receivers.get(router) === fill) receivers.delete(router)
  })
}

export async function openIntent(router: Router, result: IntentResult): Promise<boolean> {
  const target = destinations.get(result?.intent)
  if (!target || result.route !== target.path || !['rule', 'model'].includes(result.method)) return false
  const params = result.params
  if (!params || typeof params !== 'object' || Object.getPrototypeOf(params) !== Object.prototype)
    return false
  const keys = Object.keys(params)
  const { q, kb_id } = params
  if (target.prefill) {
    if (
      !keys.includes('q') ||
      typeof q !== 'string' ||
      !q.trim() ||
      q.includes('\0') ||
      [...q].length > 2000
    )
      return false
    if (keys.some((key) => key !== 'q' && key !== 'kb_id')) return false
    if (
      keys.includes('kb_id') &&
      (result.intent !== 'kb_qa' || typeof kb_id !== 'string' || !uuid.test(kb_id))
    )
      return false
  } else if (keys.length) return false

  try {
    if (await router.push(target.path)) return false
    // 先等懒加载路由完成挂载，再交给表单。登录或权限守卫的重定向不得收到参数。
    await nextTick()
    const route = router.currentRoute.value
    if (route.fullPath !== target.path || route.redirectedFrom || !route.matched.length) return false
    if (target.prefill) {
      const fill = receivers.get(router)
      if (!fill) return false
      receivers.delete(router)
      fill(kb_id ? { q, kb_id: kb_id.toLowerCase() } : { q })
    }
    return true
  } catch {
    return false
  }
}
