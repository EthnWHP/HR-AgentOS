// 演示请求返回真实前端消费的 SSE。只读和确认动作都使用其他业务页的记录。
import type { AgentArtifact, AgentCard, AgentField, AgentMessage } from '../src/api/agent'
import type { KnowledgeSources } from '../src/api/types'
import { labels, type ExamConfig } from '../src/api/exams'
import { table, id, now, json, fail, stream, type Context } from './core'
import { exams, makePaper, papers, parseExamIntent } from './exams'
import { interviews } from './interview'
import { addMessage, answer, conversations, documents, messages } from './knowledge'
import {
  criteria,
  evaluations,
  generateCriteria,
  generateJD,
  generatePlan,
  jobs,
  makeEvaluation,
  parseRequirements,
  plans,
  recruit,
  saveCriteria,
  saveJob,
  savePlan,
} from './recruit'

type Values = Record<string, unknown>
interface Pending {
  thread: string
  card: AgentCard
}
interface Reply {
  text: string
  listing?: boolean
  card?: AgentCard
  sources?: KnowledgeSources
  artifacts?: AgentArtifact[]
}
const pending = table<Pending>('pendingAgent', () => [])
export const submissions = table<{
  id: string
  conversation_id: string
  subject: string
  created_at: string
  status: 'submitted'
}>('agentSubmissions', () => [])

function field(
  name: string,
  label: string,
  kind: AgentField['kind'] = 'text',
  required = true,
  options?: AgentField['options'],
): AgentField {
  return { name, label, kind, required, options }
}

function merge(card: AgentCard, updates: Values) {
  for (const f of card.fields) {
    if (f.kind === 'file' || !Object.hasOwn(updates, f.name)) continue
    const value = updates[f.name]
    card.values[f.name] = typeof value === 'string' ? value.trim() : value
  }
  card.missing_fields = card.fields
    .filter((f) => f.required && !String(card.values[f.name] ?? '').trim())
    .map((f) => f.name)
  return card
}
function confirm(
  type: string,
  title: string,
  description: string,
  fields: AgentField[],
  values: Values,
): Reply {
  const card = merge(
    { type, title, description, fields, values: {}, digest: id(), missing_fields: [] },
    values,
  )
  const needed = fields.filter((f) => card.missing_fields.includes(f.name)).map((f) => f.label)
  return {
    card,
    text: needed.length
      ? '请补充' + needed.join('、') + '，再核对并确认。'
      : '请核对以下信息，确认后继续。',
  }
}

function recent(thread: string, kind: AgentArtifact['kind']) {
  for (let i = messages.length - 1; i >= 0; i--) {
    const row = messages[i] as AgentMessage
    if (row.conversation_id !== thread) continue
    const result = row.context.artifacts?.find((a) => a.kind === kind)
    if (result) return result.id
  }
}

function supplement(active: AgentCard, text: string): Reply {
  if (active.type === 'jd' && !/[?？]|多少|如何|怎么|是否|不要/.test(text)) {
    const parsed = parseRequirements(text)
    parsed.salary ||= text.match(/保密|\d+(?:\.\d+)?\s*[kK万元]/)?.[0] ?? ''
    const changes: Values = {}
    for (const key of active.missing_fields) {
      const value = parsed[key as keyof typeof parsed]
      if (value) changes[key] = value
    }
    const filled = active.fields.filter((f) => changes[f.name]).map((f) => f.label)
    if (filled.length) {
      merge(active, changes)
      return { card: active, text: '已补填' + filled.join('、') + '。请核对确认卡，提交后再生成。' }
    }
  }
  return {
    card: active,
    text:
      active.type === 'email'
        ? '仍保留原邮件草稿，尚未发送。请在卡片核对并修改后点击确认发送，或输入「重新起草邮件」另写一封。'
        : '请检查下方卡片。只有点击确认按钮才会提交。',
  }
}

function prepare(thread: string, text: string): Reply {
  const q = text.normalize('NFKC').toLowerCase().replace(/\s+/g, '')
  const first = q.split(/[,;。!?]/, 1)[0]
  if (/^(?:请|我|现在|暂时|先|还是)*(?:不要|不用|别|暂不|不必|取消确认|不需要|不想)/.test(q))
    return { text: '未执行任何操作。' }
  const latestJob = recent(thread, 'jd')
  const job =
    jobs.find((j) => q.includes(j.id)) ??
    jobs.find((j) => j.id === latestJob && q.includes(j.title)) ??
    jobs.find((j) => q.includes(j.title)) ??
    jobs.find((j) => j.id === latestJob)
  if (
    /邮件|面试邀[约请]|email|感谢信|拒信|offer|(?:录用|笔试|考试)通知/.test(q) &&
    /写|拟|起草|准备|生成|发|寄给/.test(q) &&
    !/取消|不要|不发/.test(q)
  ) {
    const name = job?.title || '数据分析师'
    const [subject, content] = /婉拒|拒信|未通过|不录用|淘汰/.test(q)
      ? ['应聘结果反馈', '很遗憾，本次未能进入下一环节。祝您求职顺利！']
      : /录用|录取|offer/.test(q)
        ? ['录用通知', '录用岗位及后续安排为【待补充】。请回复确认。']
        : /考试|笔试|测评/.test(q)
          ? ['笔试邀请', '笔试时间与参与方式为【待补充】。请回复确认。']
          : [
              '面试邀请',
              '我们希望邀请您参加一次线上面试，了解您在项目中的实际贡献。请回复本周方便的两个时间段，我们会再与您确认时间及参会方式。',
            ]
    return confirm(
      'email',
      '邮件草稿',
      '模拟发件人 hr@example.com。确认后只产生演示记录，不会向收件人发送邮件。',
      [
        field('recipient_email', '收件人邮箱'),
        field('subject', '主题'),
        field('body', '正文', 'textarea'),
      ],
      {
        recipient_email:
          text.split('@').length === 2 ? (text.match(/[\w.+-]+@[\w.-]+\.\w+/)?.[0] ?? '') : '',
        subject: '青禾科技 · ' + name + '岗位' + subject,
        body: '您好！\n\n感谢您应聘青禾科技的' + name + '岗位。' + content + '\n\n青禾科技招聘团队',
      },
    )
  }
  const policy =
    /制度|手册|知识库|公司规定|试用期|转正|年假|调休|报销|借用|请假|津贴|餐补|哪些材料|审批|投影仪|培训|考勤|门禁|会议室|面试评价|访客|招聘需求|打卡|工位|附上|还需要|谁批准|如何归还/.test(
      q,
    )
  if (policy && /如何|怎么|什么|哪些|多久|谁|是否|需要|\?/.test(q) && !/出题|试卷/.test(q))
    return answer(text, null, thread)
  // 首句为招聘请求时，后文职责中的“筛选简历”“优化”不改变任务。
  const create =
    /招聘|招募|诚聘|招一|招个|生成.*jd|新建.*岗位/.test(first) &&
    !/删|移除|修改|调整|编辑|优化|列出|查看|有哪|列表|查询|筛选|面试|试卷|制度/.test(first)
  if (
    !create &&
    /删|移除|清空|修改|改写|改为|改成|调整|优化|更新|编辑/.test(q) &&
    /岗位|职位|jd|评分标准|简历|候选人|试卷|面试方案|薪资|月薪/.test(q)
  ) {
    const deleting =
      /删|移除|清空/.test(q) &&
      !/(?:jd|岗位|职位|标准)(?:中|里|内)|要求|职责|学历|薪资|权重|维度/.test(q)
    const standard = /评分标准/.test(q)
    const scope =
      deleting && /试卷/.test(q)
        ? '试卷'
        : deleting && /面试方案/.test(q)
          ? '面试方案'
          : deleting && /简历|候选人/.test(q)
            ? '简历评价'
            : standard
              ? '评分标准'
              : '岗位'
    if (deleting && standard) return { text: '请在岗位管理中更新评分标准，历史版本将保留。' }
    const below = scope === '简历评价' ? Number(q.match(/低于(\d+(?:\.\d+)?)分?/)?.[1]) : 0
    const entries = catalog(scope).filter(
      (r) => !below || evaluations.some((e) => e.id === r.value && e.total_score < below),
    )
    if (!entries.length) return { text: '未找到匹配的' + scope + '记录。' }
    if (deleting && (below || /批量|全部|所有|清空/.test(q))) {
      return confirm(
        'delete',
        '删除' + scope,
        '共匹配 ' + entries.length + ' 条模拟记录。请核对所选记录，确认后删除。',
        [field('target_ids', '删除对象', 'multiselect', true, entries)],
        { target_ids: below || /全部|所有|清空/.test(q) ? entries.map((r) => r.value) : [] },
      )
    }
    const selected =
      entries.find((r) => q.includes(r.value)) ??
      entries.find((r) => r.value === job?.id) ??
      (entries.length === 1 ? entries[0] : undefined)
    const fields = [field('target_id', deleting ? '删除对象' : '目标' + scope, 'select', true, entries)]
    if (!deleting) fields.push(field('instruction', '修改要求', 'textarea'))
    return confirm(
      deleting ? 'delete' : standard ? 'edit_criteria' : 'edit_jd',
      (deleting ? '删除' : '修改') + scope,
      deleting
        ? '请核对所选模拟记录，删除后需重置演示才能恢复初始数据。'
        : '演示将把修改要求补充到正文，确认后可从岗位管理查看。',
      fields,
      { target_id: selected?.value ?? '', instruction: text },
    )
  }
  if (
    !create &&
    /列出|查看|有哪|有多少|列表|显示|查询/.test(q) &&
    /jd|岗位|职位|简历|候选人|试卷|面试方案/.test(q)
  ) {
    const scope = /试卷/.test(q)
      ? '试卷'
      : /面试/.test(q)
        ? '面试方案'
        : /简历|候选人/.test(q)
          ? '简历评价'
          : '岗位'
    const entries = catalog(scope)
    return {
      listing: true,
      text:
        '共 ' +
        entries.length +
        ' 条' +
        scope +
        '记录。\n\n' +
        entries
          .slice(0, 10)
          .map((r, i) => i + 1 + '. ' + r.label)
          .join('\n'),
    }
  }
  if (!create && /试卷|出题|组卷|考卷|出卷|测验|单选题|多选题/.test(q)) {
    const choices = Object.entries(labels).map(([value, label]) => ({ value, label }))
    const { question_types, question_count, total_score } = parseExamIntent(text)
    const materials = documents
      .filter((d) => d.processing_status === 'completed')
      .map((d) => ({ value: d.id, label: d.file_name }))
    return confirm(
      'exam',
      '确认出题并保存试卷',
      '请核对题型和分值，可勾选最多 10 份材料和 1 份面试方案。演示使用合成题库。',
      [
        field('title', '试卷名称'),
        field('subject', '考试科目'),
        field('question_types', '题型', 'multiselect', true, choices),
        field('question_count', '总题数', 'number'),
        field('total_score', '总分', 'number'),
        field('document_ids', '出题材料', 'multiselect', false, materials),
        field('plan_id', '参考面试方案', 'select', false, catalog('面试方案')),
        field('extra', '出题要求', 'textarea', false),
      ],
      {
        title: '',
        subject: '',
        question_types,
        question_count,
        total_score,
        document_ids: [],
        plan_id: '',
        extra: '',
      },
    )
  }
  if (!create && /面试方案|面试计划|面试提纲|面试题|安排面试|准备面试/.test(q)) {
    const options = catalog('简历评价').filter(
      (o) => evaluations.find((e) => e.id === o.value)?.status !== 'rejected',
    )
    return confirm(
      'interview',
      '确认面试方案',
      '确认后将候选人标为面试并保存方案，已有方案将被替换。不会安排会议或发送邀请。',
      [field('resume_evaluation_id', '候选人', 'select', true, options)],
      { resume_evaluation_id: recent(thread, 'resume_evaluation') ?? '' },
    )
  }
  if (!create && /筛选|筛简历|评分简历|上传简历|简历评|评估简历/.test(q)) {
    const options = jobs
      .filter((j) => j.has_criteria && j.status !== 'archived')
      .map((j) => {
        const version =
          criteria.find((c) => c.job_description_id === j.id && c.status === 'active')?.version ?? 1
        return { value: j.id, label: j.title + ' · 标准 v' + version + ' · ' + j.id.slice(0, 8) }
      })
    return confirm(
      'resume',
      '确认简历评分',
      '请选择有启用标准的岗位并附上一份合成简历。演示仅展示样例评分，不解析个人文件。',
      [
        field('job_description_id', '目标岗位', 'select', true, options),
        field('file', '简历文件', 'file'),
      ],
      { job_description_id: job?.id ?? '' },
    )
  }
  if (create || /招聘|招募|诚聘|招一|jd|职位描述|岗位说明|岗位需求|岗位职责|生成评分标准/.test(q)) {
    return confirm(
      'jd',
      '确认招聘需求',
      '确认后将依次生成并保存岗位 JD 和评分标准。若原始要求与表单有冲突，以五项确认值为准。',
      [
        field('job_title', '岗位名称'),
        field('location', '工作地点'),
        field('salary', '薪资范围'),
        field('experience', '工作经验'),
        field('education', '学历要求'),
        field('extra', '其他要求', 'textarea', false),
      ],
      { ...parseRequirements(text), extra: text },
    )
  }
  if (policy) return answer(text, null, thread)
  return {
    text: '当前为离线演示。可以试试「上海招聘数据分析师，3 年经验，本科，请生成 JD 和评分标准」「筛选一份简历」「生成面试方案」「起草面试邀请邮件」「查询转正制度」或「出一份培训试卷」。',
  }
}

function chatReply(thread: string, text: string, active?: AgentCard): Reply {
  const reply = prepare(thread, text)
  if (!active || /另起|另外|重新|下一[个件]|再(?:帮我)?(?:写|出|做|生成|起草)/.test(text)) return reply
  // 只读查询保留原卡。补充信息只能填空，不能覆盖已编辑的值或触发提交。
  if (reply.sources || reply.listing) return { ...reply, card: active }
  if (
    reply.card &&
    reply.card.type !== active.type &&
    !(reply.card.type === 'edit_jd' && active.type === 'jd')
  )
    return reply
  return supplement(active, text)
}
function catalog(scope: string) {
  if (scope === '试卷')
    return papers.map((p) => ({
      value: p.id,
      label: p.title + ' · ' + p.question_count + ' 题 · ' + p.id.slice(0, 8),
    }))
  if (scope === '面试方案')
    return plans.map((p) => {
      const e = evaluations.find((item) => item.id === p.resume_evaluation_id)
      return { value: p.id, label: [e?.job_title, e?.candidate_name, p.id.slice(0, 8)].join(' · ') }
    })
  if (scope === '简历评价')
    return evaluations.map((e) => ({
      value: e.id,
      label: [e.candidate_name, e.job_title, e.total_score + ' 分', e.id.slice(0, 8)].join(' · '),
    }))
  return jobs.map((j) => ({ value: j.id, label: [j.title, j.location, j.id.slice(0, 8)].join(' · ') }))
}

function execute(thread: string, card: AgentCard, c: Context): Reply | Response {
  const values = card.values
  const get = (key: string) => String(values[key] ?? '')
  const stale = () => fail('关联记录已变更，请重新发起任务。', 409, 'RESOURCE_CHANGED')
  if (card.missing_fields.some((f) => f !== 'file' || !c.body.file))
    return fail('请填写全部必填字段。', 422, 'MISSING_FIELDS')
  if (card.type === 'jd') {
    const title = get('job_title')
    const content = generateJD(
      [
        '职位：' + title,
        '工作地点：' + get('location'),
        '薪资范围：' + get('salary'),
        '工作经验：' + get('experience'),
        '学历要求：' + get('education'),
        '其他要求：' + get('extra'),
      ].join('\n'),
    )
    const job = saveJob({
      title,
      location: get('location'),
      salary: get('salary'),
      experience: get('experience'),
      education: get('education'),
      content,
    })
    const rule = saveCriteria(job.id, generateCriteria(title))
    return {
      text: content + '\n\n---\n\n' + rule.content,
      artifacts: [
        { kind: 'jd', id: job.id, title },
        {
          kind: 'scoring_criteria',
          id: rule.id,
          title: title + ' · 评分标准 v' + rule.version,
          stats: { job_id: job.id, total_score: 100 },
        },
      ],
    }
  }
  if (card.type === 'resume') {
    const job = jobs.find(
      (j) => j.id === get('job_description_id') && j.has_criteria && j.status !== 'archived',
    )
    if (!job) return stale()
    const record = makeEvaluation(job.id)
    return {
      text:
        '离线示例，' +
        record.candidate_name +
        ' 的简历评分为 ' +
        record.total_score +
        ' 分，使用「' +
        job.title +
        '」标准 v' +
        record.criteria_version +
        '。当前为待定，请核对简历与评分依据后决定是否进入面试。',
      artifacts: [
        {
          kind: 'resume_evaluation',
          id: record.id,
          title: record.candidate_name + ' · ' + job.title,
          stats: { job_description_id: job.id, total_score: record.total_score },
        },
      ],
    }
  }
  if (card.type === 'interview') {
    const person = evaluations.find(
      (e) => e.id === get('resume_evaluation_id') && e.status !== 'rejected',
    )
    if (!person) return stale()
    person.status = 'interview'
    person.updated_at = now()
    const plan = savePlan(person.id, generatePlan(person))
    return {
      text: plan.content,
      artifacts: [
        {
          kind: 'interview_plan',
          id: plan.id,
          title: person.candidate_name + ' · ' + person.job_title,
          stats: { resume_evaluation_id: person.id, question_count: plan.question_count },
        },
      ],
    }
  }
  if (card.type === 'exam') {
    const config = values as unknown as ExamConfig
    if (
      !config.document_ids.every((doc) =>
        documents.some((d) => d.id === doc && d.processing_status === 'completed'),
      ) ||
      (get('plan_id') && !plans.some((p) => p.id === get('plan_id')))
    )
      return stale()
    const { question_types, question_count, total_score, document_ids, extra } = config
    const paper = makePaper(get('title'), get('subject'), {
      question_types,
      question_count,
      total_score,
      document_ids,
      extra: [get('subject'), extra, get('plan_id') && '面试安排与面试评价'].filter(Boolean).join('。'),
    })
    return {
      text:
        paper.questions.map((question, i) => i + 1 + '. ' + question.question_text).join('\n') +
        '\n\n试卷已保存，共 ' +
        paper.question_count +
        ' 题，满分 ' +
        paper.total_score +
        ' 分。请核对内容后再分享。',
      artifacts: [
        {
          kind: 'exam',
          id: paper.id,
          title: paper.title,
          stats: { question_count: paper.question_count, total_score: paper.total_score },
        },
      ],
    }
  }
  if (card.type === 'email') {
    const entry = {
      id: id(),
      conversation_id: thread,
      subject: get('subject'),
      created_at: now(),
      status: 'submitted' as const,
    }
    submissions.unshift(entry)
    return {
      text: '已记录模拟提交，未向任何收件人发送邮件。',
      artifacts: [
        {
          kind: 'email_submission',
          id: entry.id,
          title: entry.subject,
          stats: {
            status: entry.status,
            sender: 'hr@example.com',
            recipient_email: get('recipient_email'),
          },
        },
      ],
    }
  }
  const key = get('target_id')
  if (card.type === 'delete') {
    const scope = card.title.slice(2)
    const ids = Array.isArray(values.target_ids) ? values.target_ids : [key]
    const targets = catalog(scope).filter((r) => ids.includes(r.value))
    if (
      !targets.length ||
      targets.length !== ids.length ||
      !targets.every((t) =>
        card.fields[0].options?.some((o) => o.value === t.value && o.label === t.label),
      )
    )
      return stale()
    // 在修改数组前核对全部目标和关联面试，避免批量操作只删除一部分。
    if (scope === '简历评价' && interviews.some((i) => ids.includes(i.resume_evaluation_id)))
      return fail('所选简历已关联面试，请先处理面试记录或取消勾选该简历', 409, 'INTERVIEW_EXISTS')
    const api = scope === '试卷' ? exams : recruit
    const base =
      scope === '试卷'
        ? '/exam-management/papers/'
        : scope === '面试方案'
          ? '/interview-plans/'
          : scope === '简历评价'
            ? '/resume-evaluations/'
            : '/job-descriptions/'
    for (const target of targets) {
      const result = api({ ...c, path: base + target.value, method: 'DELETE', body: {} })
      if (!result?.ok) return result ?? stale()
    }
    return {
      text: '已删除 ' + targets.length + ' 条' + scope + '模拟记录。',
      artifacts: targets.map((r) => ({ kind: 'deleted', id: r.value, title: r.label })),
    }
  }
  const job = jobs.find((j) => j.id === key)
  if (!job) return stale()
  if (card.type === 'edit_criteria') {
    const rule = saveCriteria(job.id, generateCriteria(job.title, get('instruction')))
    return {
      text: '已保存评分标准的新版本。',
      artifacts: [
        {
          kind: 'scoring_criteria',
          id: rule.id,
          title: job.title + ' · 评分标准 v' + rule.version,
          stats: { job_id: job.id, total_score: 100 },
        },
      ],
    }
  }
  const instruction = get('instruction')
  const salary = /薪资|月薪|工资|薪酬/.test(instruction) && parseRequirements(instruction).salary
  if (salary) {
    job.salary = salary
    const line = /(?:薪资(?:范围)?|月薪|工资|薪酬)[：: ]+[^\n，。；|]+/
    job.content = line.test(job.content)
      ? job.content.replace(line, '薪资范围：' + salary)
      : job.content + '\n- 薪资范围：' + salary
  } else job.content += '\n\n## 补充要求\n' + instruction
  job.updated_at = now()
  return {
    text: '已保存更新后的岗位说明。\n\n' + job.content,
    artifacts: [{ kind: 'jd', id: job.id, title: job.title }],
  }
}

export function agent(c: Context): Response | undefined {
  if (c.method === 'DELETE' && /^\/conversations\/[^/]+$/.test(c.path)) {
    const index = pending.findIndex((row) => c.path === '/conversations/' + row.thread)
    if (index >= 0) pending.splice(index, 1)
    return // 由 knowledge.ts 继续删除会话与消息。
  }
  const pendingId = c.path.match(/^\/conversations\/([^/]+)\/pending-confirmation$/)?.[1]
  const chat = c.path === '/agent/chat',
    mail = c.path === '/agent/send-email'
  if (!pendingId && !(c.method === 'POST' && (chat || mail || c.path === '/agent/resume'))) return
  const thread = String(pendingId || (chat ? c.body.conversation_id : c.body.thread_id))
  if (!conversations.some((t) => t.id === thread && t.source === 'workbench'))
    return fail('会话不存在', 404)
  const existing = pending.find((row) => row.thread === thread)
  const active = existing?.card
  const conflict = () => fail('该确认已处理，请刷新查看。', 409, 'CONFIRMATION_DUPLICATE')
  if (pendingId) {
    if (c.method === 'PATCH') {
      if (!active || c.body.digest !== active.digest) return conflict()
      merge(active, c.body.values)
    } else if (c.method !== 'GET') return
    return json({
      thread_id: thread,
      card: active ?? null,
      values: active?.values,
      missing_fields: active?.missing_fields,
    })
  }
  let reply: Reply | Response
  let question: string
  if (chat) {
    question = String(c.body.message ?? '').trim()
    if (!question) return fail('请输入消息', 422)
    reply = chatReply(thread, question, active)
  } else {
    const value = mail
      ? c.body
      : typeof c.body.value === 'string'
        ? JSON.parse(c.body.value)
        : c.body.value
    if (!active || active.digest !== value?.digest || mail !== (active.type === 'email'))
      return conflict()
    question = mail ? '确认并发送邮件' : '确认 · ' + active.title
    reply = execute(thread, merge(active, value), c)
    if (reply instanceof Response) return reply
  }
  if (existing) pending.splice(pending.indexOf(existing), 1)
  const { card, text, sources, artifacts = [] } = reply
  if (card) pending.push({ thread, card })
  const saved = artifacts.length > 0
  addMessage(thread, 'user', question)
  const message_id = addMessage(thread, 'assistant', text, { ...sources, saved, artifacts })
  const frames: { event: string; data: object }[] = []
  const push = (event: string, payload: object = {}) =>
    frames.push({ event, data: { ...payload, thread_id: thread, seq: frames.length + 1 } })
  push('meta', { stream: 'agent', conversation_id: thread })
  const progress = { node: chat ? 'prepare' : 'execute', step: chat ? '识别需求' : '保存模拟记录' }
  push('progress', { ...progress, status: 'running' })
  if (sources) push('sources', sources)
  for (const part of text.match(/[\s\S]{1,14}/gu) ?? []) push('delta', { text: part })
  for (const item of artifacts) push('artifact', item)
  if (card && card !== active) push('interrupt', { payload: { card } })
  push('progress', { ...progress, status: 'done' })
  push('final', {
    message_id,
    response: text,
    artifacts,
    saved,
    requires_confirmation: !!card,
    abandoned: !!(chat && active && card !== active),
  })
  push('done')
  return stream(frames, c.signal)
}
