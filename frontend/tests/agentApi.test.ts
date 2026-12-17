import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { agentApi, type AgentCard } from '../src/api/agent'
import { readAgent } from '../src/utils/sse'

const http = vi.fn<typeof fetch>()
const signal = new AbortController().signal
const id = 'session'
const card: AgentCard = {
  type: 'jd',
  digest: 'card-1',
  title: '确认招聘需求',
  description: '确认后生成',
  fields: [
    { name: 'salary', label: '薪资', kind: 'text', required: true },
    {
      name: 'job_title',
      label: '岗位',
      kind: 'select',
      required: true,
      options: [{ value: '1', label: '产品经理' }],
    },
  ],
  values: { job_title: '1', salary: '' },
  missing_fields: ['salary'],
}
const value = { digest: card.digest, salary: '20k' }
const jd = { kind: 'jd', id: 'jd-1', title: '产品经理' }
const criteria = { kind: 'scoring_criteria', id: 'criteria-1', title: '标准', stats: { job_id: jd.id } }
const waiting = {
  response: '请补充薪资',
  requires_confirmation: true,
  saved: false,
  artifacts: [],
  message_id: 'm1',
}
const created = {
  ...waiting,
  response: '已生成',
  requires_confirmation: false,
  saved: true,
  artifacts: [jd, criteria],
}
const events = {
  onText: vi.fn(),
  onInterrupt: vi.fn(),
  onArtifact: vi.fn(),
  onProgress: vi.fn(),
  onSources: vi.fn(),
}

function frame(event: string, seq: number, data: object = {}) {
  return 'event: ' + event + '\r\ndata: ' + JSON.stringify({ seq, thread_id: id, ...data }) + '\r\n\r\n'
}
const meta = frame('meta', 1, { conversation_id: id, stream: 'agent' })
const interrupt = frame('interrupt', 2, { payload: { card } })
const end = frame('done', 4)
const response = (text: string) =>
  new Response(text, { headers: { 'Content-Type': 'text/event-stream' } })

function call(n: number) {
  const [url, init] = http.mock.calls[n]
  return { url, ...init, headers: new Headers(init?.headers) }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal('fetch', http.mockReset())
})
afterEach(() => vi.unstubAllGlobals())

describe('工作台 API', () => {
  it('工作台来源、会话创建幂等键、路径编码、分页、恢复和仅保存已填值', async () => {
    const pending = { thread_id: 'a/b', card, values: card.values, missing_fields: card.missing_fields }
    for (const item of [
      { items: [] },
      { id: 'a/b' },
      { items: [] },
      pending,
      pending,
      { thread_id: 'a/b', card: null },
    ]) {
      http.mockResolvedValueOnce(Response.json(item))
    }
    expect((await agentApi.list(2, 20)).items).toEqual([])
    expect(call(0).url).toBe('/api/v1/conversations?source=workbench&page=2&size=20')
    const { id } = await agentApi.create('招聘', 'key')
    expect(call(1).headers.get('Idempotency-Key')).toBe('key')
    expect(JSON.parse(String(call(1).body))).toEqual({ source: 'workbench', title: '招聘' })
    expect((await agentApi.messages(id, 1, 40)).items).toEqual([])
    expect(call(2).url).toBe('/api/v1/conversations/a%2Fb/messages?page=1&size=40')
    expect(await agentApi.pending(id)).toEqual(card)
    expect(call(3).url).toBe('/api/v1/conversations/a%2Fb/pending-confirmation')
    await agentApi.patch(id, card.digest, { salary: '20k' })
    expect(call(4)).toMatchObject({ url: call(3).url, method: 'PATCH', keepalive: true })
    expect(JSON.parse(String(call(4).body))).toEqual({ digest: card.digest, values: { salary: '20k' } })
    expect(await agentApi.pending(id)).toBeNull()
  })

  it('恢复时拒绝其他线程的卡片或损坏的字段定义', async () => {
    http.mockResolvedValueOnce(Response.json({ card: null }))
    expect(await agentApi.pending(id)).toBeNull()
    for (const data of [
      { thread_id: 'other', card },
      { thread_id: 'other', card: null },
      { thread_id: id, card: { ...card, digest: '' } },
      { thread_id: id, card: { ...card, fields: [{ ...card.fields[0], options: [null] }] } },
    ]) {
      http.mockResolvedValueOnce(Response.json(data))
      await expect(agentApi.pending(id)).rejects.toMatchObject({ code: 'INVALID_RESPONSE' })
    }
  })

  it('提出需求只发送所选会话和正文，确认才传递摘要及输入值', async () => {
    http
      .mockResolvedValueOnce(response(meta + interrupt + frame('final', 3, waiting) + end))
      .mockResolvedValueOnce(
        response(
          meta +
            frame('artifact', 2, jd) +
            frame('artifact', 3, criteria) +
            frame('final', 4, created) +
            frame('done', 5),
        ),
      )
    const first = await agentApi.chat(id, '招聘', events, signal)
    expect(call(0)).toMatchObject({ url: '/api/v1/agent/chat', method: 'POST', signal })
    expect(call(0).headers.get('Accept')).toBe('text/event-stream')
    expect(JSON.parse(String(call(0).body))).toEqual({ conversation_id: id, message: '招聘' })
    expect(first).toEqual(waiting)
    expect(events.onInterrupt).toHaveBeenCalledWith(card)
    expect(events.onArtifact).not.toHaveBeenCalled()
    const result = await agentApi.resume(id, value, undefined, events, signal)
    expect(call(1)).toMatchObject({ url: '/api/v1/agent/resume', method: 'POST', signal })
    expect(JSON.parse(String(call(1).body))).toEqual({ thread_id: id, value })
    expect(events.onArtifact.mock.calls).toEqual([[jd], [criteria]])
    expect(result).toEqual(created)
  })

  it('确认上传时使用 multipart，重复确认的 HTTP 409 不重试', async () => {
    const file = new File(['合成数据'], '测试.txt')
    http.mockResolvedValueOnce(Response.json({ code: 'CONFIRMATION_DUPLICATE' }, { status: 409 }))
    await expect(agentApi.resume(id, value, file, events, signal)).rejects.toMatchObject({
      code: 'CONFIRMATION_DUPLICATE',
      status: 409,
    })
    expect(http).toHaveBeenCalledOnce()
    expect(call(0)).toMatchObject({ url: '/api/v1/agent/resume', method: 'POST', signal })
    expect(call(0).headers.has('Content-Type')).toBe(false)
    expect(Object.fromEntries(call(0).body as FormData)).toEqual({
      thread_id: id,
      value: JSON.stringify(value),
      file,
    })
    expect(events.onInterrupt).not.toHaveBeenCalled()
  })
})

describe('M11 邮件确认 API', () => {
  const fields = {
    recipient_email: 'candidate@example.com',
    subject: '面试邀请',
    body: '您好！\n请回复。',
  }
  const draft: AgentCard = {
    type: 'email',
    digest: 'draft-1',
    title: '邮件草稿',
    description: '核对收件人后发送',
    fields: [
      { name: 'recipient_email', label: '收件人', kind: 'text', required: true },
      { name: 'subject', label: '邮件主题', kind: 'text', required: true },
      { name: 'body', label: '邮件正文', kind: 'textarea', required: true },
    ],
    values: fields,
    missing_fields: [],
  }
  const confirmed = { digest: draft.digest, ...fields }
  const receipt = {
    kind: 'email_submission',
    id: 'email-1',
    title: fields.subject,
    stats: { status: 'submitted', sender: 'hr@example.com', recipient_email: fields.recipient_email },
  }
  const submitted = { ...created, response: '已提交给服务器，未确认送达', artifacts: [receipt] }
  const send = () => agentApi.sendEmail(id, confirmed, events, signal)

  it('草稿保存与恢复不发信，仅在独立确认端点提交当前线程和允许的字段', async () => {
    http
      .mockResolvedValueOnce(Response.json({ thread_id: id, card: draft }))
      .mockResolvedValueOnce(Response.json({ thread_id: id, card: draft }))
      .mockResolvedValueOnce(
        response(meta + frame('artifact', 2, receipt) + frame('final', 3, submitted) + end),
      )
    await agentApi.patch(id, draft.digest, fields)
    expect(await agentApi.pending(id)).toEqual(draft)
    expect(http.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/conversations/session/pending-confirmation',
      '/api/v1/conversations/session/pending-confirmation',
    ])
    const result = await agentApi.sendEmail(
      id,
      { ...confirmed, thread_id: 'other', sender: 'other@example.com', action: 'other' },
      events,
      signal,
    )
    expect(http).toHaveBeenCalledTimes(3)
    expect(call(2)).toMatchObject({
      url: '/api/v1/agent/send-email',
      method: 'POST',
      redirect: 'error',
      signal,
    })
    expect(call(2).headers.get('Accept')).toBe('text/event-stream')
    expect(call(2).headers.get('Content-Type')).toContain('application/json')
    expect(JSON.parse(String(call(2).body))).toEqual({ thread_id: id, ...confirmed })
    expect(events.onArtifact.mock.calls).toEqual([[receipt]])
    expect(result).toEqual(submitted)
  })

  it('SMTP 明确拒收时保留原因与新的可编辑草稿，等待再次人工确认', async () => {
    const retry = { ...draft, digest: 'draft-2' }
    const rejected = { ...waiting, response: '服务器拒收，请核对地址' }
    http.mockResolvedValueOnce(
      response(
        meta +
          frame('delta', 2, { text: rejected.response }) +
          frame('interrupt', 3, { payload: { card: retry } }) +
          frame('final', 4, rejected) +
          frame('done', 5),
      ),
    )
    expect(await send()).toEqual(rejected)
    expect(events.onText).toHaveBeenCalledWith(rejected.response)
    expect(events.onInterrupt.mock.calls).toEqual([[retry]])
    expect(events.onArtifact).not.toHaveBeenCalled()
    expect(http).toHaveBeenCalledOnce()
  })

  it('提交结果未知时传递原业务码，不重发、不报告成功', async () => {
    const error = { code: 'MAIL_SUBMISSION_UNKNOWN', message: '无法确认提交结果' }
    http.mockResolvedValueOnce(response(meta + frame('error', 2, error) + frame('done', 3)))
    await expect(send()).rejects.toMatchObject(error)
    expect(events.onInterrupt).not.toHaveBeenCalled()
    expect(events.onArtifact).not.toHaveBeenCalled()
    expect(http).toHaveBeenCalledOnce()
  })

  it('仅有 saved 标记但缺失提交回执时，按提交结果未知处理', async () => {
    const final = frame('final', 2, { ...submitted, saved: true, artifacts: [] })
    http.mockResolvedValueOnce(response(meta + final + frame('done', 3)))
    await expect(send()).rejects.toMatchObject({ code: 'MAIL_SUBMISSION_UNKNOWN' })
    expect(events.onArtifact).not.toHaveBeenCalled()
    expect(http).toHaveBeenCalledOnce()
  })

  it.each([
    ['缺失提交状态', frame('artifact', 2, { ...receipt, stats: {} })],
    ['缺失统计信息', frame('artifact', 2, { ...receipt, stats: undefined })],
    [
      '声称已送达',
      frame('final', 2, {
        ...submitted,
        artifacts: [{ ...receipt, stats: { ...receipt.stats, status: 'delivered' } }],
      }) + frame('done', 3),
    ],
  ])('邮件回执%s时拒绝采信且不自动重试', async (_, raw) => {
    http.mockResolvedValueOnce(response(meta + raw))
    await expect(send()).rejects.toMatchObject({ code: 'STREAM_INTERRUPTED' })
    expect(events.onArtifact).not.toHaveBeenCalled()
    expect(http).toHaveBeenCalledOnce()
  })

  it('登录过期只刷新凭据，不自动重放发信请求', async () => {
    http
      .mockResolvedValueOnce(Response.json({ code: 'TOKEN_EXPIRED' }, { status: 401 }))
      .mockResolvedValueOnce(Response.json({ access_token: 'test-only' }))
    await expect(send()).rejects.toMatchObject({ code: 'CONFIRM_AGAIN', status: 401 })
    expect(http.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/agent/send-email',
      '/api/v1/auth/refresh',
    ])
    expect(events.onArtifact).not.toHaveBeenCalled()
  })
})

describe('Agent SSE', () => {
  it('逐字节分帧，展示进度和引用，追问保留确认无需第二个中断', async () => {
    const sources = { count: 0, sources: [], used_kb: false, rerank_enabled: false }
    const raw =
      meta +
      ': ping\n\n' +
      frame('progress', 2, { node: 'route', step: '分析请求', status: 'running' }) +
      frame('sources', 3, sources) +
      frame('delta', 4, { text: '薪资' }) +
      frame('final', 5, waiting) +
      frame('done', 6)
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const byte of new TextEncoder().encode(raw)) controller.enqueue(Uint8Array.of(byte))
        controller.close()
      },
    })
    expect(await readAgent(stream, events, id)).toEqual(waiting)
    expect(events.onProgress).toHaveBeenCalledWith('route', '分析请求', 'running')
    expect(events.onText).toHaveBeenCalledWith('薪资')
    expect(events.onSources).toHaveBeenCalledWith(sources)
    expect(events.onInterrupt).not.toHaveBeenCalled()
  })

  it('第一项保存后第二项失败，保留第一个产物 ID 并返回业务错误', async () => {
    const error = frame('error', 3, { code: 'PARTIAL_SAVE', stage: 'graph', message: '标准未保存' })
    const stream = response(meta + frame('artifact', 2, jd) + error + end).body
    await expect(readAgent(stream, events, id)).rejects.toMatchObject({
      code: 'PARTIAL_SAVE',
      message: '标准未保存',
      details: { stage: 'graph' },
    })
    expect(events.onArtifact.mock.calls).toEqual([[jd]])
  })

  it('新需求作废旧卡时保留终态标记，新的确认不得误报已保存', async () => {
    const abandoned = { ...waiting, abandoned: true }
    const stream = response(meta + interrupt + frame('final', 3, abandoned) + end).body
    expect(await readAgent(stream, events, id)).toEqual(abandoned)
    expect(events.onInterrupt).toHaveBeenCalledWith(card)
  })

  it('新需求出错时仍可识别旧卡作废', async () => {
    const error = frame('error', 2, { code: 'AGENT_FAILED', stage: 'graph', abandoned: true })
    await expect(readAgent(response(meta + error).body, events, id)).rejects.toMatchObject({
      code: 'AGENT_FAILED',
      details: { stage: 'graph', abandoned: true },
    })
  })

  it.each([
    ['首帧类型错误', frame('delta', 1, { text: '不展示' })],
    ['跨线程', meta + frame('delta', 2, { text: '不展示', thread_id: 'other' })],
    ['序号重放', meta + frame('delta', 1, { text: '不展示' })],
    ['会话不符', frame('meta', 1, { stream: 'agent', conversation_id: 'other' })],
    ['缺少确认摘要', meta + frame('interrupt', 2, { payload: { card: { ...card, digest: null } } })],
    ['进度无状态', meta + frame('progress', 2, { node: 'a', step: '执行' })],
    ['产物无标识', meta + frame('artifact', 2, { ...jd, id: null })],
    ['确认后断线', meta + interrupt],
    ['缺少 done', meta + interrupt + frame('final', 3, waiting)],
    ['中断后宣称完成', meta + interrupt + frame('final', 3, created) + end],
    ['确认前宣称保存', meta + interrupt + frame('final', 3, { ...waiting, saved: true }) + end],
    [
      '伪造产物类型',
      meta + interrupt + frame('final', 3, { ...waiting, artifacts: [{ ...jd, kind: 'other' }] }) + end,
    ],
  ])('%s 均不得报告成功', async (_, text) => {
    await expect(readAgent(response(text).body, events, id)).rejects.toMatchObject({
      code: 'STREAM_INTERRUPTED',
    })
    expect(events.onText).not.toHaveBeenCalled()
    expect(events.onArtifact).not.toHaveBeenCalled()
  })
})
