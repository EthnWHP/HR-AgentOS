import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError, type Interview, type InterviewEvaluation } from '../src/api'
import InterviewReport from '../src/views/InterviewReport.vue'

const evaluation: InterviewEvaluation = {
  total_score: 75,
  mode: 'live',
  rule_version: 'v1.1',
  prompt_version: 'interview-v1',
  recommendation: '待定',
  confidence: '中',
  score_basis: '问答一致性 35%、事实信息量 35%、逻辑条理性 15%、表达组织能力 15%',
  dimensions: ['问答一致性', '事实信息量', '逻辑条理性', '表达组织能力'].map((name, i) => ({
    name,
    score: 3,
    max: 4,
    status: 'scored',
    reason: i < 2 ? '按 3 组回答计算。' : '有具体例子。',
    evidence: i === 2 ? '先核对口径，再拆解指标。' : null,
    derived: i < 2,
  })),
  qa_pairs: [
    {
      question: '如何定义留存？',
      answer: '按月统计 <script>示例</script>。',
      answer_speaker: '陈一',
      question_turns: [1],
      answer_turns: [2, 3],
      verdict: '切题',
      substance: 'action',
      followup: 'deep',
      note: '按月统计，有具体行动。',
    },
    {
      question: '同比变化？',
      answer: '提升 10%。',
      verdict: '部分切题',
      substance: 'data',
      followup: 'surface',
      note: '基期不明',
    },
    {
      question: '如何验证？',
      answer: '重新计算。',
      verdict: '切题',
      substance: 'action',
      followup: 'none',
      note: '',
    },
  ],
  summary: '对业务有一定理解。',
  strengths: ['有数据分析实践'],
  risks: ['需确认统计时间范围'],
  risk_signals: [{ type: '数据口径', detail: '基期不明', quote: '提升 10%。' }],
  notes: [],
  insufficient: false,
  execution: {
    question_count: 3,
    followup_count: 2,
    deep_count: 1,
    followup_rate: 0.67,
    depth_score: 2,
    depth_level: '一般',
    sufficient: true,
    note: '',
  },
}
const revised: InterviewEvaluation = {
  ...evaluation,
  total_score: 83.8,
  recommendation: '推荐',
  dimensions: evaluation.dimensions.map((d, i) =>
    i === 0 ? { ...d, manual: true, ai_score: 3, score: 4 } : d,
  ),
  manual_override: {
    count: 1,
    original_total_score: 75,
    history: [
      {
        operator: '陈老师',
        at: '2026-01-01T12:00:00Z',
        note: '逐字稿已确认',
        changes: [{ name: '问答一致性', ai_score: 3, before_score: 3, manual_score: 4 }],
        total_before: 75,
        total_after: 83.8,
        recommendation: { from: '待定', to: '推荐' },
      },
    ],
  },
}

function record(report: InterviewEvaluation | null = evaluation, id = 'interview-1'): Interview {
  return {
    id,
    candidate_name: '陈一',
    job_title: '分析师',
    job_source: 'jd',
    resume_evaluation_id: 'e1',
    start_at: '2026-01-01T10:00:00Z',
    end_at: '2026-01-01T11:00:00Z',
    created_at: '2025-12-29T11:00:00Z',
    updated_at: '2026-01-01T11:00:00Z',
    analysis_status: 'completed',
    schedule_status: 'scheduled',
    analysis_error: null,
    analysis_started_at: null,
    plan_id: null,
    plan_content: null,
    transcript: null,
    filename: null,
    analysis_history: [],
    evaluation: report,
  }
}

function render(report: InterviewEvaluation | null = evaluation) {
  return mount(InterviewReport, { props: { interview: record(report) } })
}

const edit = '.overview button'
const consistency = '[aria-label="问答一致性修订分数"]'
const decision = '[aria-label="推荐结论"]'

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.spyOn(api, 'reviewInterview').mockResolvedValue(revised)
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
})
afterEach(() => {
  vi.restoreAllMocks()
})

describe('面试报告', () => {
  it('展示规则、证据、逐题判定和面试官追问深度，逐字稿只按文本显示', () => {
    const page = render()
    expect(page.get('.total-score').text()).toBe('75')
    expect(page.get('.overview').text()).toContain('模型置信度 中 · 规则 v1.1')
    expect(page.get('.basis').text()).toContain('问答一致性 35%')
    const rows = page.findAll('.dimension')
    expect(rows).toHaveLength(4)
    expect(rows[0].text()).toContain('问答推导')
    expect(rows[2].text()).toContain('模型评价')
    expect(rows[2].get('blockquote').text()).toContain('核对口径')
    expect(page.get('.findings').text()).toContain('需确认统计时间范围')
    expect(page.get('.risk blockquote').text()).toBe('提升 10%。')
    const pairs = page.findAll('.qa-pair')
    expect(pairs).toHaveLength(3)
    expect(pairs[0].get('summary').text()).toContain('如何定义留存？')
    expect(pairs[0].get('.answer').text()).toContain('第 1 轮提问')
    expect(pairs[0].get('.answer').text()).toMatch(/陈一\s+· 第 2、3 轮/)
    expect(pairs[0].text()).toContain('<script>示例</script>')
    expect(page.find('script').exists()).toBe(false)
    expect(pairs[0].text()).toContain('深入追问')
    expect(pairs[1].get('.flagged').text()).toBe('部分切题')
    expect(pairs[1].text()).toContain('数据佐证')
    expect(page.get('.execution').text()).toContain('不计入候选人总分')
  })

  it('无评价时不显示，整体证据不足时不显示总分且不允许修订', async () => {
    const page = render(null)
    expect(page.find('.interview-report').exists()).toBe(false)
    await page.setProps({
      interview: record({
        ...evaluation,
        insufficient: true,
        mode: 'demo',
        total_score: null,
        notes: ['逐字稿不足 800 字'],
        qa_pairs: [
          { question: '下一步？', answer: '', verdict: '未作答', substance: '', followup: '', note: '' },
        ],
        execution: {
          ...evaluation.execution,
          followup_count: 0,
          depth_score: null,
          depth_level: '未知',
          sufficient: false,
          note: '可判断的问答不足 3 组。',
        },
      }),
    })
    expect(page.find('.total-score').exists()).toBe(false)
    expect(page.text()).toContain('离线示例')
    expect(page.text()).toContain('逐字稿不足 800 字')
    expect(page.get('.answer').text()).toContain('未作答')
    expect(page.get('.execution').text()).toContain('可判断的问答不足 3 组')
    expect(page.get('.execution').text()).not.toContain('追问 0 组')
    expect(page.get(edit).attributes('disabled')).toBeDefined()
    await page.get('form').trigger('submit')
    expect(api.reviewInterview).not.toHaveBeenCalled()
  })

  it('将未评分项补评为 0 分时仅提交补评分数', async () => {
    const page = render({
      ...evaluation,
      dimensions: evaluation.dimensions.map((d, i) =>
        i === 0 ? { ...d, score: 0, status: 'insufficient' } : d,
      ),
    })
    expect(page.findAll('.dimension')[0].text()).toContain('未评分')
    expect(page.findAll('.dimension')[0].text()).not.toContain('0 / 4')
    await page.get(edit).trigger('click')
    await page.get(consistency).setValue('0')
    await page.get('textarea').setValue('核对原文后没有正面回答')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(api.reviewInterview).toHaveBeenCalledWith('interview-1', {
      dimensions: [{ name: '问答一致性', score: 0 }],
      note: '核对原文后没有正面回答',
    })
  })
})

describe('人工复核', () => {
  it('多次复核后按时间倒序展示，保留原始分与原依据，不改变接口返回顺序', () => {
    const report = structuredClone(revised)
    const manual = report.manual_override!
    manual.history.push({
      operator: '孙老师',
      at: '2026-01-01T15:30:00Z',
      note: '二次核对，第三题只回答了部分口径',
      changes: [{ name: '问答一致性', ai_score: 3, before_score: 4, manual_score: 3 }],
      total_before: 83.8,
      total_after: 75,
    })
    manual.count = 2
    report.total_score = 75
    report.dimensions[0].score = 3
    const page = render(report)
    expect(page.get('.manual-history summary').text()).toContain('二次核对')
    expect(page.get('.dimension').text()).toContain('原评分依据')
    expect(page.get('.dimension').text()).toContain('人工 · AI 原分 3')
    const revisions = page.findAll('.revision')
    expect(revisions[0].text()).toContain('问答一致性 4 → 3')
    expect(revisions[1].text()).toContain('问答一致性 3 → 4')
    expect(manual.history[0].operator).toBe('陈老师')
  })

  it('不提交无改动或空原因，保存后呈现服务端重算总分和原始分', async () => {
    const page = render()
    await page.get(edit).trigger('click')
    expect(page.get('dialog').element.open).toBe(true)
    await page.get('form').trigger('submit')
    expect(page.get('[role=alert]').text()).toContain('至少一项')
    await page.get(consistency).setValue('4')
    await page.get(decision).setValue('推荐')
    await page.get('textarea').setValue('  ')
    await page.get('form').trigger('submit')
    expect(page.get('[role=alert]').text()).toContain('修订原因')
    expect(api.reviewInterview).not.toHaveBeenCalled()
    expect(page.get('textarea').attributes('maxlength')).toBe('500')
    await page.get('textarea').setValue('  逐字稿已确认  ')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(api.reviewInterview).toHaveBeenCalledWith('interview-1', {
      dimensions: [{ name: '问答一致性', score: 4 }],
      recommendation: '推荐',
      note: '逐字稿已确认',
    })
    expect(page.emitted('saved')).toEqual([[revised]])
    expect(page.get('dialog').element.open).toBe(false)
    expect(page.get('[role=status]').text()).toContain('83.8')
    expect(evaluation.dimensions[0].score).toBe(3)
    await page.setProps({ interview: record(revised) })
    expect(page.get('.total-score').text()).toBe('83.8')
    expect(page.get('.dimension').text()).toContain('人工 · AI 原分 3')
    const history = page.get('.manual-history')
    expect(history.text()).toContain('AI 原总分 75')
    expect(history.get('.revision').text()).toContain('陈老师')
    expect(history.get('.revision').text()).toContain('问答一致性 3 → 4')
    expect(history.get('.revision').text()).toContain('待定 → 推荐')
    expect(history.get('.revision').text()).toContain('逐字稿已确认')
  })

  it('允许从最近一次人工修订值改回 AI 原分，取消会放弃草稿', async () => {
    const page = render(revised)
    await page.get(edit).trigger('click')
    expect(page.get<HTMLSelectElement>(consistency).element.value).toBe('4')
    expect(page.get('.grade-row').text()).toContain('AI 原分 3 · 当前 4')
    await page.get(consistency).setValue('2')
    await page.get('textarea').setValue('草稿')
    await page.get('footer button[type=button]').trigger('click')
    expect(page.get('dialog').element.open).toBe(false)
    await page.get(edit).trigger('click')
    expect(page.get('textarea').element.value).toBe('')
    expect(page.get<HTMLSelectElement>(consistency).element.value).toBe('4')
    await page.get(consistency).setValue('3')
    await page.get('textarea').setValue('第二轮复核')
    await page.get('form').trigger('submit')
    expect(api.reviewInterview).toHaveBeenCalledWith('interview-1', {
      dimensions: [{ name: '问答一致性', score: 3 }],
      note: '第二轮复核',
    })
  })

  it('仅调整推荐结论也可保存，接口失败保留草稿重试', async () => {
    vi.mocked(api.reviewInterview)
      .mockRejectedValueOnce(new ApiError('CONFLICT', '请先刷新面试记录'))
      .mockRejectedValueOnce(new Error('private'))
    const page = render()
    await page.get(edit).trigger('click')
    await page.get(decision).setValue('推荐')
    await page.get('textarea').setValue('已核对口径')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(page.get('[role=alert]').text()).toBe('请先刷新面试记录')
    expect(page.get('dialog').element.open).toBe(true)
    expect(page.get('textarea').element.value).toBe('已核对口径')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(page.get('[role=alert]').text()).toContain('检查网络')
    expect(page.emitted('saved')).toBeUndefined()
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(api.reviewInterview).toHaveBeenLastCalledWith('interview-1', {
      dimensions: [],
      recommendation: '推荐',
      note: '已核对口径',
    })
    expect(page.emitted('saved')).toEqual([[revised]])
  })

  it('忙时禁止重复提交，旧请求返回时不覆盖新面试', async () => {
    let finish!: (report: InterviewEvaluation) => void
    vi.mocked(api.reviewInterview).mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    const page = render()
    await page.setProps({ disabled: true })
    expect(page.get(edit).attributes('disabled')).toBeDefined()
    await page.setProps({ disabled: false })
    await page.get(edit).trigger('click')
    await page.get(consistency).setValue('4')
    await page.get('textarea').setValue('确认')
    await page.get('form').trigger('submit')
    expect(page.get('fieldset').attributes('disabled')).toBeDefined()
    await page.get('form').trigger('submit')
    expect(api.reviewInterview).toHaveBeenCalledTimes(1)
    await page.setProps({ interview: record(evaluation, 'interview-2') })
    expect(page.get('dialog').element.open).toBe(false)
    finish(revised)
    await flushPromises()
    expect(page.emitted('saved')).toBeUndefined()
    expect(page.find('[role=status]').exists()).toBe(false)
  })
})
