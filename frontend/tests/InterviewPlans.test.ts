import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { api, ApiError, type Evaluation, type InterviewPlan } from '../src/api'
import InterviewPlans from '../src/views/InterviewPlans.vue'

vi.mock('../src/api', async (importOriginal) => ({
  ApiError: (await importOriginal<typeof import('../src/api')>()).ApiError,
  api: {
    listEvaluations: vi.fn(),
    getEvaluation: vi.fn(),
    getPlanFor: vi.fn(),
    generatePlan: vi.fn(),
    savePlan: vi.fn(),
    deletePlan: vi.fn(),
  },
}))

const requests = vi.mocked(api)
const sample: Evaluation = {
  id: 'd0ead305-9fc4-428e-8e89-824028827f68',
  status: 'interview',
  candidate_name: '陈小雨',
  candidate_position: '数据分析师',
  job_title: '数据分析师',
  job_description_id: '21a02a68-54a1-4964-a6da-a5d684022038',
  criteria_id: '74790709-085a-4d07-ac81-28907bfbc45d',
  criteria_version: 2,
  total_score: 86,
  model_score: 86,
  mode: 'live',
  filename: '数据分析简历.txt',
  work_years: 3,
  education: '本科',
  school: '示例大学',
  jd_content: '负责指标体系建设',
  criteria_content: '技能 40 分，工作经验 30 分，教育 15 分，项目 15 分',
  metrics: [{ name: '项目经验', score: 30, max: 40, reason: '实施过跨部门取数项目' }],
  resume_text: '主导销售指标口径统一',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}
const other: Evaluation = {
  ...sample,
  id: 'b4b708b1-76e0-435c-8ea6-6d87b861ef05',
  candidate_name: '张明',
  resume_text: '搭建实时数据仓库',
}
const questions = Array.from({ length: 15 }, (_, i) => i + 1 + '. 如何排查指标异常？').join('\n')
const plan: InterviewPlan = {
  id: '659a8314-3ad4-4bf2-9899-c9d69e77277c',
  resume_evaluation_id: sample.id,
  content: '# 数据分析面试提纲\n\n' + questions,
  question_count: 15,
  created_at: sample.created_at,
  updated_at: sample.updated_at,
}
const generated = { response: plan.content, stats: { question_count: 15 } }
const path = '/recruitment/interview-plans'
const detail = path + '?evaluation=' + sample.id
const candidates = [sample, other]

// 手动控制响应顺序，不依赖定时器或真实模型。
function deferred<T = void>() {
  let finish!: (value: T) => void
  const response = new Promise<T>((resolve) => {
    finish = resolve
  })
  return { response, finish }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  requests.listEvaluations.mockResolvedValue({ items: candidates, page: 1, total: 2, size: 10 })
  requests.getEvaluation.mockImplementation(async (id) => candidates.find((item) => item.id === id)!)
  requests.generatePlan.mockResolvedValue(generated)
  requests.getPlanFor.mockResolvedValue(null)
  requests.savePlan.mockImplementation(async (evaluationId, content) => {
    const saved = { ...plan, resume_evaluation_id: evaluationId, content }
    requests.getPlanFor.mockResolvedValue(saved)
    return saved
  })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function open(url = detail) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path, component: InterviewPlans },
      { path: '/recruitment/resumes', component: { template: '<div />' } },
      { path: '/recruitment/interviews', component: { template: '<div />' } },
    ],
  })
  await router.push(url)
  const page = mount(RouterView, { global: { plugins: [router] } })
  await flushPromises()
  async function click(label: string) {
    const button = page
      .findAll('button')
      .find((b) => b.text() === label || b.attributes('aria-label') === label)
    if (!button) throw new Error('找不到按钮「' + label + '」')
    await button.trigger('click')
    await flushPromises()
  }
  return { page, router, click }
}

describe('面试人选和评价', () => {
  it('从当前方案进入排期，传递对应的简历评价标识', async () => {
    requests.getPlanFor.mockResolvedValue(plan)
    const { router, click } = await open()
    await click('安排面试')
    expect(router.currentRoute.value.fullPath).toBe('/recruitment/interviews?evaluation=' + sample.id)
  })

  it('只取面试中的候选人，默认选中第一人，按评价 ID 切换详情', async () => {
    const { page, router, click } = await open(path)
    expect(requests.listEvaluations).toHaveBeenCalledWith(
      expect.objectContaining({ status: 'interview', page: 1 }),
    )
    expect(router.currentRoute.value.query.evaluation).toBe(sample.id)
    expect(page.text()).toContain(sample.resume_text)
    await click('评分明细')
    expect(page.text()).toContain('项目经验')
    expect(page.text()).toContain('实施过跨部门取数项目')
    expect(page.text()).toContain('86')
    await click('简历原文')
    await page.findAll('.person')[1].trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.evaluation).toBe(other.id)
    expect(page.text()).toContain(other.resume_text)
    expect(requests.getPlanFor).toHaveBeenLastCalledWith(other.id)
  })

  it('切换候选人后丢弃旧方案延迟返回的正文', async () => {
    const first = deferred<InterviewPlan>()
    requests.getPlanFor.mockReturnValueOnce(first.response)
    const { page, router } = await open()
    await router.push(path + '?evaluation=' + other.id)
    await flushPromises()
    first.finish(plan)
    await flushPromises()
    expect(page.text()).toContain(other.resume_text)
    expect(page.text()).not.toContain('数据分析面试提纲')
  })

  it('按地址打开已被拒绝的候选人时提示重新分流，不展示该人的方案', async () => {
    requests.getEvaluation.mockResolvedValueOnce({ ...sample, status: 'rejected' })
    requests.getPlanFor.mockResolvedValue(plan)
    const { page } = await open()
    expect(page.get('[role="alert"]').text()).toContain('标为面试')
    expect(page.text()).not.toContain('数据分析面试提纲')
    expect(page.text()).not.toContain('生成面试方案')
  })

  it('名单读取失败可重试，搜索与分页请求均保留面试状态', async () => {
    requests.listEvaluations
      .mockRejectedValueOnce(new ApiError('LOAD_FAILED', '暂无连接'))
      .mockResolvedValueOnce({ items: candidates, page: 1, total: 25, size: 8 })
      .mockResolvedValueOnce({ items: [other], page: 2, total: 25, size: 8 })
    const { page, click } = await open(path)
    expect(page.get('[role="alert"]').text()).toContain('暂无连接')
    await click('重试')
    await click('下一页')
    expect(requests.listEvaluations).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 2, status: 'interview' }),
    )
    requests.listEvaluations.mockResolvedValueOnce({ items: [], total: 0, page: 1, size: 8 })
    await page.get('input[type="search"]').setValue(' 研究员 ')
    await page.get('form[role="search"]').trigger('submit')
    await flushPromises()
    expect(requests.listEvaluations).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 1, status: 'interview', search: '研究员' }),
    )
    await click('清除筛选')
    expect(page.findAll('.person')).toHaveLength(2)
  })
})

describe('面试方案的生成和保存', () => {
  it('流式预览只展示增量，完整结束才自动保存并按评价回读', async () => {
    const stream = deferred()
    requests.generatePlan.mockImplementationOnce(async (_, delta) => {
      delta('正在设计考点')
      await stream.response
      return generated
    })
    const { page, click } = await open()
    await click('生成面试方案')
    expect(page.text()).toContain('正在设计考点')
    expect(requests.savePlan).not.toHaveBeenCalled()
    stream.finish()
    await flushPromises()
    expect(requests.savePlan).toHaveBeenCalledWith(sample.id, plan.content, expect.any(String))
    expect(requests.getPlanFor).toHaveBeenCalledTimes(2)
    expect(requests.getPlanFor).toHaveBeenLastCalledWith(sample.id)
    expect(page.text()).toContain('数据分析面试提纲')
    expect(page.text()).toContain('已保存')
  })

  it('停止生成后忽略迟到的成功终态，不写方案', async () => {
    const stream = deferred()
    requests.generatePlan.mockImplementationOnce(async () => {
      await stream.response
      return generated
    })
    const { page, click } = await open()
    await click('生成面试方案')
    await click('停止生成')
    expect(requests.generatePlan.mock.calls[0][2].aborted).toBe(true)
    stream.finish()
    await flushPromises()
    expect(requests.savePlan).not.toHaveBeenCalled()
    expect(page.text()).not.toContain('数据分析面试提纲')
  })

  it('切换候选人中止旧流，旧流即使返回也不会自动写入', async () => {
    const stream = deferred<typeof generated>()
    requests.generatePlan.mockReturnValueOnce(stream.response)
    const { page, click } = await open()
    await click('生成面试方案')
    await page.findAll('.person')[1].trigger('click')
    await flushPromises()
    expect(requests.generatePlan.mock.calls[0][2].aborted).toBe(true)
    stream.finish(generated)
    await flushPromises()
    expect(requests.savePlan).not.toHaveBeenCalled()
    expect(page.text()).toContain(other.resume_text)
  })

  it.each([undefined, 14])('正常结束但未通过题数校验（%s）不写入', async (count) => {
    requests.generatePlan.mockResolvedValueOnce({
      response: '面试方案',
      stats: { question_count: count },
    })
    const { page, click } = await open()
    await click('生成面试方案')
    expect(page.get('[role="alert"]').text()).toContain('生成失败')
    expect(requests.savePlan).not.toHaveBeenCalled()
  })

  it('题目不足时展示计数，保留此前方案，重生成成功后覆盖同一评价', async () => {
    requests.getPlanFor.mockResolvedValue({ ...plan, content: '原面试提纲\n' + questions })
    requests.generatePlan.mockRejectedValueOnce(
      new ApiError('CONTENT_BELOW_THRESHOLD', '题目不足', { question_count: 14 }),
    )
    const { page, click } = await open()
    await click('重新生成')
    expect(page.get('[role="alert"]').text()).toContain('14 道')
    expect(page.text()).toContain('原面试提纲')
    expect(requests.savePlan).not.toHaveBeenCalled()
    await click('重新生成')
    expect(page.text()).toContain('数据分析面试提纲')
    expect(requests.savePlan).toHaveBeenCalledWith(sample.id, plan.content, expect.any(String))
  })

  it('自动保存失败保留正文，重试复用原幂等键且不重新调用模型', async () => {
    requests.savePlan.mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '连接失败'))
    const { page, click } = await open()
    await click('生成面试方案')
    expect(page.text()).toContain('数据分析面试提纲')
    expect(page.text()).toContain('未保存')
    await click('重试保存')
    expect(requests.savePlan).toHaveBeenCalledTimes(2)
    expect(requests.savePlan.mock.calls[1]).toEqual(requests.savePlan.mock.calls[0])
    expect(requests.generatePlan).toHaveBeenCalledOnce()
    expect(page.text()).toContain('已保存')
  })

  it('保存成功后回读不一致，重新读取不重复写入', async () => {
    requests.getPlanFor
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({ ...plan, content: '其他正文' })
    const { page, click } = await open()
    await click('生成面试方案')
    expect(page.get('[role="alert"]').text()).toContain('回读')
    await click('重新读取')
    expect(requests.savePlan).toHaveBeenCalledOnce()
    expect(page.text()).toContain('已保存')
    expect(page.text()).toContain('数据分析面试提纲')
  })

  it('保存响应的评价 ID 不符时不得用别人的方案替换本次草稿', async () => {
    requests.savePlan.mockResolvedValueOnce({
      ...plan,
      resume_evaluation_id: other.id,
      content: '其他人的方案',
    })
    const { page, click } = await open()
    await click('生成面试方案')
    expect(page.get('[role="alert"]').text()).toContain('不一致')
    expect(page.text()).toContain('数据分析面试提纲')
    expect(page.text()).not.toContain('其他人的方案')
    expect(requests.getPlanFor).toHaveBeenCalledOnce()
  })

  it('复制方案原文，取消编辑后恢复，未保存修改需确认离开，再编辑可保存', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    requests.getPlanFor.mockResolvedValue(plan)
    const { page, router, click } = await open()
    await click('复制')
    expect(writeText).toHaveBeenCalledWith(plan.content)
    await click('编辑方案')
    await page.get('#plan-body').setValue('')
    expect(page.find('#plan-body').exists()).toBe(true)
    await click('取消编辑')
    expect(page.text()).toContain('数据分析面试提纲')
    await click('编辑方案')
    const edited = '复盘关键项目\n' + questions
    await page.get('#plan-body').setValue(edited)
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await router.push('/recruitment/resumes')
    expect(router.currentRoute.value.path).toBe(path)
    await click('保存修改')
    expect(requests.savePlan).toHaveBeenCalledWith(sample.id, edited, expect.any(String))
    expect(page.text()).toContain('复盘关键项目')
  })

  it('可下载 TXT 及 Markdown，下载后释放临时地址', async () => {
    requests.getPlanFor.mockResolvedValue(plan)
    const links: string[] = []
    const revoke = vi.fn()
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      links.push(this.download)
    })
    const { page, click } = await open()
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:plan', revokeObjectURL: revoke })
    await page.get('.export summary').trigger('click')
    await click('纯文本 (.txt)')
    await page.get('.export summary').trigger('click')
    await click('Markdown (.md)')
    expect(links).toEqual([expect.stringMatching(/\.txt$/), expect.stringMatching(/\.md$/)])
    expect(revoke).toHaveBeenCalledTimes(2)
  })

  it('取消删除保留原方案，确认后删除当前方案', async () => {
    requests.getPlanFor.mockResolvedValue(plan)
    const { page, click } = await open()
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('删除方案')
    expect(requests.deletePlan).not.toHaveBeenCalled()
    await click('删除方案')
    expect(requests.deletePlan).toHaveBeenCalledWith(plan.id)
    expect(page.text()).not.toContain('数据分析面试提纲')
  })
})
