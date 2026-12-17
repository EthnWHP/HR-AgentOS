import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import type { AgentArtifact, AgentMessage } from '../src/api/agent'
import { examApi, type PaperDetail } from '../src/api/exams'
import AgentReply from '../src/views/AgentReply.vue'

const jd: AgentArtifact = { id: 'j1', kind: 'jd', title: '数据分析师' }
const exam: AgentArtifact = {
  id: 'e1',
  kind: 'exam',
  title: '新员工测验',
  stats: { question_count: 4, total_score: 100, failed_blocks: 2, material_missing: true },
}
const paper = { id: 'e1', share_token: 'synthetic' } as PaperDetail
const result = '[data-testid=agent-artifact]'

function show(context: AgentMessage['context'], content = '请查看详情', progress?: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:pathMatch(.*)*', component: AgentReply }],
  })
  return mount(AgentReply, { props: { context, content, progress }, global: { plugins: [router] } })
}

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

test('先展示步骤和原始增量，收齐响应后安全排版，正文和确认提示都不能证明已保存', async () => {
  const content =
    '**核对岗位**\n\n<input autofocus> ![a](https://invalid.test/x) [点击](https://invalid.test) <https://invalid.test>'
  const view = show({ status: 'processing' }, content)
  expect(view.text()).toContain('正在处理')
  expect(view.get('pre').text()).toContain('**核对岗位**')
  await view.setProps({ progress: '解析岗位需求' })
  expect(view.get('[role=status]').text()).toContain('解析岗位需求')
  await view.setProps({ context: { status: 'complete', saved: true } })
  expect(view.get('strong').text()).toBe('核对岗位')
  expect(view.find('a,img,input').exists()).toBe(false)
  expect(view.text()).not.toContain('已保存')
  await view.setProps({ context: { status: 'complete', saved: false, artifacts: [jd] } })
  expect(view.text()).not.toContain('已保存')
})

test('历史只认邮件服务器的提交状态，不依据其他标识或主题推断送达', () => {
  const view = show({
    status: 'complete',
    saved: true,
    artifacts: [
      {
        id: 'mail-1',
        kind: 'email_submission',
        title: '面试邀请',
        stats: { status: 'delivered' },
      },
    ],
  })
  expect(view.get(result).text()).toContain('提交状态待核对')
  expect(view.get(result).attributes('href')).toBeUndefined()
  expect(view.text()).not.toMatch(/已提交|已保存|已送达/)
})

test('以正式标识链接每个产物，已有对应岗位、标准版本、简历评价和面试方案', () => {
  const view = show({
    status: 'complete',
    saved: true,
    artifacts: [
      jd,
      { kind: 'scoring_criteria', id: 'c1', title: '评分表', stats: { job_id: 'j1' } },
      {
        kind: 'resume_evaluation',
        id: 'r2',
        title: '小李',
        stats: { job_description_id: 'j1', total_score: 0 },
      },
      {
        kind: 'interview_plan',
        id: 'p3',
        title: '小李面试方案',
        stats: { resume_evaluation_id: 'r2', question_count: 15 },
      },
      exam,
    ],
  })
  expect(view.text()).toContain('已保存')
  expect(view.findAll(result).map((a) => a.attributes('href'))).toEqual([
    '/recruitment/jd/j1',
    '/recruitment/jd/j1?tab=criteria&criteria=c1',
    '/recruitment/resumes?job=j1&evaluation=r2',
    '/recruitment/interview-plans?evaluation=r2',
    '/exams/e1/edit',
  ])
  expect(view.get('[data-kind=resume_evaluation]').text()).toContain('0 分')
  expect(view.get('[data-kind=exam]').text()).toContain('4 题 · 100 分 · 跳过 2 个无效题块 · 未使用文档')
  expect(view.text()).toContain('15 题')
})

test('空标识、非法路径不生成链接，删掉的资源与缺少关联岗位的标准不误跳到其他条目', () => {
  const view = show({
    status: 'complete',
    saved: true,
    artifacts: [
      { ...jd, id: '' },
      { ...jd, id: '../other' },
      { kind: 'deleted', id: 'd1', title: '已过期试卷' },
      {
        kind: 'scoring_criteria',
        id: 's1',
        title: '无关联标准',
        stats: { job_id: 'https://invalid.test' },
      },
    ],
  })
  expect(view.find('a').exists()).toBe(false)
  expect(view.findAll(result)).toHaveLength(2)
  expect(view.text()).toContain('已删除')
  expect(
    show({
      status: 'complete',
      saved: true,
      artifacts: [{ kind: 'deleted', id: 'd2', title: '旧试卷' }],
    }).text(),
  ).not.toContain('已保存')
})

test('保存标准失败时保留可核对的 JD 链接和错误原因，不提示整轮成功', () => {
  const view = show({
    status: 'partial',
    error: '未能保存评分标准',
    failure_code: 'PARTIAL_SAVE',
    artifacts: [jd],
  })
  expect(view.get('[role=alert]').text()).toContain('未能保存评分标准')
  expect(view.text()).not.toContain('已保存')
  expect(view.get(result).attributes('href')).toBe('/recruitment/jd/j1')
})

test.each([
  ['interrupted', '连接中断'],
  ['partial', '部分结果'],
  ['failed', '请求失败'],
  ['empty', '未收到正文'],
] as const)('没有上游错误说明时给出可读状态 %s', (status, hint) => {
  const view = show({ status }, '')
  expect(view.get('[role=alert]').text()).toContain(hint)
  expect(view.find(result).exists()).toBe(false)
})

test('制度引用可展开到对应来源，保留跨账号边界且不把完成的问答标为业务已保存', async () => {
  const view = show(
    {
      status: 'complete',
      saved: false,
      used_kb: true,
      sources: [
        { file_name: '手册.md', document_id: 'file', chunk_index: 1, score: 0.2, text: '原文' },
        { file_name: '公示.md', document_id: 'other', chunk_index: 3, score: 0.1 },
      ],
    },
    '参见 [1] 和 [2]。',
  )
  expect(view.text()).toContain('已回答')
  expect(view.text()).not.toContain('已保存')
  await view.get('[aria-label="查看来源 2"]').trigger('click')
  expect(view.get<HTMLDetailsElement>('details').element.open).toBe(true)
  expect(view.findAll('.source')[1].text()).toContain('仅显示出处')
  await view.setProps({ context: { status: 'complete', used_kb: false, sources: [] } })
  expect(view.text()).toContain('参考来源 0 条')
})

test('只在点击复制时回读授权试卷，复核标识，链接不写入消息页面', async () => {
  const read = vi.spyOn(examApi, 'paper').mockResolvedValue(paper)
  const writeText = vi.fn()
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  const view = show({ status: 'complete', saved: true, artifacts: [exam] })
  expect(read).not.toHaveBeenCalled()
  await view.get('button').trigger('click')
  await flushPromises()
  expect(read).toHaveBeenCalledWith('e1')
  expect(writeText).toHaveBeenCalledWith(location.origin + '/exam-share/synthetic')
  expect(view.html()).not.toContain('synthetic')
  expect(view.text()).toContain('链接已复制')
  read.mockResolvedValueOnce({ ...paper, id: 'other' })
  await view.get('button').trigger('click')
  await flushPromises()
  expect(view.get('[role=alert]').text()).toContain('暂时无法复制')
  expect(writeText).toHaveBeenCalledOnce()
})

test('剪贴板权限受限时提供手动复制，切换页面后不再打开对话框', async () => {
  const read = vi.spyOn(examApi, 'paper').mockResolvedValue(paper)
  const prompt = vi.spyOn(window, 'prompt').mockReturnValue(null)
  vi.stubGlobal('navigator', {})
  const view = show({ status: 'complete', saved: true, artifacts: [exam] })
  await view.get('button').trigger('click')
  await flushPromises()
  expect(prompt).toHaveBeenCalledWith('请手动复制答题链接', location.origin + '/exam-share/synthetic')
  let finish: (paper: PaperDetail) => void
  read.mockReturnValueOnce(
    new Promise<PaperDetail>((resolve) => {
      finish = resolve
    }),
  )
  await view.get('button').trigger('click')
  expect(view.get<HTMLButtonElement>('button').element.disabled).toBe(true)
  view.unmount()
  finish!(paper)
  await flushPromises()
  expect(prompt).toHaveBeenCalledOnce()
})

test('连续点击复制仅取卷一次，剪贴板晚到的拒绝不会在其他会话展示链接', async () => {
  const read = vi.spyOn(examApi, 'paper').mockResolvedValue(paper)
  const prompt = vi.spyOn(window, 'prompt').mockReturnValue(null)
  let deny: () => void
  const writing = new Promise<void>((_, reject) => {
    deny = reject
  })
  vi.stubGlobal('navigator', { clipboard: { writeText: () => writing } })
  const view = show({ status: 'complete', saved: true, artifacts: [exam] })
  const button = view.get('button')
  await Promise.all([button.trigger('click'), button.trigger('click')])
  await flushPromises()
  expect(read).toHaveBeenCalledOnce()
  view.unmount()
  deny!()
  await flushPromises()
  expect(prompt).not.toHaveBeenCalled()
})
