import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError, json, request } from '../src/api'
import { statsApi, type Dashboard, type Period, type Ratio } from '../src/api/stats'
import { openIntent, type IntentResult } from '../src/utils/intent'
import Home from '../src/views/Dashboard.vue'

vi.mock('../src/api', async (original) => ({
  ...(await original<typeof import('../src/api')>()),
  json: vi.fn(),
  request: vi.fn(),
}))
vi.mock('../src/utils/intent', () => ({ openIntent: vi.fn() }))
const refresh = vi.fn()
vi.mock('../src/views/Activities.vue', () => ({
  default: { template: '<div>最近活动</div>', setup: () => ({ refresh }) },
}))

const ratio: Ratio = {
  key: 'results',
  label: '考试及格率',
  numerator: 1,
  denominator: 2,
  percent: 50,
  definition: '及格份数 / 答卷数',
}
function report(days: Period = 7): Dashboard {
  const kpi = {
    label: '新增岗位',
    definition: '含草稿',
    current: 2,
    previous: 1,
    total: 3,
    change_pct: 100,
  }
  return {
    scope: 'personal',
    days,
    start_date: '2026-12-09',
    end_date: '2026-12-15',
    previous_start: '2026-12-02',
    previous_end: '2026-12-08',
    as_of: '2026-12-15T16:20:00+08:00',
    metrics: {
      jobs: kpi,
      resumes: { ...kpi, label: '简历评价', current: 1, previous: 2, change_pct: -50 },
      interviews: { ...kpi, current: 0, previous: 0, total: 0, change_pct: null },
      conversations: { ...kpi, current: 1, previous: 1, change_pct: 0 },
    },
    trend: Array.from({ length: days }, (_, i) => ({
      date: new Date(Date.UTC(2026, 11, 16 - days + i)).toISOString().slice(0, 10),
      jobs: i === 0 ? 2 : 0,
      resumes: i === days - 1 ? 1 : 0,
      interviews: 0,
      conversations: i === 2 ? 1 : 0,
    })),
    distribution: { total: 1, bands: [{ key: 'middle', label: '60 至 < 80', count: 1, percent: 100 }] },
    funnel: [{ ...ratio, label: '通过筛选', numerator: 0, denominator: 1, percent: 0 }],
    ratios: [
      ratio,
      { ...ratio, key: 'mail', label: '邮件提交率', numerator: 0, denominator: 0, percent: null },
    ],
    unavailable: [],
  }
}
enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.resetAllMocks()
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
async function visit() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:all(.*)*', component: Home }],
  })
  await router.push('/dashboard')
  const page = mount(Home, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return page
}

test('个人首页显示可复算的 KPI 和首尾日期，键盘与指针都能查逐日数', async () => {
  vi.mocked(json).mockResolvedValue(report())
  const page = await visit()
  expect(json).toHaveBeenCalledWith('/stats/dashboard?days=7')
  for (const t of [
    '个人数据',
    '16:20',
    '+100%',
    '-50%',
    '环比 —',
    '含草稿',
    '60 至 < 80',
    '50%',
    '暂无样本',
    '最近活动',
  ])
    expect(page.text()).toContain(t)
  expect(page.findAll('.spark')).toHaveLength(4)
  expect(page.get('.interviews .spark path').attributes('d')).toContain('M0,100')
  expect(page.findAll('.trend .grid svg')).toHaveLength(2)
  expect(page.get('.grid svg.jobs path').attributes('d')).toContain('M0,0')
  expect(page.get('.grid svg.resumes path').attributes('d')).toContain('100,50V100H0Z')
  expect(page.get('.scores circle').attributes('stroke-dasharray')).toBe('100 0')
  const points = page.findAll('[role=img]')
  expect(points).toHaveLength(7)
  await points[6].trigger('pointerenter')
  expect(page.get('.trend footer').text()).toContain('简历评价 1')
  await points[6].trigger('pointerleave')
  await points[6].trigger('keydown', { key: 'ArrowLeft' })
  expect(document.activeElement).toBe(points[5].element)
  await points[5].trigger('keydown', { key: 'ArrowRight' })
  expect(document.activeElement).toBe(points[6].element)
  await points[6].trigger('keydown', { key: 'ArrowRight' })
  await points[6].trigger('blur')
  await page.get('[data-testid=stats-refresh]').trigger('click')
  expect(refresh).toHaveBeenCalledOnce()
})

test('所有账号均有个人统计、最近活动、导航与快捷入口，快速切换时保留最后一个请求', async () => {
  vi.mocked(json).mockResolvedValueOnce(report())
  const page = await visit()
  expect(page.text()).not.toContain('全局汇总')
  expect(page.get('[data-testid=intent-input]')).toBeTruthy()
  expect(page.findAll('.shortcuts a').map((a) => a.attributes('href'))).toEqual([
    '/recruitment/new',
    '/recruitment/resumes',
    '/recruitment/interviews',
    '/exams/new',
  ])
  expect(page.text()).toContain('最近活动')
  let done!: (r: Dashboard) => void
  vi.mocked(json)
    .mockReturnValueOnce(new Promise<Dashboard>((r) => (done = r)))
    .mockResolvedValueOnce(report(90))
  await page.get('[data-testid=days-30]').trigger('click')
  await page.get('[data-testid=days-90]').trigger('click')
  await flushPromises()
  done(report(30))
  await flushPromises()
  expect(page.findAll('[role=img]')).toHaveLength(90)
  expect(page.findAll('.grid .group span')).toHaveLength(7)
  expect(page.get('.jobs .spark path').attributes('d')).toContain('M0,100')
  expect(json).toHaveBeenLastCalledWith('/stats/dashboard?days=90')
  vi.mocked(json).mockResolvedValueOnce(report(30))
  await page.get('[data-testid=days-30]').trigger('click')
  await flushPromises()
  expect(page.findAll('[role=img]')).toHaveLength(30)
})

test('重叠序列区分显示，空占比不占弧长，评分图例可聚焦和高亮', async () => {
  const data = report()
  data.trend.forEach((day) => {
    day.jobs = day.resumes
  })
  data.funnel = [{ ...ratio, numerator: 3, denominator: 4, percent: 75 }]
  data.distribution = {
    total: 4,
    bands: [
      { key: 'high', label: '高分 · ≥ 80', count: 3, percent: 75 },
      { key: 'middle', label: '中分 · 60 至 < 80', count: 1, percent: 25 },
      { key: 'low', label: '低分 · < 60', count: 0, percent: 0 },
    ],
  }
  vi.mocked(json).mockResolvedValueOnce(data)
  const page = await visit()
  expect(page.get('.trend .grid').classes()).toContain('coincident')
  expect(page.get('.stage b').text()).toBe('3 / 4')
  const bands = page.findAll('.scores li')
  const arcs = page.findAll('.scores circle')
  expect(arcs).toHaveLength(2)
  expect(bands[0].get('small').text()).toBe('≥ 80')
  await bands[0].trigger('pointerenter')
  expect(arcs[1].attributes('opacity')).toBe('0.25')
  await bands[0].trigger('pointerleave')
  expect(arcs[1].attributes('opacity')).toBe('1')
  await bands[1].trigger('focus')
  expect(arcs[0].attributes('opacity')).toBe('0.25')
  await bands[1].trigger('blur')
  await bands[2].trigger('pointerenter')
  expect(arcs[0].attributes('opacity')).toBe('1')
})

test('请求错误可重试，空集不绘制虚假低分，来源故障不显示为零', async () => {
  const empty = report()
  empty.trend.forEach((d) => {
    d.jobs = d.resumes = 0
  })
  empty.distribution = { total: 0, bands: [{ key: 'low', label: '低分', count: 0, percent: null }] }
  empty.funnel = [{ ...ratio, denominator: 0, numerator: 0, percent: null }]
  const failed = report()
  failed.unavailable = ['评分分布', '新增岗位']
  failed.metrics.jobs = failed.funnel = failed.distribution = null
  failed.trend.forEach((d) => {
    d.jobs = null
  })
  failed.ratios = [{ ...ratio, denominator: null, numerator: null, percent: null }]
  vi.mocked(json)
    .mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络故障'))
    .mockResolvedValueOnce(empty)
    .mockResolvedValueOnce(failed)
  const page = await visit()
  expect(page.get('[role=alert]').text()).toContain('网络故障')
  await page.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(page.get('.trend').text()).toContain('暂无新增')
  expect(page.get('.scores').text()).toContain('暂无样本')
  expect(page.get('.scores').text()).not.toContain('100%')
  expect(page.get('.scores circle').attributes('stroke-dasharray')).toBeUndefined()
  await page.get('[data-testid=stats-refresh]').trigger('click')
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain('评分分布、新增岗位')
  expect(page.get('.jobs').text()).toContain('暂不可用')
  expect(page.get('.scores').text()).toContain('暂不可用')
  expect(page.get('.funnel').text()).toContain('暂不可用')
  expect(page.get('.rates').text()).toContain('暂不可用')
  expect(page.find('.grid svg.jobs').exists()).toBe(false)
  expect(page.find('.grid svg.resumes').exists()).toBe(true)
  expect(page.findAll('[role=img]')).toHaveLength(7)
  failed.trend.forEach((d) => {
    d.resumes = 0
  })
  vi.mocked(json).mockResolvedValueOnce({ ...failed })
  await page.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(page.get('.trend').text()).toContain('可用指标本期暂无新增')
  failed.trend.forEach((d) => {
    d.resumes = null
  })
  vi.mocked(json).mockResolvedValueOnce({ ...failed })
  await page.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(page.get('.trend').text()).toContain('招聘趋势暂不可用')
})

test('识别失败保留原文，只有明确点击才向助手传递内容', async () => {
  vi.mocked(json)
    .mockResolvedValueOnce(report())
    .mockResolvedValueOnce({ intent: 'unknown', route: '', params: {}, method: 'fallback' })
  vi.mocked(openIntent).mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  const page = await visit()
  await page.get('form').trigger('submit')
  expect(json).toHaveBeenCalledTimes(1)
  await page.get('input').setValue('  未识别的问题 ')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(json).toHaveBeenLastCalledWith(
    '/intent/route',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ text: '未识别的问题' }) }),
  )
  expect(openIntent).toHaveBeenCalledOnce()
  await page.get('[data-testid=intent-fallback] button').trigger('click')
  expect(openIntent).toHaveBeenLastCalledWith(expect.anything(), {
    intent: 'agent',
    route: '/agent',
    method: 'rule',
    params: { q: '未识别的问题' },
  })
  vi.mocked(json).mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '识别超时'))
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(page.get('[role=status]').text()).toContain('识别超时')
})

test('离开工作台后迟到的意图响应不能把用户拉回业务页', async () => {
  let done!: (r: IntentResult) => void
  vi.mocked(json)
    .mockResolvedValueOnce(report())
    .mockReturnValueOnce(new Promise<IntentResult>((r) => (done = r)))
  const page = await visit()
  await page.get('input').setValue('帮我设计面试方案')
  await page.get('form').trigger('submit')
  page.unmount()
  done({ intent: 'interview_plan', route: '/recruitment/interview-plans', params: {}, method: 'model' })
  await flushPromises()
  expect(openIntent).not.toHaveBeenCalled()
})

test('导出与当前周期一致，清理下载链接，失败不提示成功', async () => {
  vi.mocked(json).mockResolvedValue(report())
  const page = await visit()
  const button = page.findAll('button').find((b) => b.text() === '导出 CSV')!
  vi.mocked(request).mockRejectedValueOnce(new Error('503'))
  await button.trigger('click')
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain('导出失败')
  vi.useFakeTimers()
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:csv'), revokeObjectURL })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  vi.mocked(request)
    .mockResolvedValueOnce(
      new Response('表格', {
        headers: { 'content-disposition': 'attachment; filename="hr-stats-2026-12-09-2026-12-15.csv"' },
      }),
    )
    .mockResolvedValueOnce(new Response('表格'))
  await button.trigger('click')
  await flushPromises()
  expect(request).toHaveBeenCalledWith('/stats/export?days=7')
  await statsApi.download(30)
  expect(request).toHaveBeenLastCalledWith('/stats/export?days=30')
  expect(click).toHaveBeenCalledTimes(2)
  await vi.runAllTimersAsync()
  expect(revokeObjectURL).toHaveBeenCalledTimes(2)
})
