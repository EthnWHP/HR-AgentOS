import type {
  ExamConfig,
  ExamQuestion,
  PaperDetail,
  PaperInput,
  QuestionType,
  ResultDetail,
  Submission,
} from '../src/api/exams'
import { table, id, now, json, fail, paginate, stream, type Context } from './core'
import { documents } from './knowledge'

const weight = { single_choice: 2, true_false: 2, multiple_choice: 3, short_answer: 5 }
const kinds: QuestionType[] = ['single_choice', 'multiple_choice', 'true_false', 'short_answer']
type Template = [text: string, answer: string, explanation: string, options?: string[]]
type Topic = Record<QuestionType, Template>

// 每套预置材料都只读合成题库，上传的文件不会发给模型。
const probation: Topic = {
  single_choice: [
    '转正申请最终由谁审批？',
    'B',
    '直属主管先核实，部门负责人终审，人力资源部负责归档。',
    ['直属主管', '部门负责人', '人力资源专员', '同组员工'],
  ],
  multiple_choice: [
    '提交转正申请时需要附上哪些材料？',
    'AC',
    '员工手册第二章要求附上工作总结和目标完成清单。',
    ['试用期工作总结', '办公设备领用单', '目标完成清单', '入职培训签到表'],
  ],
  true_false: ['新员工可以把个人证件上传到团队共享目录。', '错误', '个人证件仅用于必要的身份核对。'],
  short_answer: ['应在试用期满前多久提交转正申请？', '七个工作日', '在人才系统提前七个工作日提交。'],
}
const equipment: Topic = {
  single_choice: [
    '借用投影仪时，需提前多久预约？',
    'C',
    '在行政服务台至少提前一个工作日预约。',
    ['当场领取即可', '两小时', '一个工作日', '三个月'],
  ],
  multiple_choice: [
    '预约办公设备时，应填写哪些内容？',
    'ABC',
    '填写使用时间、地点和设备型号。',
    ['时间', '地点', '设备型号', '证件号码'],
  ],
  true_false: ['设备和配件应在约定时间一同归还。', '正确', '交接时应核对数量及设备外观。'],
  short_answer: [
    '借用设备需要延期，应该联系谁？',
    '行政专员',
    '请在原定归还时间之前联系行政专员重新登记。',
  ],
}
const leave: Topic = {
  single_choice: [
    '上一年度结转的年假最迟应在何时休完？',
    'B',
    '年假结转截止本年三月三十一日。',
    ['本年一月一日', '本年三月三十一日', '本年十二月三十一日'],
  ],
  multiple_choice: [
    '以下哪些关于休假时限的说法正确？',
    'AC',
    '年假的结转截止日与调休的相对期限不同。',
    ['去年年假最晚在本年三月三十一日休完', '年假可以无限制结转', '调休在加班后三个月内使用'],
  ],
  true_false: ['所有调休都以三月三十一日为截止日。', '错误', '调休期限由加班日期决定。'],
  short_answer: ['加班后应该在多久内用完调休？', '三个月内', '加班后的三个月内有效。'],
}
const training: Topic = {
  single_choice: [
    '入职培训试卷满分 100 分，合格线是多少？',
    'B',
    '新员工的培训考试要求达到 80 分。',
    ['60 分', '80 分', '100 分'],
  ],
  multiple_choice: [
    '新员工第一周需要完成的培训有哪些？',
    'AB',
    '报到第一周完成信息安全及制度培训。',
    ['信息安全', '制度培训', '年度财务决算'],
  ],
  true_false: ['培训考试未通过时可以无限次补考。', '错误', '第二天仅可补考一次。'],
  short_answer: ['入职培训考试未通过时还有几次补考机会？', '一次', '第二天可补考一次。'],
}

// 其他制度材料每篇只含少量要点，用同一组正误描述组成不同题型。
function policy(
  name: string,
  first: string,
  second: string,
  wrong: string,
  prompt: string,
  answer: string,
): Topic {
  const why = first + '，' + second + '。'
  return {
    single_choice: ['关于' + name + '，哪一做法符合规定？', 'B', why, [wrong, first]],
    multiple_choice: ['下列哪些做法符合' + name + '的要求？', 'AC', why, [second, wrong, first]],
    true_false: [wrong + '。', '错误', why],
    short_answer: [prompt, answer, why],
  }
}
const policies: [RegExp, Topic][] = [
  [/年假|调休/, leave],
  [/新员工培训|安全培训/, training],
  [/设备|借用/, equipment],
  [
    /考勤|补卡/,
    policy(
      '补卡',
      '漏打卡后两个工作日内提交补卡说明',
      '由直属主管在考勤系统确认',
      '漏打卡可以等到年底统一补办',
      '补卡由谁确认？',
      '直属主管',
    ),
  ],
  [
    /差旅|报销/,
    policy(
      '差旅报销',
      '出差前提交行程和预算',
      '返程后十个工作日内附发票和审批单报销',
      '可在主管批准出差前直接预订',
      '返程后应在多长时间内申请报销？',
      '十个工作日内',
    ),
  ],
  [
    /访客|来访/,
    policy(
      '来访预约',
      '接待人提前登记来访信息',
      '访客卡当天离开时交还前台',
      '访客可以自行保留访客卡',
      '访客卡在哪里领取？',
      '前台',
    ),
  ],
  [
    /会议室/,
    policy(
      '会议室预订',
      '通过办公日历标明人数和起止时间',
      '取消会议时同步释放会议室',
      '预订会议室无需提供参会人数',
      '通过什么渠道预约会议室？',
      '办公日历',
    ),
  ],
  [
    /门禁/,
    policy(
      '门禁卡补办',
      '遗失后立即联系行政服务台挂失',
      '携带工牌到前台核对身份',
      '补办门禁卡无需核对身份',
      '申请补办时需要携带什么？',
      '工牌',
    ),
  ],
  [
    /招聘需求/,
    policy(
      '新增招聘需求',
      '附岗位说明、预算和到岗计划',
      '请用人部门负责人及人力资源负责人确认',
      '仅凭用人部门确认即可完成审批',
      '除用人部门负责人外，还需要谁确认？',
      '人力资源负责人',
    ),
  ],
  [
    /简历筛选/,
    policy(
      '简历筛选',
      '筛选前核实岗位标准及版本',
      '缺少证据的经历记录为待核实项',
      '简历未提到的信息一律判为不符合',
      '待核实项由谁复核？',
      '招聘人员',
    ),
  ],
  [
    /面试安排/,
    policy(
      '面试安排',
      '提前一个工作日确认面试时间',
      '面试录音前说明用途并取得同意',
      '面试可以先录音再告知',
      '提前多久确认面试时间？',
      '一个工作日',
    ),
  ],
  [
    /面试评价/,
    policy(
      '面试评价',
      '面试结束后一个工作日内完成评价',
      '修订分数时填写原因并保留原始分数',
      '修订时可直接覆盖原始分数',
      '面试结束后多久内需完成评价？',
      '一个工作日内',
    ),
  ],
]

function questionBank(config: ExamConfig) {
  const sources = config.document_ids.length
    ? config.document_ids.map((id) => documents.find((d) => d.id === id)?.file_name || '')
    : [config.extra]
  const topics = sources.flatMap((name) => {
    if (/员工手册|转正/.test(name)) return [probation]
    return policies.filter(([regex]) => regex.test(name)).map(([, topic]) => topic)
  })
  if (!topics.length) topics.push(probation)
  if (topics.length === 1 && topics[0] === probation) topics.push(equipment)
  return { topics: [...new Set(topics)], multiple: sources.length > 1 }
}

// 与 backend/app/services/exam_rules.py 的分值算法一致，余分从各类末题开始补。
function generate(config: ExamConfig): ExamQuestion[] {
  const { question_count: count, total_score: total, question_types: types } = config
  const allocation = types.map((kind, index) => ({
    kind,
    n:
      config.question_counts?.[kind] ??
      Math.floor(count / types.length) + Number(index < count % types.length),
  }))
  const weighted = allocation.reduce((sum, { kind, n }) => sum + weight[kind] * n, 0)
  const unit = Math.floor(total / weighted)
  const rounds = Math.floor((total % weighted) / count)
  let extra = (total % weighted) % count
  const { topics, multiple } = questionBank(config)
  let offset = 0
  const questions = allocation.flatMap(({ kind, n }) =>
    Array.from({ length: n }, (_, i) => {
      const topic = topics[(multiple ? offset++ : i) % topics.length]
      const [question_text, correct_answer, explanation, options = []] = topic[kind]
      return {
        question_type: kind,
        question_text,
        correct_answer,
        explanation,
        options,
        score: unit * weight[kind] + rounds,
      }
    }),
  )
  for (const kind of (Object.keys(weight) as QuestionType[]).reverse()) {
    for (let i = questions.length - 1; i >= 0 && extra > 0; i--) {
      if (questions[i].question_type === kind) {
        questions[i].score++
        extra--
      }
    }
  }
  return questions
}

// 演示中只解析数字和常见中文数量，没提供的字段留给用户补充。
function readNumber(value: string) {
  if (value === '一百' || value === '百') return '100'
  const digit = (s: string) => (s === '两' ? 2 : '零一二三四五六七八九'.indexOf(s))
  const [tens, ones] = value.split('十')
  if (ones === undefined) return value.length === 1 ? String(digit(value)) : value
  return String((digit(tens) || 1) * 10 + digit(ones))
}
export function parseExamIntent(text: string) {
  const query = text
    .normalize('NFKC')
    .replace(/[一二两三四五六七八九十百]+(?=\s*(道|题|分))/g, readNumber)
  const kindsFound = [/单选|单项选择/, /多选|多项选择/, /判断|是非/, /简答|主观/]
  const types = kinds.filter((_, i) => kindsFound[i].test(query))
  const total = Number(query.match(/(\d+)\s*分/)?.[1]) || null
  const equal = Number(query.match(/各\s*(\d+)\s*(道|题)/)?.[1])
  const count =
    Number(query.match(/(?:共|合计|总计)\s*(\d+)\s*(?:道|题)/)?.[1]) ||
    equal * types.length ||
    [...query.matchAll(/(\d+)\s*(道|题)/g)].reduce((sum, m) => sum + Number(m[1]), 0) ||
    null
  const fields = {
    question_types: types,
    question_count: count && count <= 100 ? count : null,
    total_score: total && total <= 10000 ? total : null,
  }
  return {
    ...fields,
    empty_fields: Object.entries(fields)
      .filter(([, v]) => !v || (Array.isArray(v) && !v.length))
      .map(([k]) => k),
  }
}

function fromInput(data: PaperInput, created = now(), previous?: PaperDetail): PaperDetail {
  return {
    ...data,
    id: previous?.id ?? id(),
    share_token: previous?.share_token ?? id(),
    created_at: previous?.created_at ?? created,
    updated_at: created,
    questions: data.questions.map((q) => ({ ...q, id: id() })),
    question_count: data.questions.length,
    total_score: sumScore(data.questions),
  }
}

function draft(title: string, subject: string, overrides: Partial<ExamConfig>, created: string) {
  const count = Math.min(100, Math.max(1, overrides.question_count || 4))
  const types = overrides.question_types?.length ? overrides.question_types : kinds
  const config: ExamConfig = {
    document_ids: overrides.document_ids || [],
    question_types: types.slice(0, count),
    question_count: count,
    total_score: Math.max(count, overrides.total_score || 100),
    extra: overrides.extra || '',
    question_counts: overrides.question_counts,
  }
  return fromInput({ title, subject, config, questions: generate(config) }, created)
}

export const papers = table<PaperDetail>('papers', () =>
  [
    ['新员工入职考核', '员工手册'],
    ['年假与调休规则测验', '考勤制度'],
    ['入职第一周培训', '信息安全与制度'],
  ].map(([title, subject], i) =>
    draft(title, subject, { document_ids: documents[i] ? [documents[i].id] : [] }, now(2 + i * 6)),
  ),
)
export function makePaper(title: string, subject: string, config: Partial<ExamConfig>): PaperDetail {
  const paper = draft(title, subject, config, now())
  papers.unshift(paper)
  return paper
}

function sumScore(rows: { score: number }[]) {
  return Number(rows.reduce((sum, q) => sum + q.score, 0).toFixed(8))
}
function grade(q: ExamQuestion, answer: string | string[]) {
  if (q.question_type === 'multiple_choice') {
    const chosen = [...new Set(answer)].sort().join('')
    if (chosen === q.correct_answer) return q.score
    return chosen && [...chosen].every((c) => q.correct_answer.includes(c)) ? q.score / 2 : 0
  }
  // 与服务端演示模式相同，简答仅核对参考答案，不调用模型。
  return typeof answer === 'string' && answer.trim() === q.correct_answer ? q.score : 0
}

function submit(paper: PaperDetail, data: Submission, when = now()): ResultDetail {
  const answers = new Map(data.answers.map((a) => [a.question_id, a.answer]))
  const questions = paper.questions.map((q) => {
    const student_answer = answers.get(q.id!) ?? ''
    return {
      id: q.id!,
      question_text: q.question_text,
      question_type: q.question_type,
      options: q.options,
      student_answer,
      correct_answer: q.correct_answer,
      score: grade(q, student_answer),
      full_score: q.score,
    }
  })
  return {
    id: id(),
    exam_id: paper.id,
    exam_name: paper.title,
    student_name: data.student_name,
    department: data.department,
    submit_time: when,
    questions,
    full_score: paper.total_score,
    score: sumScore(questions),
  }
}

export const results = table<ResultDetail>('results', () => {
  const names = ['齐舒', '夏雨晴', '陈思远', '沈星野', '陆溪', '顾秋', '唐宁', '吴越']
  const groups = ['产品部', '运营部', '研发部', '数据部']
  return papers.flatMap((paper, i) =>
    names.map((student_name, j) =>
      submit(
        paper,
        {
          student_name,
          department: groups[j % groups.length],
          answers: paper.questions.map((q, k) => {
            let answer: string | string[] =
              q.question_type === 'multiple_choice' ? [...q.correct_answer] : q.correct_answer
            if (j === 2 || j === 5) answer = k === j % 4 ? '' : answer
            else if (j === 3 && k === 1) answer = q.correct_answer.slice(0, 1).split('')
            else if (j === 6 && k > 1) answer = ''
            return { question_id: q.id!, answer }
          }),
        },
        now(i * 6 + j * 0.24),
      ),
    ),
  )
})

function csv(rows: ResultDetail[]) {
  const width = Math.max(0, ...rows.map((r) => r.questions.length))
  const header = [
    '姓名',
    '部门',
    '考试',
    '提交时间',
    '满分',
    '总分',
    ...Array.from({ length: width }, (_, i) => '第' + (i + 1) + '题得分'),
  ]
  const lines = rows.map((r) => [
    r.student_name,
    r.department,
    r.exam_name,
    r.submit_time,
    r.full_score,
    r.score,
    ...r.questions.map((q) => q.score),
    ...Array(width - r.questions.length).fill(''),
  ])
  function quote(cell: string | number) {
    const raw = String(cell)
    const safe = /^\s*[=+@-]/.test(raw.normalize('NFKC')) ? "'" + raw : raw
    return '"' + safe.replaceAll('"', '""') + '"'
  }
  return new Response(
    '\uFEFF' + [header, ...lines].map((line) => line.map(quote).join(',')).join('\r\n'),
    { headers: { 'Content-Type': 'text/csv;charset=utf-8' } },
  )
}

function shared(token: string, c: Context) {
  const paper = papers.find((p) => p.share_token === token)
  if (!paper) return fail('分享链接无效或试卷已删除', 404, 'NOT_FOUND')
  if (c.method === 'GET') {
    const { title, subject } = paper
    return json({
      exam: { title, subject, duration_minutes: 60 },
      questions: paper.questions.map(({ id, question_type, question_text, options, score }) => ({
        id,
        question_type,
        question_text,
        options,
        score,
      })),
    })
  }
  const data = c.body as Submission
  if (
    results.some(
      (r) =>
        r.exam_id === paper.id &&
        r.student_name === data.student_name &&
        r.department === data.department,
    )
  ) {
    return fail('该姓名和部门已交卷，请勿重复提交', 409, 'EXAM_ALREADY_SUBMITTED')
  }
  if (data.answers.some((a) => !paper.questions.some((q) => q.id === a.question_id)))
    return fail('题目与当前试卷不一致，请刷新后重新作答', 422, 'QUESTION_MISMATCH')
  const result = submit(paper, data)
  results.unshift(result)
  return json({
    result_id: result.id,
    score: result.score,
    full_score: result.full_score,
    questions: result.questions.map(({ id, score }) => ({ id, score })),
  })
}

export function exams(c: Context): Response | undefined {
  const { path, method, q, body, signal } = c
  const match = path.match(/^\/share\/exams\/([^/]+)(\/submit)?$/)
  if (match && (match[2] ? method === 'POST' : method === 'GET')) return shared(match[1], c)
  const route = path.match(/^\/exam-management\/(papers|results)(?:\/([^/]+))?$/)
  if (!route) return
  const [, kind, key] = route
  const search = q.get('search')?.trim().toLowerCase() || ''
  if (kind === 'results') {
    const rows = results.filter(
      (r) =>
        (!q.get('exam_id') || r.exam_id === q.get('exam_id')) &&
        (!q.get('department') || r.department === q.get('department')) &&
        [r.exam_name, r.student_name].some((s) => s.toLowerCase().includes(search)),
    )
    if (method === 'GET' && key === 'export') return csv(rows)
    if (!key && method === 'GET') return json(paginate(rows, q))
    const index = results.findIndex((r) => r.id === key)
    if (index < 0) return fail('未找到成绩', 404, 'NOT_FOUND')
    if (method === 'GET') return json(results[index])
    if (method === 'DELETE') {
      results.splice(index, 1)
      return new Response(null, { status: 204 })
    }
    return
  }
  if (method === 'POST' && key === 'parse-intent') {
    const response = JSON.stringify(parseExamIntent(body.requirement_text))
    return stream(
      [
        { event: 'delta', data: { text: response } },
        { event: 'final', data: { response } },
        { event: 'done', data: {} },
      ],
      signal,
    )
  }
  if (method === 'POST' && key === 'generate') {
    const config = body as ExamConfig
    if (
      !config.document_ids.every((doc) =>
        documents.some((d) => d.id === doc && d.processing_status === 'completed'),
      )
    )
      return fail('仅可选择已处理完成的文档', 404, 'MATERIAL_NOT_FOUND')
    const questions = generate(config)
    const stats = {
      questions,
      parsed_count: questions.length,
      failed_blocks: 0,
      material_missing: !config.document_ids.length,
    }
    const lines = questions.map((q, i) => i + 1 + '. ' + q.question_text + '\n')
    return stream(
      [
        ...lines.map((text) => ({ event: 'delta', data: { text } })),
        { event: 'artifact', data: { kind: 'content_check', stats } },
        { event: 'final', data: { response: lines.join('') } },
        { event: 'done', data: {} },
      ],
      signal,
    )
  }
  if (!key && method === 'GET')
    return json(
      paginate(
        papers.filter((p) => [p.title, p.subject].some((s) => s.toLowerCase().includes(search))),
        q,
      ),
    )
  const index = papers.findIndex((p) => p.id === key)
  if (key && index < 0) return fail('未找到试卷', 404, 'NOT_FOUND')
  if (key && method === 'GET') return json(papers[index])
  if (key && method === 'DELETE') {
    papers.splice(index, 1)
    return new Response(null, { status: 204 })
  }
  if (key ? method === 'PUT' : method === 'POST') {
    const input = body as PaperInput
    if (
      input.questions.some(
        (q) =>
          q.question_type.endsWith('_choice') &&
          (q.options.length < 2 ||
            [...q.correct_answer].some(
              (letter) => !'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.slice(0, q.options.length).includes(letter),
            )),
      )
    )
      return fail('选择题参考答案与选项不匹配', 422)
    const paper = fromInput(input, now(), papers[index])
    if (key) papers[index] = paper
    else papers.unshift(paper)
    return json(paper, key ? 200 : 201)
  }
}
