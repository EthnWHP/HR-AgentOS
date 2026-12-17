import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let api: typeof import('../src/api').api
const http = vi.fn<typeof fetch>()
const response = (body: unknown, status = 200) => Response.json(body, { status })
const unauthorized = () => response({ code: 'TOKEN_EXPIRED', message: '登录已过期' }, 401)

function call(n: number) {
  const [url, init] = http.mock.calls[n]
  return { url, ...init, headers: new Headers(init?.headers) }
}

beforeEach(async () => {
  vi.resetModules()
  vi.stubGlobal('fetch', http.mockReset())
  api = (await import('../src/api')).api
})
afterEach(() => {
  vi.unstubAllGlobals()
})

describe('会话', () => {
  it('注册用 JSON、登录用表单，内存凭据随登出清除', async () => {
    http
      .mockResolvedValueOnce(response({}, 201))
      .mockResolvedValueOnce(response({ access_token: 'synthetic' }))
      .mockResolvedValueOnce(response({ id: 'example', username: 'demo', roles: ['user'] }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(response({ mode: 'demo' }))
    await api.register('demo', 'test@example.com', 'placeholder')
    await api.login('demo', 'placeholder')
    expect((await api.me()).roles).toEqual(['user'])
    await api.logout()
    expect(await api.mode()).toBe('demo')
    expect(JSON.parse(String(call(0).body))).toEqual({
      username: 'demo',
      email: 'test@example.com',
      password: 'placeholder',
    })
    expect(call(1).body?.toString()).toBe('username=demo&password=placeholder')
    expect(call(2).headers.get('Authorization')).toBe('Bearer synthetic')
    expect(call(3)).toMatchObject({
      url: '/api/v1/auth/logout',
      method: 'POST',
      credentials: 'same-origin',
    })
    expect(call(4).headers.has('Authorization')).toBe(false)
  })

  it('登录失败不触发刷新', async () => {
    http.mockResolvedValueOnce(
      response({ code: 'AUTH_INVALID_CREDENTIALS', message: '用户名或密码错误' }, 401),
    )
    await expect(api.login('demo', 'placeholder')).rejects.toMatchObject({
      code: 'AUTH_INVALID_CREDENTIALS',
      status: 401,
    })
    expect(http).toHaveBeenCalledOnce()
  })

  it('并发 401 只轮换一次，重放保存请求时仍使用原幂等键', async () => {
    http
      .mockResolvedValueOnce(response({ access_token: 'first' }))
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(unauthorized())
      .mockResolvedValueOnce(response({ access_token: 'second' }))
      .mockImplementation(async () => response({ id: 'x' }))
    await api.refresh()
    await Promise.all([api.getJob('x'), api.saveCriteria('x', '标准', 'key')])
    expect(http.mock.calls.map(([url]) => url)).toEqual([
      '/api/v1/auth/refresh',
      '/api/v1/job-descriptions/x',
      '/api/v1/scoring-criteria',
      '/api/v1/auth/refresh',
      '/api/v1/job-descriptions/x',
      '/api/v1/scoring-criteria',
    ])
    expect(call(3).headers.has('Authorization')).toBe(false)
    expect(call(4).headers.get('Authorization')).toBe('Bearer second')
    expect(call(5).headers.get('Idempotency-Key')).toBe('key')
    expect(call(5).body).toEqual(call(2).body)
    expect(JSON.parse(String(call(5).body))).toEqual({ job_description_id: 'x', content: '标准' })
  })

  it('旧会话迟到的 401 不得以新身份重放', async () => {
    let resolve!: (response: Response) => void
    const delayed = new Promise<Response>((done) => {
      resolve = done
    })
    http
      .mockResolvedValueOnce(response({ access_token: 'first' }))
      .mockReturnValueOnce(delayed)
      .mockResolvedValueOnce(response({ access_token: 'another' }))
    await api.login('user1', 'placeholder')
    const pending = api.deleteJob('x')
    await api.login('user2', 'placeholder')
    resolve(unauthorized())
    await expect(pending).rejects.toMatchObject({ status: 401 })
    expect(http).toHaveBeenCalledTimes(3)
  })

  it.each([true, false])(
    '刷新失败或重试仍收到 401 时通知一次，停止重试（刷新失败 %s）',
    async (failed) => {
      const expired = vi.fn()
      api.onExpired(expired)
      http
        .mockResolvedValueOnce(response({ access_token: 'first' }))
        .mockResolvedValueOnce(unauthorized())
        .mockResolvedValueOnce(failed ? unauthorized() : response({ access_token: 'second' }))
        .mockImplementation(async () => unauthorized())
      await api.refresh()
      await expect(api.me()).rejects.toMatchObject({ status: 401 })
      expect(expired).toHaveBeenCalledOnce()
      expect(http).toHaveBeenCalledTimes(failed ? 3 : 4)
    },
  )
})

describe('知识库与文档', () => {
  it('分页搜索库名，创建与编辑只发送三个可写字段', async () => {
    http
      .mockResolvedValueOnce(response({ access_token: 'synthetic' }))
      .mockResolvedValueOnce(response({ items: [], is_admin: false, embedding_model: 'demo' }))
      .mockResolvedValueOnce(response({ id: 'kb' }, 201))
      .mockResolvedValueOnce(response({ id: 'kb' }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    await api.refresh()
    expect((await api.listKnowledgeBases(2, 20, ' A+B ')).embedding_model).toBe('demo')
    expect(call(1).url).toBe('/api/v1/knowledge-bases?page=2&size=20&search=A%2BB')
    expect(call(1).headers.get('Authorization')).toBe('Bearer synthetic')
    const data = { name: '员工手册', is_public: false, is_searchable: true }
    const item = { ...data, id: 'kb', can_manage: true, is_owner: true, document_count: 5 }
    await api.saveKnowledgeBase(item, 'key')
    expect(call(2)).toMatchObject({ url: '/api/v1/knowledge-bases', method: 'POST' })
    expect(call(2).headers.get('Idempotency-Key')).toBe('key')
    expect(JSON.parse(String(call(2).body))).toEqual(data)
    await api.saveKnowledgeBase({ ...item, is_searchable: false }, 'ignore', 'a/b')
    expect(call(3)).toMatchObject({ url: '/api/v1/knowledge-bases/a%2Fb', method: 'PUT' })
    expect(call(3).headers.has('Idempotency-Key')).toBe(false)
    expect(JSON.parse(String(call(3).body))).toEqual({ ...data, is_searchable: false })
    await api.deleteKnowledgeBase('a/b')
    expect(call(4)).toMatchObject({ url: '/api/v1/knowledge-bases/a%2Fb', method: 'DELETE' })
  })

  it('按库上传原件，区分处理中与复用，再查询文档、分页分块与删除', async () => {
    const file = new File(['入职培训'], '员工手册.md')
    const completed = { id: 'doc', processing_status: 'completed', chunk_count: 3 }
    http
      .mockResolvedValueOnce(
        response({ id: 'doc', processing_status: 'processing', reused: false }, 202),
      )
      .mockResolvedValueOnce(response(completed))
      .mockResolvedValueOnce(response({ ...completed, reused: true }))
      .mockResolvedValueOnce(response({ items: [completed] }))
      .mockResolvedValueOnce(response({ items: [{ chunk_index: 2, content: '入职培训' }] }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    expect((await api.uploadDocument('a&b', file)).processing_status).toBe('processing')
    expect(call(0)).toMatchObject({ url: '/api/v1/documents/upload', method: 'POST' })
    expect(call(0).headers.has('Content-Type')).toBe(false)
    expect(Object.fromEntries(call(0).body as FormData)).toEqual({ knowledge_base_id: 'a&b', file })
    expect((await api.getDocument('d/f')).chunk_count).toBe(3)
    expect(call(1).url).toBe('/api/v1/documents/d%2Ff')
    expect((await api.uploadDocument('a&b', file)).reused).toBe(true)
    expect((await api.listDocuments('a&b', 1, 20)).items).toEqual([completed])
    expect(call(3).url).toBe('/api/v1/documents?knowledge_base_id=a%26b&page=1&size=20')
    expect((await api.listChunks('d/f', 2, 2)).items[0].content).toBe('入职培训')
    expect(call(4).url).toBe('/api/v1/documents/d%2Ff/chunks?page=2&size=2')
    await api.deleteDocument('d/f')
    expect(call(5)).toMatchObject({ url: '/api/v1/documents/d%2Ff', method: 'DELETE' })
  })

  it('在指定库检索，只收到来源时不另取正文，越权错误原样交给页面', async () => {
    const hit = { file_name: '员工手册.md', document_id: 'd', chunk_index: 0, score: 0.79 }
    http
      .mockResolvedValueOnce(response({ items: [hit] }))
      .mockResolvedValueOnce(response({ code: 'NOT_FOUND', message: '未找到文档' }, 404))
    const question = '新员工培训时间？'
    expect((await api.searchKnowledgeBase('a/b', question)).items).toEqual([hit])
    expect(call(0)).toMatchObject({ url: '/api/v1/knowledge-bases/a%2Fb/search', method: 'POST' })
    expect(JSON.parse(String(call(0).body))).toEqual({ question })
    expect(http).toHaveBeenCalledOnce()
    await expect(api.listChunks('d', 1, 20)).rejects.toMatchObject({ code: 'NOT_FOUND', status: 404 })
  })
})

describe('制度问答', () => {
  it('仅列知识问答会话，按知识库筛选并编码路径，建会话携带幂等键', async () => {
    http
      .mockResolvedValueOnce(response({ items: [] }))
      .mockResolvedValueOnce(response({ items: [] }))
      .mockResolvedValueOnce(response({ id: 'a/b' }, 201))
      .mockResolvedValueOnce(response({ items: [{ content: '已保存', seq: 3 }] }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    await api.listKnowledgeConversations(1, 10)
    expect(call(0).url).toBe('/api/v1/conversations?source=knowledge&page=1&size=10')
    await api.listKnowledgeConversations(2, 10, 'a&b')
    expect(call(1).url).toBe('/api/v1/conversations?source=knowledge&kb_id=a%26b&page=2&size=10')
    const chat = await api.createKnowledgeConversation('入职', 'key')
    expect(call(2)).toMatchObject({ url: '/api/v1/conversations', method: 'POST' })
    expect(call(2).headers.get('Idempotency-Key')).toBe('key')
    expect(JSON.parse(String(call(2).body))).toEqual({ source: 'knowledge', title: '入职' })
    const history = await api.listMessages(chat.id, 2, 30)
    expect(call(3).url).toBe('/api/v1/conversations/a%2Fb/messages?page=2&size=30')
    expect(history.items[0].seq).toBe(3)
    await api.deleteConversation(chat.id)
    expect(call(4)).toMatchObject({ url: '/api/v1/conversations/a%2Fb', method: 'DELETE' })
  })

  it.each(['kb', null])(
    '提问只传会话、问题、可选库 %s，凭据、取消信号和流式回调直达接口',
    async (kbId) => {
      const frames =
        'event: meta\ndata: {"conversation_id":"chat","stream":"knowledge"}\n\n' +
        'event: sources\ndata: {"count":0,"sources":[],"used_kb":false,"rerank_enabled":false}\n\n' +
        'event: delta\ndata: {"text":"未使用知识库"}\n\n' +
        'event: final\ndata: {"saved":true,"message_id":"answer","response":"未使用知识库。你好"}\n\n' +
        'event: done\ndata: {}\n\n'
      http
        .mockResolvedValueOnce(response({ access_token: 'synthetic' }))
        .mockResolvedValueOnce(new Response(frames))
      await api.refresh()
      const onSources = vi.fn()
      const onText = vi.fn()
      const signal = new AbortController().signal
      const answer = await api.askKnowledge('chat', '你好', kbId, onSources, onText, signal)
      expect(call(1)).toMatchObject({ url: '/api/v1/knowledge-assistant/ask', method: 'POST' })
      expect(call(1).headers.get('Authorization')).toBe('Bearer synthetic')
      expect(call(1).signal).toBe(signal)
      expect(JSON.parse(String(call(1).body))).toStrictEqual({
        conversation_id: 'chat',
        question: '你好',
        ...(kbId ? { knowledge_base_id: kbId } : {}),
      })
      expect(onSources).toHaveBeenCalledWith(expect.objectContaining({ count: 0, used_kb: false }))
      expect(onText).toHaveBeenCalledWith('未使用知识库')
      expect(answer).toEqual({ response: '未使用知识库。你好', saved: true, message_id: 'answer' })
    },
  )

  it('会话越权时保留 HTTP 状态与错误，不消费响应为正文', async () => {
    http.mockResolvedValueOnce(response({ code: 'NOT_FOUND', message: '会话不存在' }, 404))
    const callback = vi.fn()
    const result = api.askKnowledge(
      'other',
      '问题',
      null,
      callback,
      callback,
      new AbortController().signal,
    )
    await expect(result).rejects.toMatchObject({ status: 404, code: 'NOT_FOUND' })
    expect(callback).not.toHaveBeenCalled()
  })
})

describe('招聘资源', () => {
  it('面试删除仅发送用户明确选择的方式与原始时间戳，普通删除不带参数', async () => {
    http.mockImplementation(async () => new Response(null, { status: 204 }))
    const expected_updated_at = '2030-01-01T01:02:03.456789+08:00'
    await api.deleteInterview('a/b')
    expect(call(0)).toMatchObject({ method: 'DELETE', url: '/api/v1/interviews/a%2Fb' })
    for (const mode of ['local_only', 'cancel_and_delete'] as const) {
      await api.deleteInterview('a/b', { mode, expected_updated_at })
      const { method, url, body } = call(http.mock.calls.length - 1)
      const path = new URL(String(url), 'https://test')
      expect(method).toBe('DELETE')
      expect(body).toBeUndefined()
      expect(path.pathname).toBe('/api/v1/interviews/a%2Fb')
      expect(Object.fromEntries(path.searchParams)).toEqual({ mode, expected_updated_at })
    }
    expect(http).toHaveBeenCalledTimes(3)
  })

  it('新增只发白名单与幂等键，更新状态写入原 ID', async () => {
    http.mockImplementation(async () => response({ id: 'x' }))
    const item = {
      id: 'x',
      owner_id: 'other',
      status: 'published' as const,
      title: '工程师',
      content: '岗位职责',
      salary: null,
    }
    await api.saveJob(item, 'key')
    await api.saveJob(item, 'unused', 'x')
    expect(call(0)).toMatchObject({ url: '/api/v1/job-descriptions', method: 'POST' })
    expect(call(0).headers.get('Idempotency-Key')).toBe('key')
    const body = { title: '工程师', content: '岗位职责', salary: null }
    expect(JSON.parse(String(call(0).body))).toEqual(body)
    expect(call(1)).toMatchObject({ url: '/api/v1/job-descriptions/x', method: 'PUT' })
    expect(JSON.parse(String(call(1).body))).toEqual({ ...body, status: 'published' })
  })

  it('列表编码筛选条件和搜索词，按岗位区分空标准与最新版本', async () => {
    http
      .mockResolvedValueOnce(response({ items: [] }))
      .mockResolvedValueOnce(response({ items: [] }))
      .mockResolvedValueOnce(response({ criteria: null }))
      .mockResolvedValueOnce(response({ id: 's', version: 2 }))
      .mockResolvedValueOnce(response({ id: 's/old', version: 1 }))
    await api.listJobs(1, 20, '', ' ')
    await api.listJobs(2, 10, 'draft', ' C++ ')
    expect(call(0).url).toBe('/api/v1/job-descriptions?page=1&size=20')
    expect(call(1).url).toBe('/api/v1/job-descriptions?page=2&size=10&status=draft&search=C%2B%2B')
    expect(await api.getCriteria('x')).toBeNull()
    expect(call(2).url).toBe('/api/v1/job-descriptions/x/scoring-criteria')
    expect((await api.getCriteria('x'))?.version).toBe(2)
    expect((await api.getCriteriaById('s/old')).version).toBe(1)
    expect(call(4).url).toBe('/api/v1/scoring-criteria/s%2Fold')
  })

  it('需求解析、两条生成流分别调用对应接口，生成不自动保存', async () => {
    const signal = new AbortController().signal
    http
      .mockResolvedValueOnce(response({ job_title: '工程师' }))
      .mockImplementation(
        async () => new Response('event: final\ndata: {"response":"测试"}\n\nevent: done\ndata: {}\n\n'),
      )
    expect((await api.parse('招聘')).job_title).toBe('工程师')
    await api.generateJD('岗位', vi.fn(), signal)
    await api.generateCriteria('正文', '附加要求', vi.fn(), signal)
    expect(http.mock.calls.map(([url, init]) => [url, JSON.parse(String(init?.body))])).toEqual([
      ['/api/v1/recruitment/requirements/parse', { requirement_text: '招聘' }],
      ['/api/v1/recruitment/jd/generate', { requirement_text: '岗位' }],
      [
        '/api/v1/recruitment/scoring-criteria/generate',
        { jd_content: '正文', extra_requirements: '附加要求' },
      ],
    ])
  })

  it('删除失败保留清单，网络异常与非 JSON 返回不泄露原始内容', async () => {
    const failed = [{ kind: 'scoring_criteria', id: 's', reason: '删除失败' }]
    http
      .mockResolvedValueOnce(
        response({ code: 'DELETE_FAILED', message: '未删除', details: { failed } }, 409),
      )
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(new Response('<html>internal</html>', { status: 502 }))
      .mockResolvedValueOnce(new Response('invalid'))
    await expect(api.deleteJob('x')).rejects.toMatchObject({
      code: 'DELETE_FAILED',
      status: 409,
      details: { failed },
    })
    await expect(api.getJob('x')).rejects.toMatchObject({ code: 'NETWORK_ERROR' })
    await expect(api.getJob('x')).rejects.toMatchObject({ code: 'HTTP_ERROR', status: 502 })
    await expect(api.getJob('x')).rejects.toMatchObject({ code: 'INVALID_RESPONSE' })
  })
})

describe('简历筛选与面试方案', () => {
  it('逐件上传原件，通用标准仅在勾选时传递，Content-Type 留给浏览器设置', async () => {
    const file = new File(['SQL'], 'resume.txt')
    http.mockImplementation(async () => response({ id: 'a' }, 201))
    await api.evaluateResume('job', file)
    await api.evaluateResume('other', file, true)
    expect(call(0).url).toBe('/api/v1/resume-evaluations')
    expect(call(0).headers.has('Content-Type')).toBe(false)
    const payload = call(0).body as FormData
    expect(payload.get('file')).toBe(file)
    expect(payload.get('job_description_id')).toBe('job')
    expect(payload.has('use_default')).toBe(false)
    expect((call(1).body as FormData).get('use_default')).toBe('true')
  })

  it('筛选保留最低 0 分与关键字，人工分流仅提交状态', async () => {
    http.mockImplementation(async () => response({}))
    await api.listEvaluations({ page: 1, size: 10, status: '', search: ' C++ ', min_score: 0 })
    expect(call(0).url).toBe('/api/v1/resume-evaluations?page=1&size=10&search=C%2B%2B&min_score=0')
    await api.getEvaluation('abc')
    expect(call(1).url).toBe('/api/v1/resume-evaluations/abc')
    await api.setEvaluationStatus('abc', 'interview')
    expect(call(2)).toMatchObject({ method: 'PATCH', url: '/api/v1/resume-evaluations/abc/status' })
    expect(JSON.parse(String(call(2).body))).toEqual({ status: 'interview' })
    await api.deleteEvaluation('abc')
    expect(call(3)).toMatchObject({ method: 'DELETE', url: '/api/v1/resume-evaluations/abc' })
  })

  it('原件与压缩包按二进制读取，越权响应保留错误码', async () => {
    http
      .mockResolvedValueOnce(new Response('txt'))
      .mockResolvedValueOnce(new Response('zip'))
      .mockResolvedValueOnce(response({ code: 'NOT_FOUND', message: '未找到简历评价' }, 404))
    expect((await api.downloadResume('abc')).size).toBe(3)
    expect(call(0).url).toBe('/api/v1/resume-evaluations/abc/file')
    expect((await api.exportResumes(['abc'])).size).toBe(3)
    expect(JSON.parse(String(call(1).body))).toEqual({ ids: ['abc'] })
    await expect(api.downloadResume('other')).rejects.toMatchObject({ code: 'NOT_FOUND' })
  })

  it('按评价 ID 生成与保存，回读空方案明确返回 null', async () => {
    const frames =
      'event: final\ndata: {"response":"方案","stats":{"question_count":15}}\n\nevent: done\ndata: {}\n\n'
    http
      .mockResolvedValueOnce(response([]))
      .mockResolvedValueOnce(new Response(frames))
      .mockResolvedValueOnce(response({ id: 'p' }, 201))
      .mockResolvedValueOnce(response([{ id: 'p' }]))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    expect(await api.getPlanFor('abc')).toBeNull()
    expect(call(0).url).toBe('/api/v1/interview-plans?resume_evaluation_id=abc')
    const result = await api.generatePlan('abc', vi.fn(), new AbortController().signal)
    expect(result.stats.question_count).toBe(15)
    expect(JSON.parse(String(call(1).body))).toEqual({ resume_evaluation_id: 'abc' })
    await api.savePlan('abc', result.response, 'request-id')
    expect(call(2).headers.get('Idempotency-Key')).toBe('request-id')
    expect(JSON.parse(String(call(2).body))).toEqual({ resume_evaluation_id: 'abc', content: '方案' })
    expect((await api.getPlanFor('abc'))?.id).toBe('p')
    await api.deletePlan('p')
    expect(call(4)).toMatchObject({ method: 'DELETE', url: '/api/v1/interview-plans/p' })
  })
})
