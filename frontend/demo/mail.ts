// 合成收件箱复用工作台的附件和评价接口。助手发件权限与收件邮箱独立。
import type { Attachment, Mailbox, MailLog, MailSettings } from '../src/api/mailboxes'
import { table, id, now, json, fail, paginate, type Context } from './core'
import { jobs, evaluations, criteria } from './recruit'

type StoredAttachment = Attachment & { original: string }
function summary(row: StoredAttachment): Attachment {
  const item: Attachment & { original?: string } = { ...row }
  delete item.original
  if (item.evaluation_id && !evaluations.some((e) => e.id === item.evaluation_id))
    item.evaluation_id = null
  return item
}
type FetchEntry = MailLog & { config_id: string }
const connected = '已模拟 IMAP 与 SMTP 连接，未访问外部邮箱'
export const mailboxes = table<Mailbox>('mailboxes', () => [
  {
    id: id(),
    email: 'hr@example.com',
    imap_host: 'imap.example.com',
    imap_security: 'ssl',
    imap_port: 993,
    smtp_host: 'smtp.example.com',
    smtp_security: 'ssl',
    smtp_port: 465,
    enabled: true,
    auto_fetch: false,
    interval_minutes: 30,
    keywords: ['应聘', '求职', '简历'],
    job_titles: [...new Set(evaluations.slice(0, 16).map((r) => r.job_title))].slice(0, 10),
    use_default: false,
    connection_status: 'connected',
    connection_message: connected,
    last_test_at: now(1),
    last_fetch_at: now(1),
    created_at: now(60),
    updated_at: now(1),
  },
])

// 已抓取的 16 份附件对应同一批业务评价。删除评价时仍可查看当时的合成原件。
export const attachments = table<StoredAttachment>('mail-attachments', () =>
  evaluations.slice(0, 16).map((row) => ({
    id: id(),
    config_id: mailboxes[0].id,
    filename: row.filename,
    subject: '应聘 ' + row.job_title + ' · ' + row.candidate_name,
    created_at: row.created_at,
    status: 'evaluated',
    evaluation_id: row.id,
    job_title: row.job_title,
    error: '',
    original: row.resume_text,
  })),
)

function entry(
  config_id: string,
  created_at: string,
  found: number,
  saved: number,
  failed = 0,
): FetchEntry {
  return {
    id: id(),
    config_id,
    created_at,
    trigger: 'manual',
    status: failed ? 'partial' : 'success',
    found,
    scanned: found,
    duplicates: found - saved,
    skipped: 0,
    saved,
    evaluated: saved - failed,
    failed,
    by_type: saved ? { txt: saved } : {},
    message: !found
      ? '没有符合关键词的模拟邮件'
      : failed
        ? '请核对岗位与标准后重试评分'
        : saved
          ? '合成简历已保存并完成评分'
          : '已处理过的邮件不会重复生成评价',
  }
}
export const logs = table<FetchEntry>('mail-logs', () => [
  entry(mailboxes[0].id, now(1), 16, 6),
  entry(mailboxes[0].id, now(7), 10, 10),
])

function save(input: Context['body'], box?: Mailbox) {
  // 只复制公开字段。即使输入了密码，也不会出现在模拟存储、响应和日志里。
  const fields: MailSettings = {
    email: input.email.toLowerCase(),
    imap_host: input.imap_host,
    imap_port: input.imap_port,
    imap_security: input.imap_security,
    smtp_host: input.smtp_host,
    smtp_port: input.smtp_port,
    smtp_security: input.smtp_security,
    keywords: input.keywords,
    job_titles: input.job_titles,
    interval_minutes: input.interval_minutes,
    enabled: input.enabled,
    auto_fetch: input.auto_fetch,
    use_default: input.use_default,
  }
  if (box && box.email !== fields.email) return fail('更换邮箱地址请新建配置', 422)
  if (!box && mailboxes.some((m) => m.email === fields.email))
    return fail('该邮箱已配置，请编辑已有记录', 409)
  if (fields.auto_fetch && !fields.enabled) return fail('请先启用邮箱再开启定时抓取', 422)
  if (![fields.imap_host, fields.smtp_host].every((host) => /^[a-zA-Z0-9.:-]*$/.test(host)))
    return fail('请核对服务器地址', 422)
  const changed =
    !box ||
    (
      ['imap_host', 'imap_port', 'imap_security', 'smtp_host', 'smtp_port', 'smtp_security'] as const
    ).some((k) => fields[k] !== box[k])
  if (changed && !input.password?.trim()) return fail('演示中请填写任意示例授权码，勿输入真实密码', 422)
  const untested = { connection_status: 'untested' as const, connection_message: '', last_test_at: null }
  if (box) {
    Object.assign(box, fields, { updated_at: now() }, input.password ? untested : {})
    return json(box)
  }
  const created: Mailbox = {
    ...fields,
    ...untested,
    id: id(),
    last_fetch_at: null,
    created_at: now(),
    updated_at: now(),
  }
  mailboxes.unshift(created)
  return json(created, 201)
}

function latest() {
  return {
    subject: '应聘 数据分析师 · 简历 · 唐宁',
    sender: 'candidate@example.com',
    received_at: now(),
    filenames: ['唐宁-简历.txt'],
  }
}

function score(box: Mailbox, row: StoredAttachment) {
  const titles =
    box.job_titles.length === 1 ? box.job_titles : box.job_titles.filter((t) => row.subject.includes(t))
  const setError = (text: string) => {
    row.error = text
    row.status = 'failed'
  }
  if (titles.length !== 1) return setError('无法唯一匹配岗位，请核对邮箱配置中的岗位名称后重试')
  row.job_title = titles[0]
  const matching = jobs.filter((j) => j.status !== 'archived' && j.title === row.job_title)
  if (matching.length > 1) return setError('有多个同名岗位，请先处理重名岗位')
  const job = matching[0]
  const basis = criteria.find((c) => c.job_description_id === job?.id && c.status === 'active')
  if (!basis && !box.use_default) return setError('未找到启用的岗位标准，补充标准或允许通用量表后重试')
  // 与合成投递配套的分项依据。通用量表不新增业务岗位。
  const analyst = row.job_title.includes('数据分析')
  const metrics = [
    {
      name: '技能',
      max: 40,
      score: analyst ? 36 : 19,
      reason: analyst
        ? '使用 SQL 与 Python 复核订单，建议追问具体实现。'
        : '简历以数据分析为主，需要核对目标岗位的专项能力。',
    },
    {
      name: '工作经验',
      max: 30,
      score: analyst ? 28 : 14,
      reason: '简历列出四年工作经验，需核实相关项目周期。',
    },
    { name: '教育', max: 15, score: 10, reason: '提及本科学历，专业信息待核实。' },
    { name: '项目', max: 15, score: 12, reason: '搭建复购率看板，业务价值有待量化。' },
  ]
  const total = metrics.reduce((sum, metric) => sum + metric.score, 0)
  const evaluationId = id()
  evaluations.unshift({
    id: evaluationId,
    filename: row.filename,
    mode: 'demo',
    created_at: now(),
    updated_at: now(),
    candidate_name: '唐宁',
    work_years: 4,
    education: '本科',
    school: '',
    job_title: row.job_title,
    candidate_position: '数据分析师',
    resume_text: row.original,
    status: 'pending',
    job_description_id: job?.id ?? box.id,
    jd_content: job?.content ?? '',
    criteria_id: basis?.id ?? null,
    criteria_version: basis?.version ?? null,
    criteria_content:
      basis?.content ?? '通用评分标准 · 技能 40 分，工作经验 30 分，教育 15 分，项目 15 分。',
    metrics,
    total_score: total,
    model_score: total,
  })
  row.evaluation_id = evaluationId
  row.status = 'evaluated'
  row.error = ''
}

function collect(box: Mailbox, scheduled = false) {
  const email = latest()
  const matches = (subject: string) =>
    !box.keywords.length || box.keywords.some((word) => subject.includes(word))
  const previous = attachments.filter((a) => a.config_id === box.id && matches(a.subject))
  const found = previous.length
  const save = matches(email.subject) && !previous.some((a) => a.subject === email.subject)
  let failed = 0
  if (save) {
    const row: StoredAttachment = {
      id: id(),
      config_id: box.id,
      filename: email.filenames[0],
      subject: email.subject,
      created_at: now(),
      status: 'pending',
      job_title: '',
      evaluation_id: null,
      error: '',
      original:
        '唐宁｜应聘数据分析师｜本科｜四年工作经验\n使用 SQL 复核零售订单和门店销售指标，使用 Python 排查重复支付。\n搭建门店复购率看板，负责指标口径核对与跨店归属分析。',
    }
    score(box, row)
    attachments.unshift(row)
    failed = Number(row.status === 'failed')
  }
  const log = entry(box.id, now(), found + Number(save), Number(save), failed)
  if (scheduled) {
    log.trigger = 'scheduled'
    log.scanned = Math.min(10, log.found)
    log.duplicates = log.scanned - log.saved
  }
  logs.unshift(log)
  box.last_fetch_at = log.created_at
  return json(log)
}

export function mail({ path, method, body, q }: Context): Response | undefined {
  const [root, key, action, sub] = path.slice(1).split('/')
  if (root !== 'email-configs') return
  // 页面刷新或查看日志时按需补一轮，不启动真实定时任务。
  if (method === 'GET')
    for (const box of mailboxes) {
      const last = Math.max(Date.parse(box.updated_at), Date.parse(box.last_fetch_at ?? box.created_at))
      if (box.enabled && box.auto_fetch && Date.now() - last >= box.interval_minutes * 60000)
        collect(box, true)
    }
  if (!key) {
    if (method === 'GET') return json(mailboxes)
    if (method === 'POST') return save(body)
    return
  }
  if (key === 'attachments') {
    if (!action && method === 'GET') {
      const box = q.get('config_id')
      const rows = attachments.filter((a) => !box || a.config_id === box).map(summary)
      return json(paginate(rows, q))
    }
    const row = attachments.find((a) => a.id === action)
    if (!row) return fail('未找到邮件附件', 404)
    if (sub === 'file' && method === 'GET')
      return new Response(row.original, { headers: { 'Content-Type': 'text/plain;charset=utf-8' } })
    if (sub === 'retry' && method === 'POST') {
      const box = mailboxes.find((m) => m.id === row.config_id)
      if (!box?.enabled) return fail('请确认邮箱仍存在且已启用', 409)
      if (row.status !== 'failed') return fail('只能重试评分失败的附件', 409)
      score(box, row)
      return json(summary(row))
    }
    return
  }
  if (key === 'evaluations' && method === 'GET') {
    const evaluation = evaluations.find((e) => e.id === action)
    return evaluation && attachments.some((a) => a.evaluation_id === action)
      ? json(evaluation)
      : fail('未找到邮箱简历评价', 404)
  }
  const box = mailboxes.find((m) => m.id === key)
  if (!box) return fail('未找到该邮箱配置', 404)
  if (!action && method === 'PUT') return save(body, box)
  if (!action && method === 'DELETE') {
    mailboxes.splice(mailboxes.indexOf(box), 1)
    return new Response(null, { status: 204 })
  }
  if (action === 'logs' && method === 'GET')
    return json(logs.filter((l) => l.config_id === key).slice(0, 50))
  if (action === 'test' && method === 'POST') {
    box.connection_status = 'connected'
    box.connection_message = box.smtp_host ? connected : '已模拟 IMAP 连接，未访问外部邮箱'
    box.last_test_at = now()
    return json(box)
  }
  if (!box.enabled) return fail('请先启用邮箱', 409)
  if (action === 'latest-email' && method === 'GET') return json(latest())
  if (action === 'fetch' && method === 'POST') return collect(box)
}
