import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { api, ApiError, type Criteria, type Job } from '../src/api'
import JobEditor from '../src/views/JobEditor.vue'

vi.mock('../src/api', async (importOriginal) => ({
  ApiError: (await importOriginal<typeof import('../src/api')>()).ApiError,
  api: {
    parse: vi.fn(),
    generateJD: vi.fn(),
    saveJob: vi.fn(),
    getJob: vi.fn(),
    generateCriteria: vi.fn(),
    saveCriteria: vi.fn(),
    getCriteria: vi.fn(),
    getCriteriaById: vi.fn(),
  },
}))

const requests = vi.mocked(api)
const job: Job = {
  id: '0af8261b-e9b1-4288-8db0-a97e6241228b',
  title: '数据分析师',
  location: '上海',
  salary: '20K-30K',
  experience: '3年',
  education: '本科',
  content: '使用 SQL 分析业务数据',
  status: 'draft',
  has_criteria: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}
const detail = `/recruitment/jd/${job.id}`
const criteria: Criteria = {
  id: '199c54ac-3885-41da-847c-dd3e27d1eaa5',
  job_description_id: job.id,
  status: 'active',
  version: 1,
  content: '总分 100 分\n技能 40%\n经验 30%\n学历 15%\n项目 15%',
  stats: { detected_total: 100, detected_dimensions: 4 },
  updated_at: job.updated_at,
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  requests.getJob.mockResolvedValue(job)
  requests.getCriteria.mockResolvedValue(null)
  requests.saveJob.mockResolvedValue(job)
  requests.generateCriteria.mockResolvedValue({ response: criteria.content, stats: criteria.stats! })
  requests.saveCriteria.mockResolvedValue(criteria)
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function openEditor(path = '/recruitment/new') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/recruitment/new', component: JobEditor },
      { path: '/recruitment/jd/:id', component: JobEditor },
      { path: '/recruitment', component: { template: '<div />' } },
    ],
  })
  await router.push(path)
  const page = mount(RouterView, { global: { plugins: [router] } })
  await flushPromises()
  async function click(label: string) {
    const button = page
      .findAll('button')
      .find((b) => b.text() === label || b.attributes('aria-label') === label)
    if (!button) throw new Error(`没有找到按钮「${label}」`)
    await button.trigger('click')
    await flushPromises()
  }
  return { page, router, click }
}

describe('岗位需求与职位描述', () => {
  it('解析失败保留表单，重试后只高亮待补字段', async () => {
    requests.parse
      .mockRejectedValueOnce(new ApiError('PARSE_INCOMPLETE', '解析不完整'))
      .mockResolvedValueOnce({
        job_title: '',
        location: job.location!,
        experience: job.experience!,
        education: job.education!,
        salary: '',
        empty_fields: ['job_title', 'salary'],
      })
    const { page, click } = await openEditor()
    await click('填入示例')
    await page.get('#title').setValue('原岗位')
    await click('解析需求')
    expect(page.get('[role="alert"]').text()).toContain('生成失败')
    expect(page.get<HTMLInputElement>('#title').element.value).toBe('原岗位')
    expect(requests.parse).toHaveBeenCalledTimes(1)
    await click('重试')
    expect(page.get<HTMLInputElement>('#location').element.value).toBe(job.location)
    expect(page.get<HTMLInputElement>('#title').element.value).toBe('')
    expect(page.get('#title').attributes('aria-invalid')).toBe('true')
    expect(page.get('#salary').attributes('aria-invalid')).toBe('true')
    expect(page.get('#location').attributes('aria-invalid')).not.toBe('true')
    expect(requests.saveJob).not.toHaveBeenCalled()
  })

  it('逐段预览，手动提交失败后用原幂等键重试并按标识回读', async () => {
    let finish!: () => void
    requests.generateJD.mockImplementationOnce(async (_, delta) => {
      delta('使用 SQL')
      await new Promise<void>((resolve) => {
        finish = resolve
      })
      return { response: job.content, stats: {} }
    })
    requests.saveJob.mockRejectedValueOnce(new Error('保存失败'))
    const { page, router, click } = await openEditor()
    await page.get('#title').setValue(job.title)
    await click('生成 JD')
    expect(page.text()).toContain('使用 SQL')
    expect(requests.saveJob).not.toHaveBeenCalled()
    finish()
    await flushPromises()
    expect(page.text()).toContain(job.content)
    expect(requests.saveJob).not.toHaveBeenCalled()
    await click('保存 JD')
    expect(page.text()).toContain('未保存')
    await click('重试保存')
    const [first, retry] = requests.saveJob.mock.calls
    expect(first[0]).toMatchObject({ title: job.title, content: job.content })
    expect(first[1]).toBeTruthy()
    expect(retry[1]).toBe(first[1])
    expect(router.currentRoute.value.path).toBe(detail)
    expect(requests.getJob).toHaveBeenCalledWith(job.id)
  })

  it('读取已有岗位及标准，复制原文，编辑后保持同一岗位 ID', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    requests.getCriteria.mockResolvedValue(criteria)
    const { page, click } = await openEditor(detail)
    await click('评分标准')
    expect(page.text()).toContain('技能 40%')
    await click('职位描述')
    await click('复制正文')
    expect(writeText).toHaveBeenCalledWith(job.content)
    await click('编辑')
    const content = '新增职责 <script>unsafe()</script>'
    await page.get('#body').setValue(content)
    await click('预览')
    expect(page.text()).toContain('新增职责')
    expect(page.find('script').exists()).toBe(false)
    requests.saveJob.mockResolvedValue({ ...job, content })
    requests.getJob.mockResolvedValue({ ...job, content })
    await click('保存 JD')
    expect(requests.saveJob).toHaveBeenCalledWith(
      expect.objectContaining({ content }),
      expect.any(String),
      job.id,
    )
    expect(page.text()).toContain('新增职责')
  })

  it('新建时提交结果未知，锁住原稿并复用幂等键，回读不一致时不重复创建', async () => {
    requests.saveJob.mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络失败'))
    requests.getJob.mockResolvedValueOnce({ ...job, content: '其他设备已修改' })
    const { page, click } = await openEditor()
    await page.get('#title').setValue(job.title)
    await page.get('#body').setValue(job.content)
    await click('保存 JD')
    expect(page.text()).toContain('保存结果待确认')
    expect(page.get<HTMLTextAreaElement>('#body').element.disabled).toBe(true)
    await click('重试保存')
    expect(requests.saveJob.mock.calls[0]).toEqual(requests.saveJob.mock.calls[1])
    expect(page.text()).toContain('本次保存不一致')
    await click('重新读取')
    expect(page.text()).toContain('JD 已保存')
    expect(requests.saveJob).toHaveBeenCalledTimes(2)
  })

  it('详情不可读时明确提示，并可重试读取', async () => {
    requests.getJob.mockRejectedValueOnce(new ApiError('NOT_FOUND', '岗位不存在'))
    const { page, click } = await openEditor(detail)
    expect(page.get('[role="alert"]').text()).toContain('岗位不存在')
    expect(page.find('#title').exists()).toBe(false)
    await click('重新读取')
    expect(page.get<HTMLInputElement>('#title').element.value).toBe(job.title)
  })

  it.each([
    ['EMPTY_CONTENT', '未收到正文'],
    ['STREAM_INTERRUPTED', '连接中断'],
  ])('生成异常 %s 保留原始 JD，允许重试', async (code, hint) => {
    requests.generateJD
      .mockRejectedValueOnce(new ApiError(code, hint))
      .mockResolvedValueOnce({ response: '重试后的新正文', stats: {} })
    const { page, click } = await openEditor(detail)
    await click('生成 JD')
    expect(page.get('[role="alert"]').text()).toContain(hint)
    expect(page.text()).toContain(job.content)
    await click('重试')
    expect(page.text()).toContain('重试后的新正文')
    expect(page.text()).toContain('生成正文中未找到「数据分析师」')
    expect(requests.saveJob).not.toHaveBeenCalled()
  })

  it('岗位切换后忽略旧岗位迟到的读取结果', async () => {
    let finish!: (value: Job) => void
    const next = {
      ...job,
      id: '8db6c558-286d-4aa2-ad93-45f213e6108f',
      title: '财务分析师',
      content: '财务分析',
    }
    requests.getJob
      .mockReturnValueOnce(
        new Promise<Job>((resolve) => {
          finish = resolve
        }),
      )
      .mockResolvedValueOnce(next)
    const { page, router } = await openEditor(detail)
    await router.push(`/recruitment/jd/${next.id}`)
    await flushPromises()
    finish(job)
    await flushPromises()
    expect(page.get<HTMLInputElement>('#title').element.value).toBe(next.title)
    expect(page.text()).not.toContain(job.content)
  })
})

describe('评分标准', () => {
  it('智能助手卡片按历史版本读取，保存新版本后刷新显示当前标准', async () => {
    requests.getCriteriaById.mockResolvedValue({ ...criteria, status: 'archived' })
    const { page, router, click } = await openEditor(detail + '?tab=criteria&criteria=' + criteria.id)
    expect(requests.getCriteriaById).toHaveBeenCalledWith(criteria.id)
    expect(page.text()).toContain('历史版本')
    expect(page.text()).toContain('技能 40%')
    await click('编辑')
    const latest = { ...criteria, version: 2, id: 'new', content: criteria.content + '，新标准' }
    requests.saveCriteria.mockResolvedValue(latest)
    requests.getCriteria.mockResolvedValue(latest)
    await page.get('#body').setValue(latest.content)
    await click('保存评分标准')
    expect(router.currentRoute.value.query).toEqual({ tab: 'criteria' })
    expect(page.text()).toContain('已启用 · v2')
  })

  it('评分标准与岗位不匹配时不得显示其他岗位的正文', async () => {
    requests.getCriteriaById.mockResolvedValue({ ...criteria, job_description_id: 'other' })
    const { page } = await openEditor(detail + '?tab=criteria&criteria=' + criteria.id)
    expect(page.text()).toContain('与所选岗位不匹配')
    expect(page.text()).not.toContain('技能 40%')
  })

  it('展示未达标的计数，重新生成成功后等待手动保存', async () => {
    requests.generateCriteria.mockRejectedValueOnce(
      new ApiError('CONTENT_BELOW_THRESHOLD', '标准未达标', {
        detected_total: 80,
        detected_dimensions: 3,
      }),
    )
    const { page, click } = await openEditor(detail)
    await click('评分标准')
    await page.get('#extra').setValue('关注项目实践')
    await click('生成评分标准')
    expect(page.text()).toContain('总分 80')
    expect(page.text()).toContain('3 个维度')
    await click('重试')
    expect(requests.generateCriteria).toHaveBeenLastCalledWith(
      job.content,
      '关注项目实践',
      expect.any(Function),
      expect.any(AbortSignal),
    )
    expect(page.text()).toContain('总分 100')
    expect(page.text()).toContain('4 个维度')
    expect(requests.saveCriteria).not.toHaveBeenCalled()
    expect(requests.saveJob).not.toHaveBeenCalled()
  })

  it('保存标准失败保留正文，重试不重复写 JD，写成功后回读失败只重新读取', async () => {
    const { page, click } = await openEditor(detail)
    await click('评分标准')
    await click('生成评分标准')
    requests.saveCriteria.mockRejectedValueOnce(new Error('提交失败'))
    await click('保存评分标准')
    expect(page.text()).toContain('未保存')
    expect(page.text()).toContain('技能 40%')
    requests.getCriteria.mockRejectedValueOnce(new Error('网络异常')).mockResolvedValueOnce(criteria)
    await click('重试保存')
    const [first, retry] = requests.saveCriteria.mock.calls
    expect(first).toEqual([job.id, criteria.content, expect.any(String)])
    expect(retry).toEqual(first)
    expect(page.text()).toContain('保存结果待确认')
    await click('重新读取')
    expect(requests.getCriteria).toHaveBeenLastCalledWith(job.id)
    expect(page.text()).not.toContain('保存结果待确认')
    expect(requests.saveCriteria).toHaveBeenCalledTimes(2)
    expect(requests.generateCriteria).toHaveBeenCalledTimes(1)
    expect(requests.saveJob).not.toHaveBeenCalled()
  })
})
