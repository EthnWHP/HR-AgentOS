// Match the business definitions in services/stats.py and services/activity.py.
// Build the report from the mutable demo tables on every request, including exports.
import type { Activity, Notifications } from '../src/api/activity'
import type { Dashboard, Day, Distribution, MetricKey, Period, Ratio } from '../src/api/stats'
import type { IntentResult } from '../src/utils/intent'
import { fail, json, paginate, type Context } from './core'
import { evaluations, jobs, plans } from './recruit'
import { interviews } from './interview'
import { conversations, documents, messages } from './knowledge'
import { papers, results } from './exams'
import { attachments, mailboxes } from './mail'
import { submissions } from './agent'

type Dated = { created_at: string }

function percent(n: number, d: number) {
  return d ? Math.round((1000 * n) / d) / 10 : null
}

function ratio(
  key: string,
  label: string,
  definition: string,
  numerator: number,
  denominator: number,
): Ratio {
  return { key, label, definition, numerator, denominator, percent: percent(numerator, denominator) }
}

function activeInterviews() {
  return interviews.filter((i) => i.schedule_status !== 'cancelled')
}

function dashboard(days: Period): Dashboard {
  // Bucket by the Shanghai calendar regardless of the viewer's time zone.
  const end = Date.now()
  const offset = 8 * 3600_000
  const local = (t: number) => new Date(t + offset).toISOString()
  const date = (t: number) => local(t).slice(0, 10)
  const first = Date.parse(date(end) + 'T00:00:00+08:00') - (days - 1) * 86400_000
  const prior = first - days * 86400_000
  const inRange = (iso: string) => Date.parse(iso) >= first && Date.parse(iso) <= end
  const current = (row: Dated) => inRange(row.created_at)
  const trend: Day[] = Array.from({ length: days }, (_, index) => ({
    date: date(first + index * 86400_000),
    jobs: 0,
    resumes: 0,
    interviews: 0,
    conversations: 0,
  }))
  function metric(key: MetricKey, label: string, definition: string, rows: Dated[]) {
    let n = 0,
      previous = 0,
      total = 0
    for (const row of rows) {
      const created = Date.parse(row.created_at)
      if (!Number.isFinite(created) || created > end) continue
      total++
      if (created >= first) {
        n++
        const day = trend[Math.floor((created - first) / 86400_000)]
        day[key] = (day[key] ?? 0) + 1
      } else if (created >= prior) previous++
    }
    return {
      label,
      definition,
      current: n,
      previous,
      total,
      change_pct: percent(n - previous, previous),
    }
  }
  const eligible = activeInterviews().filter((i) => Date.parse(i.created_at) <= end)
  const metrics = {
    jobs: metric('jobs', '新增岗位', '按岗位创建时间计数，含草稿和已归档', jobs),
    resumes: metric('resumes', '简历评价', '按评价创建时间计数，同一人多次评价分别统计', evaluations),
    interviews: metric(
      'interviews',
      '安排面试',
      '按排期创建时间计场次，排除已取消，不代表出席',
      eligible,
    ),
    conversations: metric(
      'conversations',
      '新增会话',
      '按智能助手与制度问答的会话创建时间计数，含归档',
      conversations,
    ),
  }
  const cohort = evaluations.filter(current)
  const total = cohort.length
  const high = cohort.filter((e) => e.total_score >= 80).length
  const low = cohort.filter((e) => e.total_score < 60).length
  function band(key: Distribution['bands'][number]['key'], label: string, count: number) {
    return { key, label, count, percent: percent(count, total) }
  }
  const distribution = {
    total,
    bands: [
      band('high', '高分 · ≥ 80', high),
      band('middle', '中分 · 60 至 < 80', total - high - low),
      band('low', '低分 · < 60', low),
    ],
  }
  const scheduled = new Set(eligible.map((i) => i.resume_evaluation_id))
  const analyzed = new Set(
    eligible.filter((i) => i.analysis_status === 'completed').map((i) => i.resume_evaluation_id),
  )
  const funnel = [
    ratio('resumes', '简历评价', '本期新增评价，按评价记录去重', total, total),
    ratio(
      'promoted',
      '通过筛选',
      '标为面试或已有未取消排期',
      cohort.filter((e) => e.status === 'interview' || scheduled.has(e.id)).length,
      total,
    ),
    ratio(
      'arranged',
      '已安排面试',
      '至少一场未取消的面试',
      cohort.filter((e) => scheduled.has(e.id)).length,
      total,
    ),
    ratio(
      'analyzed',
      '已完成分析',
      '至少一场未取消面试的分析已完成',
      cohort.filter((e) => analyzed.has(e.id)).length,
      total,
    ),
  ]
  const meetings = eligible.filter(current)
  const uploads = documents.filter(current)
  const sources = new Map(conversations.map((c) => [c.id, c.source]))
  const answers = messages.filter(
    (m) =>
      current(m) &&
      m.role === 'assistant' &&
      m.context.status === 'complete' &&
      sources.has(m.conversation_id) &&
      // 模拟助手仅在制度问答时返回 used_kb，未命中知识库时为 false。
      (sources.get(m.conversation_id) === 'knowledge' || typeof m.context.used_kb === 'boolean'),
  )
  const attempts = results.filter((r) => inRange(r.submit_time) && r.full_score > 0)
  const sent = submissions.filter(current)
  const ratios = [
    ratio(
      'interviews',
      '面试分析完成率',
      '已完成分析场次 / 本期创建且未取消的面试场次',
      meetings.filter((m) => m.analysis_status === 'completed').length,
      meetings.length,
    ),
    ratio(
      'documents',
      '文档入库率',
      '处理完成数 / 本期上传的文档数',
      uploads.filter((d) => d.processing_status === 'completed').length,
      uploads.length,
    ),
    ratio(
      'answers',
      '知识使用率',
      '使用知识片段的回复数 / 本期已完成的制度问答回复数（含智能助手）',
      answers.filter((a) => a.context.used_kb).length,
      answers.length,
    ),
    ratio(
      'results',
      '考试及格率',
      '得分达到卷面 60% 的答卷数 / 本期提交且满分大于零的答卷数',
      attempts.filter((r) => r.score * 100 >= r.full_score * 60).length,
      attempts.length,
    ),
    ratio(
      'mail',
      '邮件提交率',
      '模拟 SMTP 已接收数 / 本期发信记录数（不代表送达）',
      sent.filter((s) => s.status === 'submitted').length,
      sent.length,
    ),
  ]
  return {
    scope: 'personal',
    days,
    start_date: date(first),
    end_date: date(end),
    previous_start: date(prior),
    previous_end: date(first - 1),
    as_of: local(end).replace('Z', '+08:00'),
    metrics,
    trend,
    distribution,
    funnel,
    ratios,
    unavailable: [],
  }
}

function csv(report: Dashboard) {
  // Only fixed labels, dates and aggregate values. Never include user-entered strings.
  const lines: (string | number | null)[][] = [
    ['范围', '个人', '上海时间', report.as_of],
    ['本期', report.start_date, report.end_date, '上期', report.previous_start, report.previous_end],
    ['说明', '演示数据，仅统计现存记录，变化率 = (本期 - 上期) / 上期。— 表示无基数'],
    ['分类', '名称', '本期', '上期', '累计', '变化率(%)', '口径'],
  ]
  for (const m of Object.values(report.metrics))
    if (m) lines.push(['指标', m.label, m.current, m.previous, m.total, m.change_pct, m.definition])
  lines.push(['分类', '日期', '新增岗位', '简历评价'])
  for (const d of report.trend) lines.push(['趋势', d.date, d.jobs, d.resumes])
  lines.push(['分类', '档位', '本期评价最终得分', '数量', '本期评价数', '占比(%)'])
  if (report.distribution)
    for (const b of report.distribution.bands)
      lines.push(['分档', b.key, b.label, b.count, report.distribution.total, b.percent])
  lines.push(['分类', '名称', '分子', '分母（漏斗以本期评价数为准）', '占比(%)', '口径'])
  for (const [key, items] of [
    ['招聘漏斗', report.funnel ?? []],
    ['业务比率', report.ratios],
  ] as const) {
    for (const r of items)
      lines.push([key, r.label, r.numerator, r.denominator, r.percent, r.definition])
  }
  return new Response(
    '\uFEFF' + lines.map((row) => row.map((v) => v ?? '—').join(',')).join('\r\n') + '\r\n',
    {
      headers: {
        'Content-Type': 'text/csv;charset=utf-8',
        'Content-Disposition':
          'attachment; filename="hr-stats-' + report.start_date + '-' + report.end_date + '.csv"',
      },
    },
  )
}

function recent(q: URLSearchParams) {
  const rows: Activity[] = []
  function add(
    kind: string,
    title: string,
    item: Dated & { id: string },
    description: string,
    route: string,
    params: Record<string, string> = {},
  ) {
    rows.push({
      id: kind + ':' + item.id,
      kind,
      title,
      description,
      created_at: item.created_at,
      route,
      params,
    })
  }
  const candidate = (r: { candidate_name: string; job_title: string }) =>
    r.candidate_name + ' · ' + r.job_title
  for (const j of jobs) add('jd', '创建岗位', j, j.title, '/recruitment/jd/' + j.id)
  for (const r of evaluations)
    add('resume', '完成简历评价', r, candidate(r), '/recruitment/resumes', {
      job: r.job_description_id,
      evaluation: r.id,
    })
  for (const c of conversations)
    add('conversation', '新建会话', c, c.title, c.source === 'knowledge' ? '/knowledge/ask' : '/agent', {
      conversation_id: c.id,
    })
  for (const p of plans) {
    const r = evaluations.find((row) => row.id === p.resume_evaluation_id)
    if (r?.status === 'interview')
      add('plan', '生成面试方案', p, candidate(r), '/recruitment/interview-plans', { evaluation: r.id })
  }
  for (const i of activeInterviews())
    add('interview', '安排面试', i, candidate(i), '/recruitment/interviews', { id: i.id })
  for (const d of documents)
    add('document', '上传知识库文档', d, d.file_name, '/knowledge', { kb_id: d.knowledge_base_id })
  for (const p of papers) add('exam', '创建试卷', p, p.title, '/exams/' + p.id + '/edit')
  for (const r of results)
    add(
      'result',
      '收到考试答卷',
      { id: r.id, created_at: r.submit_time },
      r.student_name + ' · ' + r.exam_name,
      '/exams/results',
      { exam_id: r.exam_id, result_id: r.id },
    )
  for (const s of submissions) {
    const thread = conversations.find((c) => c.id === s.conversation_id && c.source === 'workbench')
    if (thread && s.status === 'submitted')
      add('email', '模拟邮件已提交', s, thread.title, '/agent', { conversation_id: thread.id })
  }
  const kind = q.get('kind')
  const sorted = rows
    .filter((r) => !kind || r.kind === kind)
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || a.id.localeCompare(b.id))
  return { ...paginate(sorted, q), unavailable: [] }
}

function notifications(): Notifications {
  const items: Notifications['items'] = []
  function task<T extends Dated>(
    kind: string,
    title: string,
    rows: T[],
    route: string,
    params: (row: T) => Record<string, string>,
  ) {
    if (rows.length) {
      const oldest = rows.reduce((a, b) => (Date.parse(a.created_at) < Date.parse(b.created_at) ? a : b))
      items.push({ kind, title, count: rows.length, route, params: params(oldest) })
    }
  }
  const enabled = mailboxes.filter((m) => m.enabled)
  const waiting = attachments.filter(
    (a) => !a.evaluation_id && enabled.some((m) => m.id === a.config_id),
  )
  task(
    'failed_mailbox',
    '邮箱连接失败',
    enabled.filter((m) => m.connection_status === 'error'),
    '/mailboxes',
    (m) => ({ config_id: m.id }),
  )
  task(
    'pending_attachment',
    '简历附件待评分',
    waiting.filter((a) => a.status === 'pending'),
    '/mailboxes',
    (a) => ({ config_id: a.config_id }),
  )
  task(
    'failed_attachment',
    '简历附件评分失败',
    waiting.filter((a) => a.status === 'failed'),
    '/mailboxes',
    (a) => ({ config_id: a.config_id }),
  )
  task(
    'pending_resume',
    '简历待定',
    evaluations.filter((e) => e.status === 'pending'),
    '/recruitment/resumes',
    () => ({ status: 'pending' }),
  )
  const active = activeInterviews()
  task(
    'review_interview',
    '面试转写草稿待复核',
    active.filter((i) => i.draft),
    '/recruitment/interviews',
    (i) => ({ id: i.id }),
  )
  task(
    'analyze_interview',
    '面试逐字稿待分析或重试',
    active.filter(
      (i) => !i.draft && i.transcript && ['transcript_ready', 'failed'].includes(i.analysis_status),
    ),
    '/recruitment/interviews',
    (i) => ({ id: i.id }),
  )
  task(
    'failed_document',
    '知识库文档处理失败',
    documents.filter((d) => d.processing_status === 'failed'),
    '/knowledge',
    (d) => ({ kb_id: d.knowledge_base_id }),
  )
  return { items, total: items.reduce((sum, i) => sum + i.count, 0), unavailable: [] }
}

// The real client checks the intent, target and allowed parameters again before navigation.
const destinations: [RegExp, string, string, boolean?][] = [
  [/招聘邮箱|邮箱配置|配置邮箱|管理邮箱|邮箱管理|系统管理/, 'mailbox', '/mailboxes'],
  [/智能助手|智能体|^agent$/i, 'agent', '/agent', true],
  [/邮件|发信|考试邀请|通知候选人/, 'email_notification', '/agent', true],
  [/成绩|答卷/, 'results', '/exams/results'],
  [
    /知识库管理|(?:打开|管理|新建|创建|进入)知识库|上传.{0,12}(?:文档|资料)|^知识库$/,
    'knowledge',
    '/knowledge',
  ],
  [/(?:查看|打开|管理|修改|删除|列出).{0,6}(试卷|考试)|(?:试卷|考试)管理/, 'exams', '/exams'],
  [
    /试卷|考试|笔试|考卷|测验|题库|出题|出卷|命题|单选题|多选题|判断题|简答题|出.{0,9}道题/,
    'exam_generate',
    '/exams/new',
    true,
  ],
  [
    /面试方案|面试计划|面试流程|面试提纲|面试题|生成面试/,
    'interview_plan',
    '/recruitment/interview-plans',
  ],
  [/面试|腾讯会议/, 'interview', '/recruitment/interviews'],
  [/简历|候选人|应聘者|批量筛选/, 'resume_screening', '/recruitment/resumes'],
  [/(?:查看|打开|管理|列出).{0,8}(?:岗位|职位|JD)|(?:岗位|职位|招聘)管理/i, 'jobs', '/recruitment'],
  [
    /制度|转正|试用期|福利|请假|年假|考勤|补贴|报销|手册|问答|查文档|津贴|^qa$/i,
    'kb_qa',
    '/knowledge/ask',
    true,
  ],
  [/招聘|招一|招个|岗位|职位|jd|评分标准/i, 'jd', '/recruitment/new', true],
]
function intent(text: string): IntentResult {
  const query = text.normalize('NFKC').replace(/\s+/g, '')
  const rule =
    !/密码|密钥|授权码|https?:|^不要|^暂不|天气|股票行情/.test(query) &&
    destinations.find(([pattern]) => pattern.test(query))
  if (!rule) return { intent: 'unknown', route: '', params: {}, method: 'fallback' }
  const [, intent, route, prefill] = rule
  return { intent, route, params: prefill ? { q: text.trim() } : {}, method: 'rule' }
}

export function stats(c: Context): Response | undefined {
  if (c.method === 'POST' && c.path === '/intent/route') return json(intent(String(c.body.text ?? '')))
  if (c.method !== 'GET') return
  if (c.path === '/stats/notifications') return json(notifications())
  if (c.path === '/stats/recent-activities') return json(recent(c.q))
  if (c.path === '/stats/dashboard' || c.path === '/stats/export') {
    const days = Number(c.q.get('days') ?? 7)
    if (days !== 7 && days !== 30 && days !== 90) return fail('统计周期无效', 422)
    const report = dashboard(days)
    return c.path === '/stats/export' ? csv(report) : json(report)
  }
}
