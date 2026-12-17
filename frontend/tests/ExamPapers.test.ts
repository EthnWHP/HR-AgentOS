import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { beforeEach, afterEach, describe, test, expect, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { api, ApiError, type KnowledgeBase, type KnowledgeDocument, type Page } from '../src/api'
import { examApi, type ExamPaper, type ExamQuestion, type PaperDetail } from '../src/api/exams'
import ExamPapers from '../src/views/ExamPapers.vue'
import ExamEditor from '../src/views/ExamEditor.vue'

const times = { created_at: '2026-12-15T08:00:00Z', updated_at: '2026-12-15T08:00:00Z' }
const base: KnowledgeBase = {
  id: 'mine',
  name: '培训',
  document_count: 2,
  is_public: false,
  is_owner: true,
  can_manage: true,
  is_searchable: true,
  ...times,
}
const shared = {
  ...base,
  id: 'shared',
  name: '他人资料',
  is_owner: false,
  is_public: true,
  can_manage: false,
}
const doc: KnowledgeDocument = {
  id: 'handbook',
  file_name: '员工手册.md',
  file_size: 128,
  knowledge_base_id: base.id,
  processing_status: 'completed',
  processing_error: null,
  chunk_count: 3,
  embedding_model: 'demo',
  ...times,
}
const paper: ExamPaper = {
  id: 'e1',
  title: '入职测验',
  subject: '入职培训',
  share_token: 'random-share-token',
  question_count: 7,
  total_score: 70,
  ...times,
}
const questions: ExamQuestion[] = Array.from({ length: 7 }, (_, i) => ({
  question_type: 'single_choice',
  question_text: '第 ' + (i + 1) + ' 道题的内容',
  options: ['培训部门', '行政部门'],
  correct_answer: 'A',
  score: 10,
  explanation: '参考员工手册',
}))
const detail: PaperDetail = {
  ...paper,
  config: {
    question_types: ['single_choice'],
    question_count: 10,
    total_score: 100,
    document_ids: [doc.id],
    extra: '',
  },
  questions: questions.map((q, i) => ({ ...q, id: 'question-' + i })),
}
const generated = {
  questions,
  parsed_count: questions.length,
  failed_blocks: 3,
  material_missing: false,
}
const editing = '/exams/e1/edit'
function page<T>(items: T[], total = items.length, index = 1): Page<T> {
  return { items, total, page: index, size: 10 }
}

const catalog = {
  ...page([base, shared, { ...base, id: 'safety', name: '安全' }]),
  is_admin: false,
  embedding_model: 'demo',
}
const mock = vi.mocked(examApi, true)
enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } })
  vi.spyOn(api, 'listKnowledgeBases').mockResolvedValue(catalog)
  vi.spyOn(api, 'listDocuments').mockResolvedValue(page([doc]))
  vi.spyOn(api, 'getDocument').mockResolvedValue(doc)
  vi.spyOn(examApi, 'papers').mockResolvedValue(page([paper]))
  vi.spyOn(examApi, 'paper').mockImplementation(async () => structuredClone(detail))
  vi.spyOn(examApi, 'remove').mockResolvedValue(undefined)
  vi.spyOn(examApi, 'create').mockResolvedValue(detail)
  vi.spyOn(examApi, 'update').mockResolvedValue(detail)
  vi.spyOn(examApi, 'parse').mockResolvedValue({
    question_types: ['single_choice'],
    question_count: 10,
    total_score: 100,
    empty_fields: [],
  })
  vi.spyOn(examApi, 'generate').mockImplementation(async () => structuredClone(generated))
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function view(path = '/exams/new') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/exams', component: ExamPapers },
      { path: '/exams/new', component: ExamEditor },
      { path: '/exams/:id/edit', component: ExamEditor },
      { path: '/:rest(.*)*', component: { template: '<div />' } },
    ],
  })
  await router.push(path)
  const screen = mount(RouterView, { global: { plugins: [router] } })
  await flushPromises()
  function button(label: string) {
    const match = screen
      .findAll('button')
      .find((b) => b.text() === label || b.attributes('aria-label') === label)
    if (!match) throw new Error('未找到按钮 ' + label)
    return match
  }
  async function click(label: string) {
    await button(label).trigger('click')
    await flushPromises()
  }
  function field(label: string) {
    return screen.get<HTMLInputElement | HTMLTextAreaElement>('[aria-label="' + label + '"]')
  }
  async function configure() {
    await field('试卷名称').setValue(paper.title)
    await field('考试科目').setValue(paper.subject)
    await field('出题需求').setValue('单选题共10题，总分100分')
    await click('解析需求')
  }
  return { screen, router, button, click, field, configure }
}

describe('试卷管理', () => {
  test('列表错误重试、翻页、最后一页空白回退以及搜索清除', async () => {
    mock.papers
      .mockRejectedValueOnce(new ApiError('ERR', '查询失败'))
      .mockResolvedValueOnce(page([paper], 11))
      .mockResolvedValueOnce(page([], 10, 2))
    const { screen, click, field } = await view('/exams')
    expect(screen.get('[role=alert]').text()).toContain('查询失败')
    await click('重新加载')
    await click('试卷下一页')
    expect(mock.papers).toHaveBeenNthCalledWith(3, 2, 10, '')
    expect(mock.papers).toHaveBeenLastCalledWith(1, 10, '')
    mock.papers.mockResolvedValueOnce(page([]))
    await field('搜索试卷').setValue(' 制度 ')
    await screen.get('form').trigger('submit')
    await flushPromises()
    expect(mock.papers).toHaveBeenLastCalledWith(1, 10, '制度')
    expect(screen.text()).toContain('未找到符合条件的试卷')
    await click('清除筛选')
    expect(mock.papers).toHaveBeenLastCalledWith(1, 10, '')
    expect(field('搜索试卷').element.value).toBe('')
    expect(screen.text()).toContain(paper.title)
  })

  test('分享使用公开令牌链接，成绩页按本卷筛选', async () => {
    const { screen, click } = await view('/exams')
    expect(screen.text()).toContain(paper.title)
    expect(screen.find('a[href="' + editing + '"]').exists()).toBe(true)
    expect(screen.find('a[href="/exams/results?exam_id=e1"]').exists()).toBe(true)
    await click('复制链接')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      location.origin + '/exam-share/' + paper.share_token,
    )
  })

  test('浏览器禁用剪贴板时提供手动复制链接，重试成功时才提示已复制', async () => {
    vi.mocked(navigator.clipboard.writeText).mockRejectedValueOnce(new Error('无权限'))
    const manual = vi.spyOn(window, 'prompt').mockReturnValue(null)
    const { screen, click } = await view('/exams')
    await click('复制链接')
    expect(manual).toHaveBeenCalledWith(
      '请手动复制答题链接',
      location.origin + '/exam-share/' + paper.share_token,
    )
    expect(screen.text()).not.toContain('已复制')
    await click('复制链接')
    expect(screen.text()).toContain('已复制')
  })
  test('作者取消删除时不调用接口，失败后保留记录，再次确认成功后刷新', async () => {
    const { screen, click } = await view('/exams')
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('删除试卷')
    expect(mock.remove).not.toHaveBeenCalled()
    mock.remove.mockRejectedValueOnce(new ApiError('DELETE_FAILED', '未删除该试卷'))
    await click('删除试卷')
    expect(screen.get('[role=alert]').text()).toContain('未删除该试卷')
    mock.papers.mockResolvedValueOnce(page([]))
    await click('删除试卷')
    expect(mock.remove).toHaveBeenCalledTimes(2)
    expect(mock.remove).toHaveBeenCalledWith(paper.id)
    expect(mock.papers).toHaveBeenCalledTimes(2)
    expect(screen.find('a[href="' + editing + '"]').exists()).toBe(false)
  })
})

describe('出题材料', () => {
  test('公开库只属于他人时，不请求文档并提示可以不选材料', async () => {
    vi.mocked(api.listKnowledgeBases).mockResolvedValueOnce({ ...catalog, ...page([shared]) })
    const { screen } = await view()
    expect(api.listDocuments).not.toHaveBeenCalled()
    expect(screen.text()).toContain('还没有自己的知识库')
    expect(screen.text()).toContain('未选择材料')
  })

  test('跨页选择达到上限后仍可取消勾选再换文件', async () => {
    const files = Array.from({ length: 10 }, (_, i) => ({ ...doc, id: 'd' + i, file_name: '文件' + i }))
    vi.mocked(api.listDocuments)
      .mockResolvedValueOnce(page(files, 11))
      .mockResolvedValueOnce(page([doc], 11, 2))
    const { screen, click } = await view()
    for (const item of files) await screen.get('input[value=' + item.id + ']').setValue(true)
    expect(screen.text()).toContain('已选 10 /')
    await click('出题材料下一页')
    expect(api.listDocuments).toHaveBeenLastCalledWith(base.id, 2, 10)
    const checkbox = screen.get<HTMLInputElement>('input[value=handbook]')
    expect(checkbox.element.disabled).toBe(true)
    await click('移除 文件0')
    expect(checkbox.element.disabled).toBe(false)
    await checkbox.setValue(true)
    expect(screen.text()).toContain('已选 10 /')
  })

  test('仅展示本人知识库，跨库勾选保留原标识，处理中不能选，移除后生成只发保留的文档', async () => {
    vi.mocked(api.listDocuments)
      .mockResolvedValueOnce(page([doc, { ...doc, id: 'pending', processing_status: 'processing' }]))
      .mockResolvedValueOnce(
        page([{ ...doc, id: 'other', knowledge_base_id: 'safety', file_name: '安全手册.md' }]),
      )
    const { screen, click, configure } = await view()
    expect(screen.text()).not.toContain(shared.name)
    expect(screen.get<HTMLInputElement>('input[value=pending]').element.disabled).toBe(true)
    await screen.get('input[value=handbook]').setValue(true)
    await screen.get('select[aria-label=选择知识库]').setValue('safety')
    await flushPromises()
    expect(api.listDocuments).toHaveBeenLastCalledWith('safety', 1, 10)
    await screen.get('input[value=other]').setValue(true)
    expect(screen.text()).toContain('已选 2 /')
    await click('移除 ' + doc.file_name)
    expect(screen.text()).toContain('已选 1 /')
    await configure()
    await click('生成试卷')
    expect(mock.generate.mock.calls[0][0].document_ids).toEqual(['other'])
    expect(mock.create).not.toHaveBeenCalled()
  })

  test('材料加载失败时可刷新，已有材料失效后可移除', async () => {
    vi.mocked(api.listKnowledgeBases).mockRejectedValueOnce(new ApiError('LOAD', '暂时无法读取材料'))
    vi.mocked(api.getDocument).mockRejectedValueOnce(new ApiError('NOT_FOUND', '原件已删除'))
    vi.mocked(api.listDocuments).mockResolvedValueOnce(page([]))
    const { screen, click } = await view(editing)
    expect(screen.text()).toContain('暂时无法读取材料')
    expect(screen.text()).toContain('材料不可用')
    await click('刷新出题材料')
    expect(screen.text()).not.toContain('暂时无法读取材料')
    expect(screen.text()).toContain('去上传文档')
    await click('移除 材料不可用 · handbook')
    expect(screen.text()).toContain('未选择材料')
  })
})

describe('解析与生成', () => {
  test('自定义数量随选中题型合计，数量或分值不足时不可生成', async () => {
    const { screen, button, click, field } = await view()
    for (const kind of ['single_choice', 'multiple_choice']) {
      await screen.get('input[value=' + kind + ']').setValue(false)
    }
    await field('总题数').setValue('5')
    await screen.get('label.manual input').setValue(true)
    expect(field('判断题数量').element.value).toBe('3')
    expect(field('简答题数量').element.value).toBe('2')
    await field('判断题数量').setValue('0')
    expect(button('生成试卷').attributes('disabled')).toBeDefined()
    await field('判断题数量').setValue('4')
    expect(field('总题数').element.value).toBe('6')
    await field('目标总分').setValue('5')
    expect(field('目标总分').attributes('aria-invalid')).toBe('true')
    await click('生成试卷')
    expect(mock.generate).not.toHaveBeenCalled()
    await field('目标总分').setValue('30')
    await click('生成试卷')
    expect(mock.generate.mock.calls[0][0]).toMatchObject({
      question_types: ['true_false', 'short_answer'],
      question_counts: { true_false: 4, short_answer: 2 },
      question_count: 6,
      total_score: 30,
    })
    await screen.get('label.manual input').setValue(false)
    expect(field('总题数').element.value).toBe('6')
    expect(field('总题数').attributes('readonly')).toBeUndefined()
  })

  test('主动停止生成后清空流式片段、保留原卷，不触发写入或重试', async () => {
    mock.generate.mockImplementationOnce((_config, delta, signal) => {
      delta('未完成的题目')
      return new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('已停止', 'AbortError')))
      })
    })
    const { screen, click } = await view(editing)
    await click('生成试卷')
    expect(screen.text()).toContain('未完成的题目')
    await click('停止生成')
    expect(mock.generate.mock.calls[0][2].aborted).toBe(true)
    expect(screen.text()).toContain('已停止生成')
    expect(screen.text()).not.toContain('未完成的题目')
    expect(screen.text()).toContain(questions[0].question_text)
    expect(mock.generate).toHaveBeenCalledOnce()
    expect(mock.update).not.toHaveBeenCalled()
  })

  test('解析失败不自动重试，重试后的非法题数留空并高亮，可修正后生成', async () => {
    mock.parse
      .mockRejectedValueOnce(new ApiError('PARSE_INCOMPLETE', '解析不完整'))
      .mockResolvedValueOnce({
        question_types: ['single_choice'],
        question_count: null,
        total_score: 100,
        empty_fields: ['question_count'],
      })
    const { screen, click, field, configure } = await view()
    await configure()
    expect(screen.text()).toContain('生成失败')
    expect(mock.parse).toHaveBeenCalledOnce()
    expect(field('试卷名称').element.value).toBe(paper.title)
    await click('重试')
    expect(mock.parse).toHaveBeenCalledTimes(2)
    expect(field('总题数').element.value).toBe('')
    expect(field('总题数').attributes('aria-invalid')).toBe('true')
    expect(field('目标总分').element.value).toBe('100')
    expect(mock.generate).not.toHaveBeenCalled()
    expect(mock.create).not.toHaveBeenCalled()
    await field('总题数').setValue('10')
    await click('生成试卷')
    expect(mock.generate.mock.calls[0][0]).toMatchObject({
      question_types: ['single_choice'],
      question_count: 10,
      total_score: 100,
    })
  })

  test('完整接收生成流后才显示可保存的题目，10 个题块成功 7 个时允许原样保存，失败重试复用幂等键', async () => {
    let finish!: () => void
    mock.generate.mockImplementationOnce(async (_config, delta) => {
      delta('试题生成片段')
      await new Promise<void>((resolve) => {
        finish = resolve
      })
      return structuredClone(generated)
    })
    mock.create.mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络失败'))
    const { screen, router, click, field, configure } = await view()
    await configure()
    await field('出题要求').setValue('只考入职制度')
    await screen.get('input[value=handbook]').setValue(true)
    await click('生成试卷')
    expect(screen.text()).toContain('试题生成片段')
    expect(mock.create).not.toHaveBeenCalled()
    finish()
    await flushPromises()
    expect(screen.text()).toContain(questions[6].question_text)
    expect(screen.text()).toMatch(/成功\s*7\s*题/)
    expect(screen.text()).toMatch(/失败\s*3\s*块/)
    expect(screen.text()).not.toContain('不完整')
    expect(mock.create).not.toHaveBeenCalled()
    await click('保存试卷')
    expect(mock.create).toHaveBeenCalledOnce()
    const [body, key] = mock.create.mock.calls[0]
    expect(body).toMatchObject({
      title: paper.title,
      subject: paper.subject,
      config: { document_ids: [doc.id], question_count: 10, total_score: 100, extra: '只考入职制度' },
      questions,
    })
    expect(body).not.toHaveProperty('duration_minutes')
    expect(body.config).not.toHaveProperty('duration_minutes')
    expect(key).toBeTruthy()
    expect(screen.text()).toContain(questions[6].question_text)
    await click('重试')
    expect(mock.create.mock.calls[1]).toEqual([body, key])
    expect(router.currentRoute.value.path).toBe(editing)
    expect(mock.paper).toHaveBeenCalledWith(paper.id)
    await click('复制链接')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      location.origin + '/exam-share/' + paper.share_token,
    )
  })
  test('未选材料仍提示，断流后保留已有题目，手动重试只更新预览', async () => {
    mock.generate
      .mockRejectedValueOnce(new ApiError('STREAM_INTERRUPTED', '连接中断'))
      .mockResolvedValueOnce({
        ...generated,
        questions: [{ ...questions[0], question_text: '重试后的新问题' }],
        parsed_count: 1,
        failed_blocks: 0,
        material_missing: true,
      })
    const { screen, click } = await view(editing)
    await click('移除 ' + doc.file_name)
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('生成试卷')
    expect(mock.generate).not.toHaveBeenCalled()
    await click('生成试卷')
    expect(screen.text()).toContain('连接中断')
    expect(screen.text()).toContain(questions[0].question_text)
    await click('重试')
    expect(screen.text()).toContain('重试后的新问题')
    expect(screen.text()).toContain('未选择材料')
    expect(mock.update).not.toHaveBeenCalled()
    expect(mock.create).not.toHaveBeenCalled()
  })
})

describe('改卷', () => {
  test('原卷读取失败可重试，未保存的改动经过确认才能离开', async () => {
    mock.paper.mockRejectedValueOnce(new ApiError('ERR', '试卷加载失败'))
    const { screen, router, field, click } = await view(editing)
    expect(screen.get('[role=alert]').text()).toContain('试卷加载失败')
    await click('重新加载')
    expect(field('试卷名称').element.value).toBe(paper.title)
    const navigateAway = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }))
    expect(navigateAway()).toBe(true)
    await field('试卷名称').setValue('未保存的新标题')
    expect(navigateAway()).toBe(false)
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await router.push('/exams')
    expect(router.currentRoute.value.path).toBe(editing)
    expect(field('试卷名称').element.value).toBe('未保存的新标题')
    await router.push('/exams')
    expect(router.currentRoute.value.path).toBe('/exams')
    expect(navigateAway()).toBe(true)
    expect(mock.update).not.toHaveBeenCalled()
  })

  test('保存前校验题干、分值和重复选项，手工判断题和简答题可预览和更新', async () => {
    const { screen, field, click } = await view(editing)
    await click('编辑题目')
    await field('第 1 题题干').setValue(' ')
    await click('保存试卷')
    expect(screen.get('[role=alert]').text()).toContain('缺少题干')
    await field('第 1 题题干').setValue('员工必须参加培训')
    await field('第 1 题分值').setValue('0')
    await click('保存试卷')
    expect(screen.get('[role=alert]').text()).toContain('分值')
    await field('第 1 题分值').setValue('3')
    await field('第 1 题选项 B').setValue(' 培训部门 ')
    await click('保存试卷')
    expect(screen.get('[role=alert]').text()).toContain('重复')
    expect(mock.update).not.toHaveBeenCalled()
    await field('第 1 题题型').setValue('true_false')
    await screen.get('article label select').setValue('正确')
    await field('第 2 题题型').setValue('short_answer')
    const second = screen.get('article[aria-label="第 2 题"]')
    await second.get('label textarea').setValue(' 人事部负责培训。 ')
    await click('预览题目')
    expect(screen.get('article').text()).toContain('正确')
    expect(second.text()).toContain('人事部负责培训。')
    await click('保存试卷')
    expect(mock.update.mock.calls[0][1].questions[0]).toMatchObject({
      question_type: 'true_false',
      score: 3,
      correct_answer: '正确',
      options: [],
    })
    expect(mock.update.mock.calls[0][1].questions[1]).toMatchObject({
      question_type: 'short_answer',
      correct_answer: '人事部负责培训。',
      options: [],
    })
  })

  test('切换题型清空旧答案，移除选项后重新编号，同一份卷确认后才提交更新', async () => {
    const { screen, field, click } = await view(editing)
    expect(field('试卷名称').element.value).toBe(paper.title)
    expect(screen.text()).toContain(questions[0].question_text)
    await click('编辑题目')
    await field('第 1 题题型').setValue('multiple_choice')
    expect(screen.get<HTMLInputElement>('[aria-label="第 1 题正确答案 A"]').element.checked).toBe(false)
    await field('第 1 题题干').setValue('请选择培训材料')
    await click('添加选项')
    await click('添加选项')
    for (const key of ['A', 'B', 'C', 'D']) await field('第 1 题选项 ' + key).setValue('材料' + key)
    for (const key of ['D', 'A', 'C']) await field('第 1 题正确答案 ' + key).setValue(true)
    await field('第 1 题正确答案 C').setValue(false)
    await click('移除选项 B')
    expect(field('第 1 题选项 C').element.value).toBe('材料D')
    expect(screen.get<HTMLInputElement>('[aria-label="第 1 题正确答案 C"]').element.checked).toBe(true)
    await field('第 2 题正确答案 B').setValue(true)
    await field('第 2 题分值').setValue('5')
    await click('添加题目')
    expect(field('第 8 题题干').element.value).toBe('')
    await click('删除第 8 题')
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('保存试卷')
    expect(mock.update).not.toHaveBeenCalled()
    await click('保存试卷')
    expect(mock.create).not.toHaveBeenCalled()
    expect(mock.update).toHaveBeenCalledOnce()
    const [id, body] = mock.update.mock.calls[0]
    expect(id).toBe(paper.id)
    expect(body.questions).toHaveLength(7)
    expect(body.questions[0]).toMatchObject({
      question_type: 'multiple_choice',
      question_text: '请选择培训材料',
      options: ['材料A', '材料C', '材料D'],
      correct_answer: 'AC',
    })
    expect(body.questions[1]).toMatchObject({ score: 5, correct_answer: 'B' })
    expect(body.questions[0]).not.toHaveProperty('id')
  })
})
