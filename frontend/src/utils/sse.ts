import { ApiError, type KnowledgeAnswer, type KnowledgeSources, type Stats } from '../api/types'
import type { AgentArtifact, AgentCard, AgentEvents, AgentFinal } from '../api/agent'

function interrupted() {
  return new ApiError('STREAM_INTERRUPTED', '连接中断，未收到完整正文，请重新生成')
}

export async function readGeneration(
  body: ReadableStream<Uint8Array> | null,
  onText: (delta: string) => void,
): Promise<{ response: string; stats: Stats }> {
  const { response, stats } = await readStream(body, onText)
  return { response, stats }
}

export async function readKnowledge(
  body: ReadableStream<Uint8Array> | null,
  onSources: (data: KnowledgeSources) => void,
  onText: (delta: string) => void,
  conversationId: string,
): Promise<KnowledgeAnswer> {
  const { response, saved, message_id } = await readStream(body, onText, { onSources, conversationId })
  return { response, saved, message_id }
}

export async function readAgent(
  body: ReadableStream<Uint8Array> | null,
  events: AgentEvents,
  conversationId: string,
): Promise<AgentFinal> {
  const { agentFinal } = await readStream(body, events.onText, {
    conversationId,
    onSources: events.onSources,
    agent: events,
  })
  if (!agentFinal) throw interrupted()
  return agentFinal
}

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

// SSE 中断和刷新恢复使用同一份校验，缺少摘要时不能提交。
export function isAgentCard(card: unknown): card is AgentCard {
  return (
    record(card) &&
    typeof card.digest === 'string' &&
    !!card.digest &&
    typeof card.type === 'string' &&
    typeof card.title === 'string' &&
    typeof card.description === 'string' &&
    record(card.values) &&
    Array.isArray(card.missing_fields) &&
    card.missing_fields.every((name) => typeof name === 'string') &&
    Array.isArray(card.fields) &&
    card.fields.every(
      (f) =>
        f &&
        typeof f.name === 'string' &&
        typeof f.label === 'string' &&
        ['text', 'textarea', 'number', 'select', 'multiselect', 'file'].includes(f.kind) &&
        typeof f.required === 'boolean' &&
        (f.options === undefined ||
          (Array.isArray(f.options) &&
            f.options.every(
              (o: unknown) => record(o) && typeof o.value === 'string' && typeof o.label === 'string',
            ))),
    )
  )
}

function isArtifact(value: unknown): value is AgentArtifact {
  return (
    record(value) &&
    typeof value.kind === 'string' &&
    [
      'jd',
      'scoring_criteria',
      'resume_evaluation',
      'interview_plan',
      'exam',
      'deleted',
      'email_submission',
    ].includes(value.kind) &&
    typeof value.id === 'string' &&
    !!value.id &&
    typeof value.title === 'string' &&
    (value.stats === undefined || record(value.stats)) &&
    (value.kind !== 'email_submission' || value.stats?.status === 'submitted')
  )
}

function parseSources(data: KnowledgeSources): KnowledgeSources {
  const { sources, count, used_kb, rerank_enabled, rerank_status, rerank_model } = data
  if (
    !Array.isArray(sources) ||
    count !== sources.length ||
    used_kb !== Boolean(count) ||
    typeof rerank_enabled !== 'boolean' ||
    (rerank_model != null && typeof rerank_model !== 'string') ||
    sources.some(
      (row) =>
        !row ||
        typeof row.file_name !== 'string' ||
        typeof row.document_id !== 'string' ||
        !Number.isInteger(row.chunk_index) ||
        row.chunk_index < 0 ||
        !Number.isFinite(row.score) ||
        (row.text !== undefined && typeof row.text !== 'string'),
    )
  )
    throw interrupted()
  return { sources, count, used_kb, rerank_enabled, rerank_status, rerank_model }
}

// 请求分片既不是事件边界，也不一定是 UTF-8 字符边界。只消费完整的 SSE 帧。
async function readStream(
  body: ReadableStream<Uint8Array> | null,
  onText: (delta: string) => void,
  chat?: { onSources: (data: KnowledgeSources) => void; conversationId: string; agent?: AgentEvents },
) {
  if (!body) throw interrupted()
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let pending = ''
  let text = ''
  let stats: Stats = {}
  let final: string | undefined
  let receivedSources = false
  let saved = false
  let message_id: string | null = null
  const agent = chat?.agent
  let agentFinal: AgentFinal | undefined
  let interruptedByCard = false
  let seq = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) throw interrupted()
      pending += decoder.decode(value, { stream: true })
      const frames = pending.split(/\r?\n\r?\n/)
      pending = frames.pop()!
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/)
        const event = lines
          .find((line) => line.startsWith('event:'))
          ?.slice(6)
          .trim()
        const raw = lines.find((line) => line.startsWith('data:'))?.slice(5)
        if (!event && !raw) continue // : ping
        if (!event || !raw) throw interrupted()
        const data = JSON.parse(raw)
        if (!data || typeof data !== 'object' || Array.isArray(data)) throw interrupted()
        if (
          chat &&
          ((data.thread_id && data.thread_id !== chat.conversationId) ||
            (event === 'meta' && data.conversation_id !== chat.conversationId))
        )
          throw interrupted()
        // Agent 先绑定请求的会话，逐帧核对序号，避免混入旧线程的卡片或重复增量。
        if (agent) {
          seq++
          if (data.thread_id !== chat.conversationId || data.seq !== seq) throw interrupted()
          if (seq === 1 ? event !== 'meta' || data.stream !== 'agent' : event === 'meta')
            throw interrupted()
        }
        if (event === 'error') {
          throw new ApiError(
            data.code || 'STREAM_ERROR',
            data.message || '生成失败',
            chat && data.stage
              ? {
                  ...data.details,
                  stage: data.stage,
                  ...(data.status ? { status: data.status } : {}),
                  ...(agent && data.abandoned === true ? { abandoned: true } : {}),
                }
              : (data.details ?? stats),
          )
        }
        if (event === 'done') {
          if (final === undefined) throw interrupted()
          if (!final.trim()) throw new ApiError('EMPTY_CONTENT', '未收到正文，请重新生成')
          return { response: final, stats, saved, message_id, agentFinal }
        }
        if (final !== undefined) throw interrupted()
        if (chat && !agent && (event === 'delta' || event === 'final') && !receivedSources)
          throw interrupted()
        if (event === 'sources' && chat) {
          if (receivedSources) throw interrupted()
          chat.onSources(parseSources(data))
          receivedSources = true
        } else if (agent && event === 'interrupt') {
          const card = data.payload?.card
          if (interruptedByCard || !isAgentCard(card)) throw interrupted()
          interruptedByCard = true
          agent.onInterrupt(card)
        } else if (agent && event === 'progress') {
          if (
            typeof data.node !== 'string' ||
            typeof data.step !== 'string' ||
            !['running', 'done'].includes(data.status)
          )
            throw interrupted()
          agent.onProgress(data.node, data.step, data.status)
        } else if (agent && event === 'artifact') {
          if (!isArtifact(data)) throw interrupted()
          const { kind, id, title, stats } = data
          agent.onArtifact({ kind, id, title, stats })
        } else if (event === 'final') {
          if (agent) {
            // 补充说明可保留先前的确认卡，服务端不重复发送 interrupt。
            if (
              typeof data.response !== 'string' ||
              typeof data.saved !== 'boolean' ||
              typeof data.requires_confirmation !== 'boolean' ||
              (data.abandoned !== undefined && typeof data.abandoned !== 'boolean') ||
              (interruptedByCard && !data.requires_confirmation) ||
              (data.requires_confirmation && data.saved) ||
              !Array.isArray(data.artifacts) ||
              !data.artifacts.every(isArtifact) ||
              (data.message_id !== null && typeof data.message_id !== 'string')
            )
              throw interrupted()
            const { response, message_id, artifacts, saved, requires_confirmation, abandoned } = data
            agentFinal = { response, message_id, artifacts, saved, requires_confirmation, abandoned }
          } else if (chat) {
            // 只有 final 的 saved 标记确认写库，不能从 done 或非空正文推断。
            if (typeof data.response !== 'string') throw interrupted()
            saved = data.saved === true
            message_id = typeof data.message_id === 'string' ? data.message_id : null
            if (saved && !message_id) throw interrupted()
          }
          final = data.response ?? text
          stats = data.stats ?? stats
        } else if (event === 'delta') {
          if (typeof data.text !== 'string') throw interrupted()
          text += data.text
          onText(data.text)
        } else if (event === 'artifact' && data.kind === 'content_check') {
          stats = data.stats ?? {}
        }
      }
    }
  } catch (error) {
    // 仅异常时取消。收到 done 后让 HTTP 自然结束，避免浏览器标记为请求中断。
    void reader.cancel().catch(() => {})
    if (error instanceof ApiError || (error instanceof Error && error.name === 'AbortError')) throw error
    throw interrupted()
  } finally {
    reader.releaseLock()
  }
}
