import type {
  Criteria,
  Evaluation,
  Interview,
  InterviewPlan,
  Job,
  JobInput,
  Parsed,
  Stats,
} from '../src/api/types'
import rubric from '../../docs/examples/interview/criteria.md?raw'
import score from '../../docs/examples/interview/resume-score.json'
import outline from '../../docs/examples/interview/plan.md?raw'
import resume from '../../docs/examples/screening/resume.txt?raw'
import { table, id, now, json, fail, paginate, stream, type Context } from './core'
import { resumeZip } from './resume-zip'

// 模拟岗位库。最后一列为样例岗位的核心任务，用于串联岗位、简历和面试问题。
const roles = [
  [
    '数据分析师',
    '上海',
    '20K-30K',
    3,
    'SQL 与 Python',
    '建立门店复购指标体系，拆解经营异常并输出分析建议',
  ],
  ['AI 产品经理', '北京', '26K-38K', 4, '需求调研与模型评测', '设计知识助手，跟踪引用覆盖率与用户反馈'],
  [
    '前端开发工程师',
    '杭州',
    '22K-32K',
    3,
    'Vue 3 与 TypeScript',
    '开发面向招聘人员的协同工作台，改善移动端体验',
  ],
  [
    '后端开发工程师',
    '上海',
    '25K-36K',
    4,
    'Python 与 PostgreSQL',
    '设计高并发业务接口，建立链路监控与回归测试',
  ],
  ['人才发展专员', '广州', '12K-18K', 2, '课程设计与培训运营', '跟进入职培训、学习反馈和试用期辅导'],
  ['用户运营', '深圳', '16K-24K', 3, '用户分群与活动分析', '设计新客转化实验，优化首月留存'],
  ['测试开发工程师', '南京', '18K-28K', 3, '自动化测试与持续集成', '搭建接口回归套件，排查跨端兼容问题'],
  ['数据工程师', '成都', '18K-28K', 3, '数据建模与 ETL', '整合订单与库存数据，建立数据质量巡检'],
  ['交互设计师', '杭州', '17K-25K', 2, '交互原型与用户研究', '开展可用性测试，完善企业产品设计系统'],
  ['招聘专员', '上海', '10K-16K', 2, '人才寻访与面试协调', '维护招聘渠道，分析各环节流转效率'],
] as const
const primary = roles[0][0]
const names = (
  '林清禾 徐思远 唐嘉宁 沈书言 周子航 许文静 方晨光 顾安然 何天宇 江思齐 杜雨桐 程远 ' +
  '安可 余牧 赵新月 冉林 刘夏 颜子涵 魏哲 丁元 谭晨 吴乐 杨雪冉 吕南 陈舟 蒋佳艺 ' +
  '张言初 郭雅南 秦乐天 贺佳 李小溪 陈予安 赵新宇 邵宁 陆锦 程星'
).split(' ')

function role(title: string) {
  const r = roles.find((row) => title.includes(row[0]))
  return {
    skill: r?.[4] ?? '业务分析与跨团队协作',
    goal: r?.[5] ?? '明确项目目标，制定实施计划并复盘业务结果',
  }
}

export function parseRequirements(text: string): Parsed {
  const field = (key: string) =>
    new RegExp('(?:' + key + ')\\s*[:：]\\s*([^，,、。；;\\n]+)').exec(text)?.[1]?.trim()
  const title =
    field('岗位名称|职位|岗位') ||
    roles.find((row) => text.includes(row[0]))?.[0] ||
    text.match(/(?:招聘|招募|寻找|招)(?:一位|一名|一个)?\s*([^，,。；;\n\s]{2,30})/)?.[1]?.trim()
  const fields = {
    job_title: title ?? '',
    location:
      field('工作地点|工作城市|地点') ||
      text.match(
        /上海|广州|深圳|北京|杭州|南京|成都|武汉|苏州|厦门|重庆|天津|西安|长沙|青岛|香港|远程/,
      )?.[0] ||
      '',
    experience:
      field('工作经验|经验要求') ||
      text.match(
        /(?:[0-9一二三四五六七八九十]+(?:\s*[-至~]\s*\d+)?\s*年(?:以上|及以上|经验)?|应届|经验不限)/,
      )?.[0] ||
      '',
    salary:
      field('薪资范围|薪资|月薪') ||
      text
        .match(/\d+(?:\.\d+)?\s*[kK万千]?\s*[-~–至]\s*\d+(?:\.\d+)?\s*[kK万千元]?|面议/)?.[0]
        .toUpperCase() ||
      '',
    education: field('学历要求|学历') || text.match(/本科|大专|硕士|博士|研究生|学历不限/)?.[0] || '',
  }
  return {
    ...fields,
    empty_fields: Object.entries(fields)
      .filter(([, v]) => !v)
      .map(([k]) => k),
  }
}

export function generateJD(requirement: string) {
  const p = parseRequirements(requirement)
  const title = p.job_title || '待确认岗位'
  const { goal, skill } = role(title)
  const extra = requirement.match(/其他要求：([\s\S]+)/)?.[1].trim()
  return [
    '# ' + title,
    '## 岗位信息',
    [
      '工作地点：' + (p.location || '待确认'),
      '薪资范围：' + (p.salary || '待确认'),
      '工作经验：' + (p.experience || '待确认'),
      '学历要求：' + (p.education || '待确认'),
    ]
      .map((v) => '- ' + v)
      .join('\n'),
    '## 岗位职责',
    '- ' +
      goal +
      '。\n- 与业务团队梳理现状，明确关键指标及工作范围。\n- 定期复盘交付质量，跟踪反馈并推进后续改进。',
    '## 任职要求',
    '- 熟悉' + skill + '，能够说明在具体项目中的应用。\n- 具备独立推进项目、识别风险与沟通协作的经验。',
    ...(extra ? ['## 补充需求', extra] : []),
  ].join('\n\n')
}

export function generateCriteria(jobTitle: string, extra = '') {
  const { goal, skill } = role(jobTitle)
  const base =
    jobTitle === primary
      ? rubric.trim()
      : [
          '# ' + jobTitle + ' · 简历评分标准（总分 100 分）',
          '## 技能（40 分）\n熟悉' +
            skill +
            '，具备完整项目证据得 40 分。仅列工具或方法时需进一步确认。',
          '## 工作经验（30 分）\n核对相关经历年限和职责范围，时间线重叠的项目不重复计入。',
          '## 教育（15 分）\n根据岗位要求与教育经历逐项核对，缺少信息时明确待核实内容。',
          '## 项目（15 分）\n结合「' + goal + '」考查具体行动、个人贡献和结果。',
        ].join('\n\n')
  return extra ? base + '\n\n## 复核说明\n' + extra : base
}

// 复现页面上的总分与带权维度校验，避免把各维度下的评分档位重复计入。
function inspectCriteria(content: string): Stats {
  const text = content.normalize('NFKC').replace(/\*/g, '')
  const declaration =
    text.match(/(?:总分[值数]?|总计|合计|满分)\s*[:=为是|]?\s*(\d+(?:\.\d+)?)/) ||
    text.match(/(\d+)\s*分制/)
  const rows = text.replace(declaration?.[0] ?? '', '').split(/[\n;]|(?<=[分%)])[,、]/)
  const weighted = rows.filter((line) =>
    /[\p{L}].*?(?:\d+(?:\.\d+)?\s*[%分]|\|\s*\d+\s*\||权重[：:]?\s*\d+)/u.test(line),
  )
  const headings = weighted.filter((line) => /^\s*#/.test(line))
  const names = (headings.length ? headings : weighted).map((line) =>
    line
      .replace(/^[#\d.、\s|+-]+/, '')
      .split(/[:(\d|]/)[0]
      .trim(),
  )
  return {
    detected_total: declaration ? Number(declaration[1]) : null,
    detected_dimensions: new Set(names.filter(Boolean)).size,
    method: 'heuristic',
  }
}

function newJob(input: JobInput, date: string): Job {
  return {
    id: id(),
    title: input.title,
    content: input.content,
    location: input.location ?? null,
    experience: input.experience ?? null,
    salary: input.salary ?? null,
    education: input.education ?? null,
    status: input.status ?? 'draft',
    created_at: date,
    updated_at: date,
    has_criteria: false,
  }
}

export const jobs = table<Job>('jobs', () =>
  roles.map(([title, location, salary, years], i) => {
    const experience = years + '年经验'
    const content = generateJD(
      `职位：${title}\n工作地点：${location}\n薪资范围：${salary}\n工作经验：${experience}\n学历要求：本科`,
    )
    const job = newJob(
      {
        title,
        location,
        salary,
        experience,
        education: '本科',
        content,
        status: i === 9 ? 'archived' : i === 8 ? 'draft' : 'published',
      },
      now([4.5, 2, 4, 4, 9, 10, 13, 21, 30, 61][i]),
    )
    if (i === 0) job.updated_at = now(0.3)
    job.has_criteria = i !== 8
    return job
  }),
)
function newRule(job: Job, content: string, version: number, date: string): Criteria {
  return {
    id: id(),
    job_description_id: job.id,
    content,
    version,
    status: 'active',
    stats: inspectCriteria(content),
    updated_at: date,
  }
}
export const criteria = table<Criteria>('criteria', () =>
  jobs
    .filter((j) => j.has_criteria)
    .map((job) => newRule(job, generateCriteria(job.title), 1, job.created_at)),
)
function active(jobId: string) {
  return criteria.find((c) => c.job_description_id === jobId && c.status === 'active')
}
export function saveJob(input: JobInput) {
  const job = newJob(input, now())
  jobs.unshift(job)
  return job
}
export function saveCriteria(jobId: string, content: string) {
  const job = jobs.find((j) => j.id === jobId)!
  const previous = active(jobId)
  if (previous) previous.status = 'archived'
  job.has_criteria = true
  const rules = newRule(job, content, (previous?.version ?? 0) + 1, now())
  criteria.unshift(rules)
  return rules
}

function sample(job: Job, n: number, date: string): Evaluation {
  const name = names[n],
    years = n === 0 ? 4 : 1 + (n % 6)
  const { goal, skill } = role(job.title)
  const featured = n === 0 && job.title.includes(primary)
  const standard = active(job.id)
  const school = featured ? '' : ['东岭学院', '青川大学', '嘉林大学'][n % 3]
  const education = n % 5 === 2 ? '硕士' : '本科'
  const history = featured
    ? resume.trim()
    : [
        '姓名：' + name,
        '应聘岗位：' + job.title,
        '工作经验：' + years + '年',
        '学历：' + school + ' · ' + education,
        '工作经历：在样例科技公司参与跨部门项目，主要任务为' + goal + '。',
        '项目经历：运用' + skill + '梳理需求、制定交付计划并与业务负责人验收，按月输出分析与改进清单。',
        '成果复盘：跟进试运行反馈，针对重复出现的问题组织复盘，形成团队操作指引。',
      ].join('\n')
  const skills = n < 12 ? 37 - (n % 5) : n % 4 === 1 ? 13 : 22 + ((n * 7) % 16)
  const metrics = featured
    ? score.metrics
    : [
        {
          name: '技能',
          max: 40,
          score: skills,
          reason: '材料中提及' + skill + '的应用，需追问具体实现与独立负责的部分。',
        },
        {
          name: '工作经验',
          max: 30,
          score: Math.min(30, 10 + years * 4),
          reason: '简历列出约 ' + years + ' 年工作经历，建议进一步核对项目覆盖时段。',
        },
        { name: '教育', max: 15, score: 12, reason: '列出' + education + '学历，尚需核对专业信息。' },
        {
          name: '项目',
          max: 15,
          score: 8 + (n % 6),
          reason: '项目包含「' + goal + '」，建议了解落地后的量化成效。',
        },
      ]
  const total = metrics.reduce((sum, item) => sum + item.score, 0)
  return {
    id: id(),
    job_description_id: job.id,
    job_title: job.title,
    criteria_id: standard?.id ?? null,
    criteria_version: standard?.version ?? null,
    filename: name + '-' + job.title + '.txt',
    candidate_name: name,
    candidate_position: job.title,
    work_years: years,
    education,
    school,
    total_score: total,
    model_score: total,
    status: 'pending',
    mode: 'demo',
    created_at: date,
    updated_at: date,
    metrics,
    resume_text: history,
    jd_content: job.content,
    criteria_content: standard?.content ?? generateCriteria(job.title),
  }
}

export const evaluations = table<Evaluation>('evaluations', () =>
  names.map((_, i) => {
    // 岗位先于评价，评价先于已排期的面试。近一周保留不同阶段和分数段。
    const days =
      [0.08, 0.26, 0.55, 0.6, 1.35, 2.1, 2.2, 2.5, 4.01, 4.4, 5.03, 5.2, 5.24, 5.35, 5.42, 6, 6.01][i] ??
      7 + (i - 17) * 2
    const eligible = jobs.filter(
      (j) => j.has_criteria && Date.parse(j.created_at) <= Date.parse(now(days)),
    )
    const job = i <= 8 ? jobs[i % 8] : eligible[i % eligible.length]
    const row = sample(job, i, now(days))
    row.status = i < 12 ? 'interview' : i % 3 === 1 ? 'rejected' : 'pending'
    return row
  }),
)

// 不读取或持久化访客的文件内容及真实文件名，返回合成岗位样本。
export function makeEvaluation(jobId: string): Evaluation {
  const job = jobs.find((j) => j.id === jobId)!
  const row = sample(
    job,
    job.title.includes(primary) ? 0 : 1 + (evaluations.length % (names.length - 1)),
    now(),
  )
  evaluations.unshift(row)
  return row
}

export function generatePlan(evaluation: Evaluation): string {
  if (evaluation.candidate_name === names[0] && evaluation.job_title === primary) return outline.trim()
  const { skill, goal } = role(evaluation.job_title)
  const questions = [
    '请介绍最近负责的项目和职责边界',
    '为什么想加入本岗位',
    '这个项目服务的用户是谁',
    '在什么场景下使用过' + skill,
    '过程中遇到最棘手的问题是什么',
    '怎样验证解决方案的有效性',
    '如何拆解「' + goal + '」这一任务',
    '会如何确定优先级',
    '哪些数据能够支持你的判断',
    '请介绍一次跨团队合作',
    '如何解决交付目标冲突',
    '什么情况下需要调整最初计划',
    '请描述一次上线后复盘',
    '如果重新选择方案你会做什么改变',
    '入职前一个月准备如何开展工作',
  ]
  return (
    '# ' +
    evaluation.candidate_name +
    ' · ' +
    evaluation.job_title +
    '面试方案\n\n## 核对经历与岗位要求\n\n' +
    questions.map((q, i) => i + 1 + '. ' + q + '？').join('\n\n')
  )
}
function questionCount(text: string) {
  return text.match(/^\s*(?:#{1,4}\s*)?(?:Q|问题\s*)?\d+[.、:：)]/gim)?.length ?? 0
}
function newPlan(evaluationId: string, content: string, date: string): InterviewPlan {
  return {
    id: id(),
    resume_evaluation_id: evaluationId,
    content,
    question_count: questionCount(content),
    created_at: date,
    updated_at: date,
  }
}
export const plans = table<InterviewPlan>('plans', () =>
  evaluations
    .filter((e) => e.status === 'interview')
    .map((e) => newPlan(e.id, generatePlan(e), e.updated_at)),
)
export function savePlan(evaluationId: string, content: string) {
  const plan = plans.find((p) => p.resume_evaluation_id === evaluationId)
  if (plan) {
    Object.assign(plan, { content, question_count: questionCount(content), updated_at: now() })
    return plan
  }
  const created = newPlan(evaluationId, content, now())
  plans.unshift(created)
  return created
}

function generated(response: string, stats: Stats, c: Context) {
  const frames = (response.match(/[\s\S]{1,72}/gu) ?? []).map((text) => ({
    event: 'delta',
    data: { text },
  }))
  return stream(
    [...frames, { event: 'final', data: { response, stats } }, { event: 'done', data: {} }],
    c.signal,
  )
}

function filterEvaluations(q: URLSearchParams) {
  const start = q.get('start_date') || '',
    end = q.get('end_date') || ''
  if (start && end && start > end) return fail('开始日期不能晚于结束日期', 422, 'INVALID_INPUT')
  const keyword = q.get('search')?.trim().toLowerCase()
  const rows = evaluations.filter((row) => {
    const date = new Date(Date.parse(row.created_at) + 8 * 3600_000).toISOString().slice(0, 10)
    return (
      (!start || date >= start) &&
      (!end || date <= end) &&
      (!q.get('status') || row.status === q.get('status')) &&
      (!q.get('job_description_id') || row.job_description_id === q.get('job_description_id')) &&
      row.total_score >= Number(q.get('min_score') || 0) &&
      (!keyword ||
        [row.job_title, row.candidate_name, row.candidate_position, row.filename].some((x) =>
          x.toLowerCase().includes(keyword),
        ))
    )
  })
  return json(paginate(rows, q))
}

export function recruit(c: Context): Response | undefined {
  const { path, method, q, body } = c
  const [, resource, key, action] = path.split('/')
  if (path === '/recruitment/requirements/parse' && method === 'POST')
    return json(parseRequirements(body.requirement_text))
  if (path === '/recruitment/jd/generate' && method === 'POST')
    return generated(generateJD(body.requirement_text), {}, c)
  if (path === '/recruitment/scoring-criteria/generate' && method === 'POST') {
    const title =
      jobs.find((job) => job.content === body.jd_content)?.title ||
      body.jd_content
        .split('\n')[0]
        .replace(/^#+\s*/, '')
        .slice(0, 48)
    const text = generateCriteria(title, body.extra_requirements)
    return generated(text, inspectCriteria(text), c)
  }
  if (resource === 'job-descriptions') {
    if (!key) {
      if (method === 'POST') return json(saveJob(body as JobInput), 201)
      if (method === 'GET') {
        const search = q.get('search')?.trim().toLowerCase()
        const rows = jobs.filter(
          (j) =>
            (!q.get('status') || j.status === q.get('status')) &&
            (!search || [j.title, j.location].some((s) => s?.toLowerCase().includes(search))),
        )
        return json(paginate(rows, q))
      }
      return
    }
    const job = jobs.find((j) => j.id === key)
    if (!job) return fail('未找到岗位', 404, 'NOT_FOUND')
    if (action === 'scoring-criteria' && method === 'GET') return json(active(key) ?? { criteria: null })
    if (action) return
    if (method === 'GET') return json(job)
    if (method === 'PUT') {
      if (job.status === 'archived' && body.status && body.status !== 'archived')
        return fail('已归档岗位不能恢复为草稿或重新发布', 409, 'JOB_ARCHIVED')
      Object.assign(job, body, { updated_at: now() })
      jobs.splice(jobs.indexOf(job), 1)
      jobs.unshift(job)
      return json(job)
    }
    if (method === 'DELETE') {
      const deleted = [{ kind: 'job_description', id: key }]
      for (const rule of criteria.filter((r) => r.job_description_id === key)) {
        criteria.splice(criteria.indexOf(rule), 1)
        deleted.push({ kind: 'scoring_criteria', id: rule.id })
      }
      jobs.splice(jobs.indexOf(job), 1)
      return json({ deleted, failed: [] })
    }
  }
  if (resource === 'scoring-criteria') {
    if (method === 'GET') {
      const rule = criteria.find((r) => r.id === key)
      return rule ? json(rule) : fail('未找到评分标准', 404, 'NOT_FOUND')
    }
    if (method === 'POST' && !key) {
      if (!jobs.some((j) => j.id === body.job_description_id))
        return fail('未找到岗位', 404, 'NOT_FOUND')
      const stats = inspectCriteria(body.content)
      if (stats.detected_total !== 100 || (stats.detected_dimensions ?? 0) < 4)
        return json(
          {
            code: 'CONTENT_BELOW_THRESHOLD',
            message: '评分标准需声明总分 100 分且至少包含 4 个带权重维度。',
            details: stats,
          },
          422,
        )
      return json(saveCriteria(body.job_description_id, body.content), 201)
    }
  }
  if (resource === 'resume-evaluations') {
    if (!key && method === 'GET') return filterEvaluations(q)
    if (!key && method === 'POST') {
      const job = jobs.find((j) => j.id === body.job_description_id)
      if (!job) return fail('未找到岗位', 404, 'NOT_FOUND')
      if (!job.has_criteria && body.use_default !== 'true')
        return fail('请先制定岗位评分标准，或明确选择通用标准', 409, 'CRITERIA_REQUIRED')
      if (!body.file?.size) return fail('请选择非空简历文件', 422, 'INVALID_INPUT')
      return json(makeEvaluation(job.id), 201)
    }
    if (key === 'export-zip' && method === 'POST') {
      const ids = new Set(body.ids)
      if (!ids.size || ids.size > 50) return fail('每次请选择 1 至 50 份简历', 422, 'INVALID_INPUT')
      const rows = evaluations.filter((e) => ids.has(e.id))
      return rows.length === ids.size ? resumeZip(rows) : fail('未找到简历', 404, 'NOT_FOUND')
    }
    const item = evaluations.find((e) => e.id === key)
    if (!item) return fail('未找到简历', 404, 'NOT_FOUND')
    if (method === 'GET' && !action) return json(item)
    if (method === 'GET' && action === 'file')
      return new Response(item.resume_text, { headers: { 'Content-Type': 'text/plain;charset=utf-8' } })
    if (method === 'PATCH' && action === 'status') {
      if (!['interview', 'rejected'].includes(body.status))
        return fail('请选择面试或拒绝', 422, 'INVALID_INPUT')
      item.status = body.status
      item.updated_at = now()
      return json(item)
    }
    if (method === 'DELETE' && !action) {
      if (table<Interview>('interviews', () => []).some((i) => i.resume_evaluation_id === key))
        return fail('该简历已有面试记录，请先处理关联面试', 409, 'INTERVIEW_EXISTS')
      const plan = plans.find((p) => p.resume_evaluation_id === key)
      if (plan) plans.splice(plans.indexOf(plan), 1)
      evaluations.splice(evaluations.indexOf(item), 1)
      return json({})
    }
  }
  if (path === '/interview-plans' && method === 'GET')
    return json(plans.filter((p) => p.resume_evaluation_id === q.get('resume_evaluation_id')))
  if (
    method === 'POST' &&
    (path === '/recruitment/interview-plans/generate' || path === '/interview-plans')
  ) {
    const item = evaluations.find((e) => e.id === body.resume_evaluation_id)
    if (!item) return fail('未找到简历', 404, 'NOT_FOUND')
    if (item.status !== 'interview') return fail('请先将候选人标为面试', 409, 'INTERVIEW_REQUIRED')
    if (path.endsWith('/generate')) {
      const text = generatePlan(item)
      return generated(text, { question_count: questionCount(text) }, c)
    }
    const count = questionCount(body.content)
    if (count < 15)
      return json(
        {
          code: 'CONTENT_BELOW_THRESHOLD',
          message: '面试方案至少需要 15 道题，当前识别到 ' + count + ' 道。请补充题目或重新生成。',
          details: { question_count: count },
        },
        422,
      )
    return json(savePlan(item.id, body.content), 201)
  }
  if (resource === 'interview-plans' && key && method === 'DELETE') {
    const index = plans.findIndex((plan) => plan.id === key)
    if (index < 0) return fail('未找到面试方案', 404, 'NOT_FOUND')
    plans.splice(index, 1)
    return json({})
  }
}
