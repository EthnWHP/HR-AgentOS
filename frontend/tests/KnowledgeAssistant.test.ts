import {
  enableAutoUnmount,
  flushPromises,
  mount,
  RouterLinkStub,
  type VueWrapper,
} from '@vue/test-utils'
import { beforeEach, afterEach, expect, test, vi } from 'vitest'
import KnowledgeAssistant from '../src/views/KnowledgeAssistant.vue'
import {
  api,
  ApiError,
  type KnowledgeConversation,
  type KnowledgeMessage,
  type KnowledgeSources,
  type Page,
} from '../src/api'

const { route, replace } = vi.hoisted(() => ({
  route: { query: {} as Record<string, string> },
  replace: vi.fn(),
}))
vi.mock('vue-router', () => ({ useRoute: () => route, useRouter: () => ({ replace }) }))

const times = { created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:01:00Z' }
const base = {
  id: 'mine',
  name: '入职制度',
  document_count: 1,
  is_public: false,
  is_owner: true,
  can_manage: true,
  is_searchable: true,
  ...times,
}
const shared = { ...base, id: 'others', is_owner: false, is_public: true, can_manage: false }
const disabled = { ...base, id: 'disabled', is_searchable: false }
const session: KnowledgeConversation = {
  id: 'abc',
  title: '试用期由谁审批？',
  source: 'knowledge',
  message_count: 2,
  ...times,
}
const source = { file_name: '员工手册.md', document_id: 'b1', chunk_index: 1, score: 0.74789 }
const ownSource = { ...source, document_id: 'a1', text: '<img src=x onerror=alert()>由部门负责人审批' }
const results: KnowledgeSources = {
  sources: [ownSource, source],
  used_kb: true,
  count: 2,
  rerank_enabled: false,
  rerank_status: 'off',
}
const common: KnowledgeSources = { sources: [], count: 0, used_kb: false, rerank_enabled: false }
const completed = { response: '由部门负责人审批 [1]。', saved: true, message_id: 'm2' }
const user: KnowledgeMessage = {
  id: 'm1',
  role: 'user',
  content: session.title,
  seq: 1,
  conversation_id: session.id,
  created_at: times.created_at,
  context: { status: 'complete', knowledge_base_id: base.id },
}
const answer: KnowledgeMessage = {
  ...user,
  id: 'm2',
  role: 'assistant',
  seq: 2,
  content: completed.response,
  context: { ...user.context, ...results },
}
function list<T>(items: T[], total = items.length, page = 1): Page<T> {
  return { items, page, total, size: 100 }
}
const catalog = {
  ...list([base, shared, disabled]),
  is_admin: false,
  embedding_model: 'demo',
  chat_model: 'demo',
}
const scope = 'select[aria-label=检索范围]'
const submit = '.actions button'
const filter = 'select[aria-label=筛选会话知识库]'
enableAutoUnmount(afterEach)
beforeEach(() => {
  route.query = {}
  replace.mockReset()
  vi.spyOn(api, 'listKnowledgeBases').mockResolvedValue(catalog)
  vi.spyOn(api, 'listKnowledgeConversations').mockResolvedValue(list([session]))
  vi.spyOn(api, 'createKnowledgeConversation').mockResolvedValue(session)
  vi.spyOn(api, 'listMessages').mockResolvedValue(list([user, answer]))
  vi.spyOn(api, 'deleteConversation').mockResolvedValue(undefined)
  vi.spyOn(api, 'askKnowledge').mockImplementation(async (_id, _question, _kb, sources, text) => {
    sources(results)
    text('尚未完成')
    return completed
  })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})
async function view(query: Record<string, string> = {}) {
  route.query = query
  const wrapper = mount(KnowledgeAssistant, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await flushPromises()
  return wrapper
}
async function ask(wrapper: VueWrapper, question = session.title) {
  await wrapper.get('textarea').setValue(question)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

test('回车发送多行文本，换行、输入法选词和长按回车不会误发', async () => {
  const wrapper = await view()
  const textarea = wrapper.get('textarea')
  await textarea.setValue('第一行\n第二行')
  for (const opts of [{ shiftKey: true }, { isComposing: true }, { keyCode: 229 }]) {
    const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, ...opts })
    expect(textarea.element.dispatchEvent(event)).toBe(true)
  }
  await textarea.trigger('keydown', { key: 'Enter', repeat: true })
  expect(api.createKnowledgeConversation).not.toHaveBeenCalled()
  await textarea.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(api.askKnowledge).toHaveBeenCalledOnce()
  expect(vi.mocked(api.askKnowledge).mock.calls[0][1]).toBe('第一行\n第二行')
})

test('按指定知识库发送，流式来源先于回答，结束后才标注已保存；追问沿用同一会话', async () => {
  let finish: () => void
  vi.mocked(api.askKnowledge).mockImplementationOnce(async (_id, _question, _kb, sources, text) => {
    sources(results)
    text('第一段')
    await new Promise<void>((resolve) => {
      finish = resolve
    })
    return completed
  })
  const wrapper = await view({ kb_id: 'mine' })
  expect(wrapper.get<HTMLSelectElement>(scope).element.value).toBe('mine')
  expect(wrapper.find(scope + ' option[value=disabled]').exists()).toBe(false)
  expect(wrapper.get<HTMLButtonElement>(submit).element.disabled).toBe(true)
  await ask(wrapper, '   ')
  expect(api.askKnowledge).not.toHaveBeenCalled()
  await ask(wrapper, ' ' + session.title + ' ')
  expect(api.createKnowledgeConversation).toHaveBeenCalledWith(
    session.title,
    expect.stringMatching(/^[a-f\d-]{36}$/),
  )
  expect(replace).toHaveBeenCalledWith({
    path: '/knowledge/ask',
    query: { conversation_id: session.id },
  })
  expect(api.askKnowledge).toHaveBeenCalledWith(
    'abc',
    session.title,
    'mine',
    expect.any(Function),
    expect.any(Function),
    expect.any(AbortSignal),
  )
  expect(wrapper.get('.answer .content').text()).toBe('第一段')
  expect(wrapper.get('.status').text()).toBe('正在生成')
  expect(wrapper.get('summary').text()).toContain('参考来源（2）')
  expect(wrapper.get('summary').text()).toContain('融合得分')
  await wrapper.get('form').trigger('submit')
  expect(api.askKnowledge).toHaveBeenCalledOnce()
  finish!()
  await flushPromises()
  expect(wrapper.get('.status').text()).toBe('已保存')
  expect(wrapper.get('.content').text()).toBe(completed.response)
  await wrapper.get('.cite').trigger('click')
  expect(wrapper.get<HTMLDetailsElement>('details').element.open).toBe(true)
  const [mine, publicHit] = wrapper.findAll('.source')
  expect(mine.text()).toContain('[1] 员工手册.md')
  expect(mine.text()).toContain('第 2 块')
  expect(mine.text()).toContain('0.7479')
  expect(mine.get('.excerpt').text()).toBe(ownSource.text)
  expect(mine.find('img').exists()).toBe(false)
  expect(publicHit.find('.excerpt').exists()).toBe(false)
  expect(publicHit.text()).toContain(source.document_id)
  await wrapper.get('textarea').setValue('之后怎么处理？')
  await wrapper.get('textarea').trigger('keydown', { key: 'Enter', ctrlKey: true })
  await flushPromises()
  expect(api.askKnowledge).toHaveBeenCalledTimes(2)
  expect(api.createKnowledgeConversation).toHaveBeenCalledOnce()
  expect(wrapper.findAll('.answer')).toHaveLength(2)
})

test('通用回答含标记、不生成假来源或渲染外部 HTML，支持新会话、示例和重试', async () => {
  vi.mocked(api.createKnowledgeConversation).mockRejectedValueOnce(new ApiError('ERR', '创建失败'))
  const response = '【未使用知识库】<img src=x> 请确认 [9]'
  vi.mocked(api.askKnowledge).mockImplementation(async (_id, _q, _kb, src) => {
    src(common)
    return { ...completed, response }
  })
  const wrapper = await view()
  await wrapper.get('.suggestions button').trigger('click')
  expect(wrapper.get<HTMLTextAreaElement>('textarea').element.value).toContain('转正')
  await ask(wrapper, '<a href="">问</a>')
  expect(wrapper.get('.warning').text()).toContain('创建失败')
  expect(wrapper.find('.question a').exists()).toBe(false)
  await wrapper.get('.warning button').trigger('click')
  await flushPromises()
  const first = vi.mocked(api.createKnowledgeConversation).mock.calls
  expect(first[1]).toEqual(first[0])
  expect(vi.mocked(api.askKnowledge).mock.calls[0][2]).toBeNull()
  expect(wrapper.get('.general').text()).toBe(response)
  expect(wrapper.text()).toContain('参考来源 0 条')
  expect(wrapper.find('.cite,.source,.content img').exists()).toBe(false)
  await wrapper.get('.top button').trigger('click')
  expect(wrapper.find('.answer').exists()).toBe(false)
  expect(wrapper.find('.welcome').exists()).toBe(true)
})

test.each([
  ['EMPTY_CONTENT', '', '未收到正文'],
  ['STREAM_INTERRUPTED', '', '连接中断'],
  ['STREAM_INTERRUPTED', '半句', '仅收到部分正文'],
  ['SOME_ERROR', '', '回答失败'],
  ['SAVE_FAILED', '完整回答', '保存失败'],
  ['CHAT_CONNECTION', '', '连接中断'],
])('流式错误 %s 和已有内容“%s”显示为“%s”', async (code, partial, status) => {
  vi.mocked(api.askKnowledge).mockImplementationOnce(async (_id, _q, _kb, src, add) => {
    src(results)
    add(partial)
    throw new ApiError(code, '本轮异常', { stage: code === 'SAVE_FAILED' ? 'persist' : 'generate' })
  })
  const wrapper = await view()
  await ask(wrapper)
  expect(wrapper.get('.status').text()).toBe(status)
  expect(wrapper.get('.content').text()).toBe(partial)
  expect(wrapper.find('.warning button').exists()).toBe(true)
  await wrapper.get('.warning button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.status').at(-1)?.text()).toBe('已保存')
})

test('流结束后保留未保存正文，不以 done 判断是否入库', async () => {
  vi.mocked(api.askKnowledge).mockResolvedValueOnce({ ...completed, saved: false, message_id: null })
  const wrapper = await view()
  await ask(wrapper)
  expect(wrapper.get('.status').text()).toBe('保存失败')
  expect(wrapper.get('.content').text()).toBe(completed.response)
  expect(wrapper.get('.warning').text()).toContain('未写入历史')
})

test('历史中的保存失败可见，SSE 标记 partial 时优先保留部分正文状态', async () => {
  const failed: KnowledgeMessage = {
    ...answer,
    context: { ...answer.context, saved: false, failure_code: 'SAVE_FAILED', status: 'failed' },
  }
  vi.mocked(api.listMessages).mockResolvedValueOnce(list([user, failed]))
  vi.mocked(api.askKnowledge).mockRejectedValueOnce(
    new ApiError('CHAT_INTERRUPTED', '模型输出中断', { stage: 'generate', status: 'partial' }),
  )
  const wrapper = await view({ conversation_id: 'abc' })
  expect(wrapper.get('.status').text()).toBe('保存失败')
  await ask(wrapper)
  expect(wrapper.findAll('.status').at(-1)?.text()).toBe('仅收到部分正文')
})

test('停止回答中断在途请求，离开页面时也取消请求', async () => {
  vi.mocked(api.askKnowledge).mockImplementation(async (_id, _q, _kb, _src, delta, signal) => {
    delta('片段')
    return new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason)))
  })
  const wrapper = await view()
  await ask(wrapper)
  await wrapper.get(submit).trigger('click')
  await flushPromises()
  expect(wrapper.get('.status').text()).toBe('仅收到部分正文')
  expect(wrapper.text()).toContain('已停止生成')
  await ask(wrapper)
  const signal = vi.mocked(api.askKnowledge).mock.calls[1][5]
  wrapper.unmount()
  expect(signal.aborted).toBe(true)
})

test('按会话 ID 刷新回读，按库筛选历史，切换会话，直接删除当前会话', async () => {
  const wrapper = await view({ conversation_id: session.id })
  expect(api.listMessages).toHaveBeenCalledWith(session.id, 1, 40)
  expect(wrapper.get('.question').text()).toBe(user.content)
  expect(wrapper.get('.content').text()).toBe(answer.content)
  expect(wrapper.get<HTMLSelectElement>(scope).element.value).toBe('mine')
  expect(wrapper.findAll('.source')).toHaveLength(2)
  const second = { ...session, id: 'abc-2', title: '第二次会话' }
  vi.mocked(api.listKnowledgeConversations).mockResolvedValueOnce(list([second], 11))
  await wrapper.get(filter).setValue('others')
  await flushPromises()
  expect(api.listKnowledgeConversations).toHaveBeenLastCalledWith(1, 10, 'others')
  expect(wrapper.get('.open').text()).toContain(second.title)
  await wrapper.get('[aria-label=会话下一页]').trigger('click')
  await flushPromises()
  expect(api.listKnowledgeConversations).toHaveBeenLastCalledWith(2, 10, 'others')
  await wrapper.get('.open').trigger('click')
  await flushPromises()
  vi.mocked(api.listKnowledgeConversations).mockResolvedValue(list([]))
  await wrapper.get('.delete').trigger('click')
  await flushPromises()
  expect(api.deleteConversation).toHaveBeenCalledWith(session.id)
  expect(wrapper.find('.answer').exists()).toBe(false)
  expect(wrapper.text()).toContain('暂无会话')
})

test('读取中断、空输出、部分输出、失败与重排结果的历史，各状态独立', async () => {
  const states = ['interrupted', 'empty', 'partial', 'failed', 'complete'] as const
  const items = states.map((status, i) => ({
    ...answer,
    id: 'answer' + i,
    context: {
      ...answer.context,
      status,
      rerank_status: i === 4 ? ('applied' as const) : ('fallback' as const),
      rerank_enabled: i === 4,
    },
  }))
  vi.mocked(api.listMessages).mockResolvedValueOnce(list(items))
  const wrapper = await view({ conversation_id: 'abc' })
  expect(wrapper.findAll('.status').map((s) => s.text())).toEqual([
    '连接中断',
    '未收到正文',
    '仅收到部分正文',
    '回答失败',
    '已保存',
  ])
  expect(wrapper.get('summary').text()).toContain('重排失败')
  expect(wrapper.findAll('summary').at(-1)?.text()).toContain('重排得分')
})

test('目录分页载入，拒绝失效库，显式切换后才允许发送，显示真实服务提醒', async () => {
  vi.mocked(api.listKnowledgeBases)
    .mockRejectedValueOnce(new ApiError('ERR', '加载错误'))
    .mockResolvedValueOnce({ ...catalog, ...list([base], 101), chat_model: 'qwen-test' })
    .mockResolvedValueOnce({ ...catalog, ...list([shared], 101, 2) })
  const wrapper = await view({ kb_id: 'missing' })
  expect(wrapper.get('.error').text()).toContain('加载错误')
  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(api.listKnowledgeBases).toHaveBeenLastCalledWith(2, 100)
  expect(wrapper.get('.error').text()).toContain('不可用')
  expect(wrapper.get('.privacy').text()).toContain('阿里云百炼')
  await ask(wrapper)
  expect(api.askKnowledge).not.toHaveBeenCalled()
  await wrapper.get(scope).setValue('others')
  await ask(wrapper)
  expect(vi.mocked(api.askKnowledge).mock.calls[0][2]).toBe('others')
})

test('空目录显示上传入口，读取会话失败可重试，删除失败也可恢复', async () => {
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({
    ...catalog,
    ...list([]),
    embedding_model: 'e-test',
  })
  vi.mocked(api.listKnowledgeConversations).mockRejectedValueOnce(new ApiError('ERR', '会话列表错误'))
  vi.mocked(api.listMessages).mockRejectedValueOnce(new ApiError('ERR', '消息错误'))
  vi.mocked(api.deleteConversation).mockRejectedValueOnce(new ApiError('ERR', '删除异常'))
  const wrapper = await view()
  expect(wrapper.text()).toContain('上传制度文档')
  expect(wrapper.get('.privacy').text()).toContain('生成向量')
  await wrapper.get('aside .error button').trigger('click')
  await flushPromises()
  await wrapper.get('.open').trigger('click')
  await flushPromises()
  expect(wrapper.get('.thread .error').text()).toContain('消息错误')
  await wrapper.get('.thread .error button').trigger('click')
  await flushPromises()
  expect(wrapper.find('.answer').exists()).toBe(true)
  await wrapper.get('.delete').trigger('click')
  await flushPromises()
  expect(wrapper.get('aside .error').text()).toContain('删除异常')
  expect(wrapper.find('.answer').exists()).toBe(true)
})

test('刷新时仍在生成的历史继续轮询，加载更早消息按序号消除重叠', async () => {
  vi.useFakeTimers()
  const middle = { ...user, seq: 41 }
  const last = { ...answer, seq: 42 }
  const previous = { ...user, id: 'older', seq: 40, content: '更早的问题' }
  vi.mocked(api.listMessages)
    .mockResolvedValueOnce(
      list([middle, { ...last, context: { ...last.context, status: 'processing' } }], 42),
    )
    .mockResolvedValueOnce(list([middle, last], 42))
    .mockResolvedValueOnce(list([previous, middle], 42, 2))
  const wrapper = await view({ conversation_id: 'abc' })
  expect(wrapper.get<HTMLTextAreaElement>('textarea').element.disabled).toBe(true)
  await vi.advanceTimersByTimeAsync(2200)
  await flushPromises()
  expect(wrapper.get('.status').text()).toBe('已保存')
  await wrapper.get('.earlier').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.question').map((q) => q.text())).toEqual(['更早的问题', user.content])
})
