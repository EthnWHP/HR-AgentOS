import { requestBackend } from '../platform'
import { readGeneration, readKnowledge } from '../utils/sse'
import {
  ApiError,
  type Criteria,
  type DeleteResult,
  type DocumentChunk,
  type Evaluation,
  type EvaluationQuery,
  type EvaluationSummary,
  type Interview,
  type InterviewCreate,
  type InterviewDeleteChoice,
  type InterviewEvaluation,
  type InterviewPlan,
  type InterviewQuery,
  type InterviewReview,
  type InterviewSummary,
  type InterviewUpdate,
  type Job,
  type JobInput,
  type KnowledgeBase,
  type KnowledgeConversation,
  type KnowledgeDocument,
  type KnowledgeInput,
  type KnowledgeMessage,
  type KnowledgePage,
  type KnowledgeSources,
  type Page,
  type Parsed,
  type SearchHit,
} from './types'

export * from './types'

// 访问凭据只放内存。HttpOnly 刷新 cookie 由浏览器通过同源请求携带。
let accessToken = ''
let refreshing: Promise<void> | undefined
let onExpired: (() => void) | undefined
let generation = 0
let session = 0

async function send(path: string, init: RequestInit, token = '') {
  const headers = new Headers(init.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  try {
    return await requestBackend(path, { ...init, credentials: 'same-origin', headers })
  } catch (error) {
    if (init.signal?.aborted) throw error
    throw new ApiError('NETWORK_ERROR', '网络连接失败，请检查网络后重试')
  }
}

async function checked(response: Response) {
  if (response.ok) return response
  const error = await response.json().catch(() => null)
  throw new ApiError(
    error?.code ?? 'HTTP_ERROR',
    error?.message ?? `请求失败（${response.status}），请稍后重试`,
    error?.details ?? {},
    response.status,
  )
}

async function decode<T>(response: Response): Promise<T> {
  try {
    return await response.json()
  } catch {
    throw new ApiError('INVALID_RESPONSE', '未收到有效响应，请重试')
  }
}

async function authenticate(path: string, body?: URLSearchParams) {
  const { access_token } = await decode<{ access_token: string }>(
    await checked(await send(path, { method: 'POST', body })),
  )
  if (!access_token) throw new ApiError('INVALID_RESPONSE', '登录响应无效')
  accessToken = access_token
  generation++
  if (body) session++
}

function clearSession(expired = false) {
  const wasLoggedIn = Boolean(accessToken)
  accessToken = ''
  session++
  if (wasLoggedIn && expired) onExpired?.()
}

// 多个并发 401 只轮换一次刷新凭据，旧请求迟到时直接用已刷新的访问凭据。
function refresh() {
  refreshing ??= authenticate('/auth/refresh')
    .catch((error) => {
      clearSession(true)
      throw error
    })
    .finally(() => {
      refreshing = undefined
    })
  return refreshing
}

async function request(path: string, init: RequestInit = {}, replayAfterRefresh = true) {
  const sentAt = generation
  const sentBy = session
  let response = await send(path, init, accessToken)
  // 登出或切换登录用户后，不得用新身份重放旧保存请求。
  if (response.status === 401 && sentBy === session) {
    if (sentAt === generation) await refresh()
    if (accessToken && sentBy === session) {
      if (!replayAfterRefresh)
        throw new ApiError('CONFIRM_AGAIN', '登录状态已刷新，请核对内容并重新确认。', {}, 401)
      response = await send(path, init, accessToken)
      if (response.status === 401 && sentBy === session) clearSession(true)
    }
  }
  return checked(response)
}

async function json<T>(path: string, init?: RequestInit) {
  return decode<T>(await request(path, init))
}

function post(data: object, key?: string): RequestInit {
  const headers = new Headers({ 'Content-Type': 'application/json' })
  if (key) headers.set('Idempotency-Key', key)
  return { method: 'POST', body: JSON.stringify(data), headers }
}

async function generate(
  path: string,
  data: object,
  onText: (delta: string) => void,
  signal: AbortSignal,
) {
  const response = await request('/recruitment/' + path, { ...post(data), signal })
  return readGeneration(response.body, onText)
}

const jobPath = (id: string) => '/job-descriptions/' + encodeURIComponent(id)
const evaluationPath = (id: string) => '/resume-evaluations/' + encodeURIComponent(id)
const interviewPath = (id: string) => '/interviews/' + encodeURIComponent(id)
const knowledgePath = (id: string) => '/knowledge-bases/' + encodeURIComponent(id)
const documentPath = (id: string) => '/documents/' + encodeURIComponent(id)
const conversationPath = (id: string) => '/conversations/' + encodeURIComponent(id)

export { request, json, post, pageQuery }

export async function publicJson<T>(path: string, init: RequestInit = {}) {
  return decode<T>(await checked(await send(path, init)))
}

function pageQuery<T extends { page: number; size: number }>(query: T) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value != null && String(value).trim()) params.set(key, String(value).trim())
  }
  return params
}

export const api = {
  onExpired(callback: () => void) {
    onExpired = callback
  },
  async register(username: string, email: string, password: string) {
    await checked(await send('/auth/register', post({ username, email, password })))
  },
  login(username: string, password: string) {
    return authenticate('/auth/login', new URLSearchParams({ username, password }))
  },
  refresh,
  async logout() {
    try {
      if (refreshing) await refreshing
      await request('/auth/logout', { method: 'POST' })
    } finally {
      clearSession()
    }
  },
  me: () => json<{ id: string; username: string; roles: string[] }>('/auth/me'),
  async mode() {
    return (await json<{ mode: 'demo' | 'live' }>('/recruitment/generator')).mode
  },
  parse: (text: string) =>
    json<Parsed>('/recruitment/requirements/parse', post({ requirement_text: text })),
  generateJD: (text: string, onText: (delta: string) => void, signal: AbortSignal) =>
    generate('jd/generate', { requirement_text: text }, onText, signal),
  generateCriteria: (
    content: string,
    extra: string,
    onText: (delta: string) => void,
    signal: AbortSignal,
  ) =>
    generate(
      'scoring-criteria/generate',
      { jd_content: content, extra_requirements: extra },
      onText,
      signal,
    ),
  listJobs(page: number, size: number, status: string, search: string) {
    const params = new URLSearchParams({ page: String(page), size: String(size) })
    if (status) params.set('status', status)
    if (search.trim()) params.set('search', search.trim())
    return json<{ items: Job[]; total: number; page: number; size: number }>(
      `/job-descriptions?${params}`,
    )
  },
  getJob: (id: string) => json<Job>(jobPath(id)),
  saveJob(input: JobInput, key: string, id?: string) {
    const { title, content, location, experience, salary, education } = input
    const fields = { title, content, location, experience, salary, education }
    if (id)
      return json<Job>(jobPath(id), { ...post({ ...fields, status: input.status }), method: 'PUT' })
    return json<Job>('/job-descriptions', post(fields, key))
  },
  deleteJob: (id: string) => json<DeleteResult>(jobPath(id), { method: 'DELETE' }),
  getCriteriaById: (id: string) => json<Criteria>('/scoring-criteria/' + encodeURIComponent(id)),
  async getCriteria(jobId: string) {
    const result = await json<Criteria | { criteria: null }>(jobPath(jobId) + '/scoring-criteria')
    return 'criteria' in result ? null : result
  },
  saveCriteria: (jobId: string, content: string, key: string) =>
    json<Criteria>('/scoring-criteria', post({ job_description_id: jobId, content }, key)),
  evaluateResume(jobId: string, file: File, useDefault = false) {
    const body = new FormData()
    body.set('job_description_id', jobId)
    body.set('file', file)
    if (useDefault) body.set('use_default', 'true')
    return json<Evaluation>('/resume-evaluations', { method: 'POST', body })
  },
  listEvaluations(query: EvaluationQuery) {
    return json<{ items: EvaluationSummary[]; total: number; page: number; size: number }>(
      '/resume-evaluations?' + pageQuery(query),
    )
  },
  getEvaluation: (id: string) => json<Evaluation>(evaluationPath(id)),
  setEvaluationStatus: (id: string, status: 'interview' | 'rejected') =>
    json<Evaluation>(evaluationPath(id) + '/status', { ...post({ status }), method: 'PATCH' }),
  async deleteEvaluation(id: string) {
    await request(evaluationPath(id), { method: 'DELETE' })
  },
  async exportResumes(ids: string[]) {
    return (await request('/resume-evaluations/export-zip', post({ ids }))).blob()
  },
  async downloadResume(id: string) {
    return (await request(evaluationPath(id) + '/file')).blob()
  },
  generatePlan: (evaluationId: string, onText: (delta: string) => void, signal: AbortSignal) =>
    generate('interview-plans/generate', { resume_evaluation_id: evaluationId }, onText, signal),
  async getPlanFor(evaluationId: string): Promise<InterviewPlan | null> {
    const params = new URLSearchParams({ resume_evaluation_id: evaluationId })
    const plans = await json<InterviewPlan[]>('/interview-plans?' + params)
    return plans[0] ?? null
  },
  savePlan: (evaluationId: string, content: string, key: string) =>
    json<InterviewPlan>('/interview-plans', post({ resume_evaluation_id: evaluationId, content }, key)),
  async deletePlan(id: string) {
    await request('/interview-plans/' + encodeURIComponent(id), { method: 'DELETE' })
  },
  listInterviews(query: InterviewQuery) {
    return json<{ items: InterviewSummary[]; total: number; page: number; size: number }>(
      '/interviews?' + pageQuery(query),
    )
  },
  getInterview: (id: string) => json<Interview>(interviewPath(id)),
  interviewCapabilities: () =>
    json<{ meeting_enabled: boolean; asr_enabled: boolean }>('/interviews/capabilities'),
  createMeeting: (id: string, record: boolean) =>
    json<Interview>(interviewPath(id) + '/meeting', post({ record, consent: record })),
  syncMeeting: (id: string) => json<Interview>(interviewPath(id) + '/meeting/sync', { method: 'POST' }),
  fetchMeetingTranscript: (id: string) =>
    json<Interview>(interviewPath(id) + '/transcript/tencent', { method: 'POST' }),
  transcribeInterview(id: string, file: File) {
    const body = new FormData()
    body.set('file', file)
    return json<Interview>(interviewPath(id) + '/media', { method: 'POST', body })
  },
  confirmTranscript: (id: string, draftId: string, text: string) =>
    json<Interview>(interviewPath(id) + '/draft/confirm', post({ draft_id: draftId, text })),
  discardTranscript: (id: string, draftId: string) =>
    json<Interview>(interviewPath(id) + '/draft/' + encodeURIComponent(draftId), { method: 'DELETE' }),
  createInterview: (data: InterviewCreate) => json<Interview>('/interviews', post(data)),
  updateInterview: (id: string, data: InterviewUpdate) =>
    json<Interview>(interviewPath(id), { ...post(data), method: 'PATCH' }),
  uploadInterviewMaterial(id: string, file: File) {
    const body = new FormData()
    body.set('file', file)
    return json<Interview>(interviewPath(id) + '/materials', { method: 'POST', body })
  },
  analyzeInterview: (id: string) => json<Interview>(interviewPath(id) + '/analyze', { method: 'POST' }),
  reviewInterview: (id: string, data: InterviewReview) =>
    json<InterviewEvaluation>(interviewPath(id) + '/evaluation', { ...post(data), method: 'PATCH' }),
  async deleteInterview(id: string, choice?: InterviewDeleteChoice) {
    // 保留数据库时间戳的全部小数位及原始时区，避免 Date 舍入造成错误的版本冲突。
    const query = choice ? '?' + new URLSearchParams(choice) : ''
    await request(interviewPath(id) + query, { method: 'DELETE' })
  },
  listKnowledgeBases(page: number, size: number, search?: string) {
    return json<KnowledgePage>('/knowledge-bases?' + pageQuery({ page, size, search }))
  },
  saveKnowledgeBase(data: KnowledgeInput, key: string, id?: string) {
    const { name, is_public, is_searchable } = data
    const fields = { name, is_public, is_searchable }
    if (id) return json<KnowledgeBase>(knowledgePath(id), { ...post(fields), method: 'PUT' })
    return json<KnowledgeBase>('/knowledge-bases', post(fields, key))
  },
  async deleteKnowledgeBase(id: string) {
    await request(knowledgePath(id), { method: 'DELETE' })
  },
  listDocuments(kbId: string, page: number, size: number) {
    const query = pageQuery({ knowledge_base_id: kbId, page, size })
    return json<Page<KnowledgeDocument>>('/documents?' + query)
  },
  getDocument: (id: string) => json<KnowledgeDocument>(documentPath(id)),
  uploadDocument(kbId: string, file: File) {
    const body = new FormData()
    body.set('knowledge_base_id', kbId)
    body.set('file', file)
    return json<KnowledgeDocument & { reused: boolean }>('/documents/upload', { method: 'POST', body })
  },
  async deleteDocument(id: string) {
    await request(documentPath(id), { method: 'DELETE' })
  },
  listChunks(documentId: string, page: number, size: number) {
    return json<Page<DocumentChunk>>(documentPath(documentId) + '/chunks?' + pageQuery({ page, size }))
  },
  searchKnowledgeBase(kbId: string, question: string) {
    return json<{ items: SearchHit[] }>(knowledgePath(kbId) + '/search', post({ question }))
  },
  listKnowledgeConversations(page: number, size: number, kbId?: string) {
    const query = pageQuery({ source: 'knowledge', kb_id: kbId, page, size })
    return json<Page<KnowledgeConversation>>('/conversations?' + query)
  },
  createKnowledgeConversation(title: string, key: string) {
    return json<KnowledgeConversation>('/conversations', post({ source: 'knowledge', title }, key))
  },
  async deleteConversation(id: string) {
    await request(conversationPath(id), { method: 'DELETE' })
  },
  listMessages(id: string, page: number, size: number) {
    return json<Page<KnowledgeMessage>>(conversationPath(id) + '/messages?' + pageQuery({ page, size }))
  },
  async askKnowledge(
    conversationId: string,
    question: string,
    kbId: string | null,
    onSources: (data: KnowledgeSources) => void,
    onText: (delta: string) => void,
    signal: AbortSignal,
  ) {
    const data = { conversation_id: conversationId, question, knowledge_base_id: kbId ?? undefined }
    const response = await request('/knowledge-assistant/ask', { ...post(data), signal })
    return readKnowledge(response.body, onSources, onText, conversationId)
  },
}
