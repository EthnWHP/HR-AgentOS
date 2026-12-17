import { ref } from 'vue'
import { json, pageQuery, type Page } from './index'

// 同页写入只发出刷新信号，数量仍由服务端按登录身份重新统计。
export const notificationRevision = ref(0)

interface Destination {
  kind: string
  title: string
  route: string
  params: Record<string, string>
}

export interface Activity extends Destination {
  id: string
  description: string
  created_at: string
}

export interface ActivityPage extends Page<Activity> {
  unavailable: string[]
}

export interface Notifications {
  items: (Destination & { count: number })[]
  total: number
  unavailable: string[]
}

export const activityApi = {
  recent: (query: { page: number; size: number; kind?: string }) =>
    json<ActivityPage>('/stats/recent-activities?' + pageQuery(query)),
  notifications: () => json<Notifications>('/stats/notifications'),
}

const uuid = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}'
const id = new RegExp('^' + uuid + '$', 'i')
const job = new RegExp('^/recruitment/jd/' + uuid + '$', 'i')
const exam = new RegExp('^/exams/' + uuid + '/edit$', 'i')

// 只允许当前事件对应的站内页面和参数。未知事件仍可阅读，禁用跳转。
export function activityTarget({ kind, route, params }: Destination) {
  if (!params || typeof route !== 'string') return
  const target = { path: route, query: params }
  const keys = Object.keys(params)
  function link(path: string | RegExp, ...ids: string[]) {
    if (typeof path === 'string' ? route !== path : !path.test(route)) return
    if (
      keys.length === ids.length &&
      ids.every((key) => typeof params[key] === 'string' && id.test(params[key]))
    )
      return target
  }
  switch (kind) {
    case 'jd':
      return link(job)
    case 'resume':
      return link('/recruitment/resumes', 'job', 'evaluation')
    case 'conversation':
      return link('/knowledge/ask', 'conversation_id') ?? link('/agent', 'conversation_id')
    case 'email':
      return link('/agent', 'conversation_id')
    case 'plan':
      return link('/recruitment/interview-plans', 'evaluation')
    case 'interview':
    case 'review_interview':
    case 'analyze_interview':
      return link('/recruitment/interviews', 'id')
    case 'document':
    case 'failed_document':
      return link('/knowledge', 'kb_id')
    case 'exam':
      return link(exam)
    case 'result':
      return link('/exams/results', 'exam_id', 'result_id') ?? link('/exams/results', 'exam_id')
    case 'pending_resume':
      if (route === '/recruitment/resumes' && keys.length === 1 && params.status === 'pending')
        return target
      break
    case 'failed_mailbox':
    case 'pending_attachment':
    case 'failed_attachment':
      return link('/mailboxes', 'config_id')
  }
}
