import {
  enableAutoUnmount,
  flushPromises,
  mount,
  RouterLinkStub,
  type VueWrapper,
} from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import KnowledgeBase from '../src/views/KnowledgeBase.vue'
import KnowledgeSearch from '../src/views/KnowledgeSearch.vue'
import { notificationRevision } from '../src/api/activity'
import {
  api,
  ApiError,
  type KnowledgeBase as Library,
  type KnowledgeDocument,
  type Page,
} from '../src/api'

const times = { created_at: '2026-12-01T09:00:00Z', updated_at: '2026-12-01T09:00:00Z' }
const library: Library = {
  id: 'mine',
  name: '入职制度',
  is_public: false,
  is_searchable: true,
  is_owner: true,
  can_manage: true,
  document_count: 1,
  ...times,
}
const shared: Library = { ...library, id: 'shared', is_owner: false, is_public: true, can_manage: false }
const doc: KnowledgeDocument = {
  id: 'document-a',
  file_name: '员工手册.txt',
  file_size: 128,
  knowledge_base_id: library.id,
  processing_status: 'completed',
  processing_error: null,
  chunk_count: 11,
  embedding_model: 'demo',
  ...times,
}
const pending: KnowledgeDocument = { ...doc, processing_status: 'processing', chunk_count: 0 }
const hit = {
  file_name: doc.file_name,
  document_id: doc.id,
  chunk_index: 0,
  score: 0.825,
  content: '仅作者可预览',
}
function page<T>(items: T[], total = items.length, index = 1): Page<T> {
  return { items, page: index, size: 10, total }
}
const catalog = { ...page([library]), is_admin: false, embedding_model: 'demo' }

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.spyOn(api, 'listKnowledgeBases').mockResolvedValue(catalog)
  vi.spyOn(api, 'listDocuments').mockResolvedValue(page([doc]))
  vi.spyOn(api, 'searchKnowledgeBase').mockResolvedValue({ items: [hit] })
  vi.spyOn(api, 'getDocument').mockResolvedValue(doc)
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true
  })
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false
    this.dispatchEvent(new Event('close'))
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

async function view(kbId?: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/knowledge', component: KnowledgeBase }],
  })
  await router.push({ path: '/knowledge', query: { kb_id: kbId } })
  const wrapper = mount(KnowledgeBase, {
    global: { plugins: [router], stubs: { RouterLink: RouterLinkStub } },
  })
  await flushPromises()
  return wrapper
}

test('活动跨页定位目标库，切换待办时清除筛选，失效目标不打开其他库的文档', async () => {
  vi.mocked(api.listKnowledgeBases)
    .mockResolvedValueOnce({ ...catalog, ...page([shared], 11) })
    .mockResolvedValueOnce({ ...catalog, ...page([library], 11, 2) })
  const wrapper = await view(library.id)
  expect(api.listKnowledgeBases).toHaveBeenLastCalledWith(2, 10, '')
  expect(api.listDocuments).toHaveBeenCalledExactlyOnceWith(library.id, 1, 10)
  await wrapper.get('.filter input').setValue('入职')
  await wrapper.vm.$router.push('/knowledge?kb_id=missing')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('已删除或无权访问')
  expect(wrapper.get<HTMLInputElement>('.filter input').element.value).toBe('')
  expect(wrapper.find('.head').exists()).toBe(false)
  expect(api.listDocuments).toHaveBeenCalledOnce()
  vi.mocked(api.listKnowledgeBases).mockResolvedValueOnce({ ...catalog, items: [library, shared] })
  await wrapper.vm.$router.push('/knowledge?kb_id=shared')
  await flushPromises()
  expect(wrapper.find('[role=alert]').exists()).toBe(false)
  expect(wrapper.findAll('.catalog button')[1].attributes('aria-pressed')).toBe('true')
  expect(api.listDocuments).toHaveBeenCalledOnce()
})

test('跳转目标在目录读取中断后可重试', async () => {
  vi.mocked(api.listKnowledgeBases)
    .mockRejectedValueOnce(new Error())
    .mockResolvedValueOnce({ ...catalog, items: [library, shared] })
  const wrapper = await view(shared.id)
  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.catalog button')[1].attributes('aria-pressed')).toBe('true')
  expect(api.listDocuments).not.toHaveBeenCalled()
})

test('切换待办后迟到的目录响应不会加载旧文档', async () => {
  let finish!: (data: typeof catalog) => void
  vi.mocked(api.listKnowledgeBases)
    .mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    .mockResolvedValueOnce({ ...catalog, items: [shared] })
  const wrapper = await view(library.id)
  await wrapper.vm.$router.push('/knowledge?kb_id=shared')
  finish(catalog)
  await flushPromises()
  expect(wrapper.get('.info').text()).toContain('这是其他用户的公开知识库')
  expect(api.listDocuments).not.toHaveBeenCalled()
})
async function choose(wrapper: VueWrapper, files: File[]) {
  const input = wrapper.get('input[type=file]')
  Object.defineProperty(input.element, 'files', { value: files, configurable: true })
  await input.trigger('change')
  await flushPromises()
}
async function ask(wrapper: VueWrapper) {
  const form = wrapper.getComponent(KnowledgeSearch).get('form')
  await form.get('input').setValue(' 入职条件 ')
  await form.trigger('submit')
  await flushPromises()
}

test('目录读取失败可重试；库名筛选、分页和同名库切换使用标识', async () => {
  vi.mocked(api.listKnowledgeBases)
    .mockRejectedValueOnce(new ApiError('ERR', '目录失败'))
    .mockResolvedValueOnce({ ...catalog, ...page([library], 11) })
    .mockResolvedValueOnce({ ...catalog, ...page([shared], 11, 2) })
    .mockResolvedValueOnce({ ...catalog, ...page([]) })
  const wrapper = await view()
  expect(wrapper.get('[role=alert]').text()).toContain('目录失败')
  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain(doc.file_name)
  await wrapper.get('[aria-label="知识库下一页"]').trigger('click')
  await flushPromises()
  expect(api.listKnowledgeBases).toHaveBeenLastCalledWith(2, 10, '')
  expect(wrapper.find('input[type=file]').exists()).toBe(false)
  await wrapper.get('.filter input').setValue(' 办法 ')
  await wrapper.get('.filter').trigger('submit')
  await flushPromises()
  expect(api.listKnowledgeBases).toHaveBeenLastCalledWith(1, 10, '办法')
  await wrapper.get('.empty button').trigger('click')
  await flushPromises()
  expect(api.listKnowledgeBases).toHaveBeenLastCalledWith(1, 10, '')
  expect(wrapper.text()).toContain(doc.file_name)
})

test('新建私有、允许检索的知识库，失败重试保留本次幂等键，成功后选中新库', async () => {
  vi.mocked(api.listKnowledgeBases).mockResolvedValueOnce({ ...catalog, ...page([]) })
  const save = vi
    .spyOn(api, 'saveKnowledgeBase')
    .mockRejectedValueOnce(new ApiError('CONFLICT', '名称重复'))
    .mockResolvedValue(library)
  const wrapper = await view()
  await wrapper.get('.top button').trigger('click')
  const form = wrapper.get('dialog form')
  await form.trigger('submit')
  expect(save).not.toHaveBeenCalled()
  await form.get('#base-name').setValue(' 入职制度 ')
  await form.trigger('submit')
  await flushPromises()
  expect(form.text()).toContain('名称重复')
  await form.trigger('submit')
  await flushPromises()
  expect(save.mock.calls[0][1]).toMatch(/^[\da-f-]{36}$/)
  expect(save).toHaveBeenLastCalledWith(
    { name: '入职制度', is_public: false, is_searchable: true },
    save.mock.calls[0][1],
    undefined,
  )
  expect(wrapper.get('.head h2').text()).toBe(library.name)
  expect(wrapper.text()).toContain('知识库已创建')
})

test('旧角色标记不影响本人新建、检索、管理文档及编辑知识库设置', async () => {
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({ ...catalog, is_admin: true })
  const save = vi.spyOn(api, 'saveKnowledgeBase').mockResolvedValue(library)
  const wrapper = await view()
  expect(wrapper.find('.top button').exists()).toBe(true)
  expect(api.listDocuments).toHaveBeenCalledWith(library.id, 1, 10)
  expect(wrapper.findComponent(KnowledgeSearch).exists()).toBe(true)
  expect(wrapper.findComponent(RouterLinkStub).exists()).toBe(true)
  expect(wrapper.find('input[type=file]').exists()).toBe(true)
  await wrapper.get('[aria-label="编辑知识库"]').trigger('click')
  const form = wrapper.get('dialog form')
  await form.get('#base-name').setValue('入职材料')
  const [visible, searchable] = form.findAll('input[type=checkbox]')
  await visible.setValue(true)
  await searchable.setValue(false)
  await form.trigger('submit')
  await flushPromises()
  expect(save).toHaveBeenCalledWith(
    { name: '入职材料', is_public: true, is_searchable: false },
    expect.any(String),
    library.id,
  )
  expect(wrapper.text()).toContain('知识库设置已保存')
})

test('即使旧接口标为可管理，也不会展示他人的编辑和删除入口', async () => {
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({
    ...catalog,
    is_admin: true,
    items: [{ ...shared, can_manage: true }],
  })
  const wrapper = await view()
  expect(wrapper.text()).toContain('仅检索')
  expect(wrapper.find('.tools button').exists()).toBe(false)
  expect(api.listDocuments).not.toHaveBeenCalled()
  expect(wrapper.findComponent(KnowledgeSearch).exists()).toBe(true)
})

test('公开库仅返回来源，前端也隐藏他人片段；关闭检索后无问题输入框', async () => {
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({
    ...catalog,
    items: [shared, { ...library, is_searchable: false }],
  })
  const wrapper = await view()
  expect(api.listDocuments).not.toHaveBeenCalled()
  expect(wrapper.find('.tools button').exists()).toBe(false)
  expect(wrapper.getComponent(RouterLinkStub).props('to')).toEqual({
    path: '/knowledge/ask',
    query: { kb_id: shared.id },
  })
  expect(wrapper.find('input[type=file]').exists()).toBe(false)
  await ask(wrapper)
  expect(api.searchKnowledgeBase).toHaveBeenCalledWith('shared', '入职条件')
  const results = wrapper.get('.search-results').text()
  expect(results).toContain(doc.id)
  expect(results).toContain('0.8250')
  expect(results).not.toContain(hit.content)
  await wrapper.findAll('.catalog button')[1].trigger('click')
  await flushPromises()
  expect(wrapper.findComponent(RouterLinkStub).exists()).toBe(false)
  expect(wrapper.text()).toContain('已关闭检索')
  expect(wrapper.find('[aria-label="检索问题"]').exists()).toBe(false)
  expect(wrapper.find('.search-results').exists()).toBe(false)
})

test('真实模式提示模型服务和上传范围，检索问题变更后清空旧结果并区分空结果、失败', async () => {
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({
    ...catalog,
    embedding_model: 'text-embedding-v4',
  })
  const wrapper = await view()
  expect(wrapper.get('.privacy').text()).toContain('阿里云百炼')
  expect(wrapper.get('.privacy').text()).toContain('text-embedding-v4')
  expect(wrapper.text()).toContain('重新上传原文件后')
  await ask(wrapper)
  expect(wrapper.get('.search-results').text()).toContain(hit.content)
  await wrapper.get('[aria-label="检索问题"]').setValue(' ')
  expect(wrapper.find('.search-results').exists()).toBe(false)
  vi.mocked(api.searchKnowledgeBase)
    .mockResolvedValueOnce({ items: [] })
    .mockRejectedValueOnce(new ApiError('ERR', '模型失败'))
  await ask(wrapper)
  expect(wrapper.get('.search-results').text()).toContain('未检索到')
  await ask(wrapper)
  expect(wrapper.get('[role=alert]').text()).toContain('模型失败')
})

test('拖入多文件按顺序提交，复用和失败分别展示，50 MiB 以上、空文档、旧格式均在本地拦截', async () => {
  const over = new File(['test'], '超大.md')
  Object.defineProperty(over, 'size', { value: 51 * 1024 * 1024 })
  const upload = vi
    .spyOn(api, 'uploadDocument')
    .mockResolvedValueOnce({ ...doc, reused: false })
    .mockRejectedValueOnce(new ApiError('INVALID', '无可提取文字'))
    .mockResolvedValueOnce({ ...doc, reused: true })
  const wrapper = await view()
  await choose(wrapper, [over, new File([], 'empty.md'), new File(['a'], '旧文档.doc')])
  expect(upload).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('文件超过 50 MiB')
  expect(wrapper.text()).toContain('文件为空')
  expect(wrapper.text()).toContain('请使用 PDF')
  const files = ['a.TXT', '扫描.pdf', 'a.markdown'].map((name) => new File(['demo'], name))
  await wrapper.get('.drop').trigger('drop', { dataTransfer: { files } })
  await flushPromises()
  expect(upload.mock.calls).toEqual(files.map((file) => [library.id, file]))
  expect(wrapper.text()).toContain('无可提取文字')
  expect(wrapper.text()).toContain('已提交 1 份文档，已复用 1 份已有文档')
  expect(wrapper.text()).not.toContain('文件为空')
})

test('上传后轮询直至完成，分块按页预览，解析文本永不作为 HTML 注入', async () => {
  vi.useFakeTimers()
  vi.mocked(api.listDocuments)
    .mockResolvedValueOnce(page([]))
    .mockResolvedValueOnce(page([pending]))
  vi.spyOn(api, 'uploadDocument').mockResolvedValue({ ...pending, reused: false })
  const chunks = vi
    .spyOn(api, 'listChunks')
    .mockResolvedValueOnce(page([{ chunk_index: 0, content: '<img src="example">' }], 11))
    .mockRejectedValueOnce(new ApiError('ERR', '读取失败'))
    .mockResolvedValueOnce(page([{ chunk_index: 10, content: '最后一块' }], 11, 2))
  const wrapper = await view()
  await choose(wrapper, [new File(['test'], 'test.md')])
  expect(wrapper.get('.status').text()).toBe('处理中')
  expect(wrapper.find('.row .actions button:not(.delete)').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(4000)
  expect(api.getDocument).toHaveBeenCalledTimes(1)
  expect(wrapper.get('.status').text()).toBe('已完成')
  await wrapper.get('.row .actions button').trigger('click')
  await flushPromises()
  const preview = wrapper.get('dialog[aria-labelledby="preview-title"]')
  expect(preview.text()).toContain('第 1 块')
  expect(preview.text()).toContain('<img src=')
  expect(preview.find('img').exists()).toBe(false)
  await preview.get('[aria-label="分块下一页"]').trigger('click')
  await flushPromises()
  expect(preview.text()).toContain('读取失败')
  await preview.get('.error button').trigger('click')
  await flushPromises()
  expect(chunks).toHaveBeenLastCalledWith(doc.id, 2, 10)
  expect(preview.text()).toContain('第 11 块')
  await preview.get('[aria-label="关闭预览"]').trigger('click')
  expect(wrapper.find('#preview-title').exists()).toBe(false)
})

test('多份处理中每轮仅刷新当前页；失败可重新上传，状态中断后可手动刷新', async () => {
  vi.useFakeTimers()
  vi.mocked(api.listDocuments)
    .mockResolvedValueOnce(page([pending, { ...pending, id: 'pending2', file_size: 1024 }]))
    .mockResolvedValueOnce(
      page([
        pending,
        {
          ...pending,
          id: 'pending2',
          file_size: 1024 * 1024,
          processing_status: 'failed',
          processing_error: '向量化失败',
        },
      ]),
    )
  vi.mocked(api.getDocument).mockRejectedValueOnce(new ApiError('ERR', '状态同步异常'))
  const wrapper = await view()
  const revision = notificationRevision.value
  await vi.advanceTimersByTimeAsync(2000)
  expect(notificationRevision.value).toBe(revision + 1)
  expect(api.listDocuments).toHaveBeenCalledTimes(2)
  expect(api.getDocument).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('向量化失败')
  expect(wrapper.text()).toContain('重新上传')
  await vi.advanceTimersByTimeAsync(2000)
  expect(wrapper.text()).toContain('状态同步异常')
  await wrapper.get('.drop ~ header button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('已完成')
  expect(wrapper.text()).not.toContain('状态同步异常')
})

test('切换知识库后不继续轮询旧文档，不将迟到的状态混入新库', async () => {
  vi.useFakeTimers()
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({ ...catalog, items: [library, shared] })
  vi.mocked(api.listDocuments).mockResolvedValueOnce(page([pending]))
  let done!: (doc: KnowledgeDocument) => void
  vi.mocked(api.getDocument).mockReturnValueOnce(
    new Promise((resolve) => {
      done = resolve
    }),
  )
  const wrapper = await view()
  await vi.advanceTimersByTimeAsync(2000)
  await wrapper.findAll('.catalog button')[1].trigger('click')
  done(pending)
  await vi.advanceTimersByTimeAsync(6000)
  expect(api.getDocument).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).not.toContain(doc.file_name)
})

test('删除处理中的文档会提示模型请求无法撤回，刷新失败也不再展示旧结果', async () => {
  vi.useFakeTimers()
  vi.mocked(api.listDocuments)
    .mockResolvedValueOnce(page([pending]))
    .mockRejectedValueOnce(new ApiError('NETWORK', '刷新失败'))
  vi.spyOn(api, 'deleteDocument').mockResolvedValue(undefined)
  const wrapper = await view()
  await wrapper.get('[aria-label="删除文档"]').trigger('click')
  await flushPromises()
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('删除无法撤回已提交的模型请求'))
  expect(wrapper.text()).not.toContain(doc.file_name)
  expect(wrapper.get('[role=alert]').text()).toContain('刷新失败')
  await vi.advanceTimersByTimeAsync(4000)
  expect(api.getDocument).not.toHaveBeenCalled()
})

test('取消不删；删文档后回上页并同步计数，删库失败可重试且明确连带删除', async () => {
  vi.mocked(api.listDocuments)
    .mockResolvedValueOnce(page([doc], 11))
    .mockResolvedValueOnce(page([doc], 11, 2))
    .mockResolvedValueOnce(page([], 10, 2))
    .mockResolvedValueOnce(page([doc], 10))
  const removeDoc = vi
    .spyOn(api, 'deleteDocument')
    .mockRejectedValueOnce(new ApiError('ERR', '清理原件失败'))
    .mockResolvedValue(undefined)
  const remove = vi
    .spyOn(api, 'deleteKnowledgeBase')
    .mockRejectedValueOnce(new ApiError('ERR', '有文档正在处理'))
    .mockResolvedValue(undefined)
  const wrapper = await view()
  await wrapper.get('[aria-label="文档下一页"]').trigger('click')
  await flushPromises()
  const del = wrapper.get('[aria-label="删除文档"]')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await del.trigger('click')
  expect(removeDoc).not.toHaveBeenCalled()
  await del.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('清理原件失败')
  await del.trigger('click')
  await flushPromises()
  expect(removeDoc).toHaveBeenCalledWith(doc.id)
  expect(api.listDocuments).toHaveBeenLastCalledWith(library.id, 1, 10)
  expect(wrapper.get('.catalog').text()).toContain('10 份文档')
  const button = wrapper.get('[aria-label="删除知识库"]')
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  await button.trigger('click')
  expect(remove).not.toHaveBeenCalled()
  expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('全部文档、原件、分块和向量'))
  await button.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('有文档正在处理')
  vi.mocked(api.listKnowledgeBases).mockResolvedValue({ ...catalog, ...page([]) })
  await button.trigger('click')
  await flushPromises()
  expect(remove).toHaveBeenCalledWith(library.id)
  expect(wrapper.text()).toContain('知识库已删除')
  expect(wrapper.text()).not.toContain(doc.file_name)
})
