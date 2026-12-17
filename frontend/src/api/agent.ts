import { ApiError, json, pageQuery, post, request } from './index'
import type { KnowledgeConversation, KnowledgeMessage, KnowledgeSources, Page } from './types'
import { isAgentCard, readAgent } from '../utils/sse'

export interface AgentField {
  name: string
  label: string
  kind: 'text' | 'textarea' | 'number' | 'select' | 'multiselect' | 'file'
  options?: { value: string; label: string }[]
  required: boolean
  placeholder?: string
}

export interface AgentCard {
  type: string
  digest: string
  title: string
  description: string
  fields: AgentField[]
  values: Record<string, unknown>
  missing_fields: string[]
}

export interface AgentArtifact {
  kind:
    | 'jd'
    | 'scoring_criteria'
    | 'resume_evaluation'
    | 'interview_plan'
    | 'exam'
    | 'deleted'
    | 'email_submission'
  id: string
  title: string
  stats?: Record<string, unknown>
}

export type AgentConversation = Omit<KnowledgeConversation, 'source'> & { source: 'workbench' }
export type AgentMessage = Omit<KnowledgeMessage, 'context'> & {
  context: Omit<KnowledgeMessage['context'], 'knowledge_base_id'> & { artifacts?: AgentArtifact[] }
}

export interface AgentEvents {
  onText(text: string): void
  onProgress(node: string, step: string, status: 'running' | 'done'): void
  onArtifact(artifact: AgentArtifact): void
  onInterrupt(card: AgentCard): void
  onSources(data: KnowledgeSources): void
}

export interface AgentFinal {
  response: string
  message_id: string | null
  artifacts: AgentArtifact[]
  requires_confirmation: boolean
  saved: boolean
  abandoned?: boolean
}

const conversation = (id: string) => '/conversations/' + encodeURIComponent(id)
const confirmation = (id: string) => conversation(id) + '/pending-confirmation'

async function stream(
  path: string,
  id: string,
  init: RequestInit,
  events: AgentEvents,
  signal: AbortSignal,
): Promise<AgentFinal> {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'text/event-stream')
  const response = await request(path, { ...init, headers, signal })
  return readAgent(response.body, events, id)
}

export const agentApi = {
  list: (page: number, size: number) =>
    json<Page<AgentConversation>>('/conversations?' + pageQuery({ source: 'workbench', page, size })),
  create: (title: string, key: string) =>
    json<AgentConversation>('/conversations', post({ source: 'workbench', title }, key)),
  messages: (id: string, page: number, size: number) =>
    json<Page<AgentMessage>>(conversation(id) + '/messages?' + pageQuery({ page, size })),
  async pending(id: string): Promise<AgentCard | null> {
    const data = await json<{ thread_id?: string; card: AgentCard | null }>(confirmation(id))
    if (data?.card === null && (data.thread_id === undefined || data.thread_id === id)) return null
    if (data?.thread_id !== id || !isAgentCard(data.card)) {
      throw new ApiError('INVALID_RESPONSE', '确认卡加载失败，请刷新后重试')
    }
    return data.card
  },
  async patch(id: string, digest: string, values: Record<string, unknown>) {
    await request(confirmation(id), { ...post({ digest, values }), method: 'PATCH', keepalive: true })
  },
  chat: (id: string, message: string, events: AgentEvents, signal: AbortSignal) =>
    stream('/agent/chat', id, post({ conversation_id: id, message }), events, signal),
  async sendEmail(id: string, value: Record<string, unknown>, events: AgentEvents, signal: AbortSignal) {
    const { digest, recipient_email, subject, body } = value
    const init = post({ thread_id: id, digest, recipient_email, subject, body })
    const headers = new Headers(init.headers)
    headers.set('Accept', 'text/event-stream')
    // 发送只由本次点击授权，登录刷新和重定向都不得重放邮件。
    const response = await request(
      '/agent/send-email',
      { ...init, headers, signal, redirect: 'error' },
      false,
    )
    const result = await readAgent(response.body, events, id)
    if (
      !result.requires_confirmation &&
      (!result.saved || result.artifacts.length !== 1 || result.artifacts[0].kind !== 'email_submission')
    ) {
      throw new ApiError('MAIL_SUBMISSION_UNKNOWN', '未收到有效的邮件提交记录，请先核对发送状态。')
    }
    return result
  },
  resume(
    id: string,
    value: Record<string, unknown>,
    file: File | undefined,
    events: AgentEvents,
    signal: AbortSignal,
  ) {
    if (!file) return stream('/agent/resume', id, post({ thread_id: id, value }), events, signal)
    // 仅明确提交时传输原件。浏览器自行生成 multipart 边界。
    const body = new FormData()
    body.set('thread_id', id)
    body.set('value', JSON.stringify(value))
    body.set('file', file)
    return stream('/agent/resume', id, { method: 'POST', body }, events, signal)
  },
}
