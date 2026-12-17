import sample from '../../docs/examples/interview/evaluation.json'
import transcript from '../../docs/examples/interview/transcript.txt?raw'
import shortTranscript from '../../docs/examples/interview/short.txt?raw'
import type {
  Evaluation,
  Interview,
  InterviewDimension,
  InterviewEvaluation,
  InterviewReview,
  MeetingInfo,
  ScheduleStatus,
  TranscriptDraft,
} from '../src/api/types'
import { table, id, now, json, fail, paginate, type Context } from './core'
import { evaluations, jobs, plans } from './recruit'

const weights: Record<string, number> = {
  问答一致性: 35,
  事实信息量: 35,
  逻辑条理性: 15,
  表达组织能力: 15,
}
const hour = 3_600_000
const iso = (ms: number) => new Date(ms).toISOString()

function schedule(start: string, end: string): ScheduleStatus {
  return Date.parse(start) > Date.now()
    ? 'scheduled'
    : Date.parse(end) <= Date.now()
      ? 'completed'
      : 'ongoing'
}

function create(
  person: Evaluation,
  candidate: string,
  start: string,
  end: string,
  created = now(),
): Interview {
  const job = jobs.find((j) => j.id === person.job_description_id)
  const plan = plans.find((p) => p.resume_evaluation_id === person.id)
  return {
    id: id(),
    candidate_name: candidate.trim() || person.candidate_name,
    resume_evaluation_id: person.id,
    job_title: job?.title || person.candidate_position,
    job_source: job ? 'jd' : 'resume',
    plan_id: plan?.id ?? null,
    plan_content: plan?.content ?? null,
    start_at: start,
    end_at: end,
    schedule_status: schedule(start, end),
    created_at: created,
    updated_at: created,
    analysis_status: 'not_started',
    analysis_started_at: null,
    analysis_error: null,
    filename: null,
    transcript: null,
    draft: null,
    meeting: null,
    evaluation: null,
    analysis_history: [],
  }
}

function meeting(row: Interview, record: boolean): MeetingInfo {
  return {
    meeting_id: id(),
    meeting_code: 'DEMO-' + row.id.slice(0, 6),
    join_url: null,
    subject: row.job_title + ' · ' + row.candidate_name,
    status: row.schedule_status,
    state: 'succeeded',
    operation: 'create',
    error: null,
    record,
    updated_at: now(),
  }
}

function script(row: Interview, short = false) {
  return (short ? shortTranscript : transcript)
    .trim()
    .replaceAll('林清禾', () => row.candidate_name || '候选人')
}

function draft(row: Interview, source: TranscriptDraft['source']): TranscriptDraft {
  return {
    id: id(),
    source,
    filename: source === 'media' ? '模拟面试转写.txt' : '模拟会议逐字稿.txt',
    text: script(row),
    created_at: now(),
  }
}

// 从样例的分项原判开始，每次改分都从分项复算，避免在已舍入的总分上反复累加。
function total(dimensions: InterviewDimension[]) {
  let weight = 0,
    points = 0
  for (const d of dimensions) {
    if (d.status !== 'scored') continue
    weight += weights[d.name]
    points += weights[d.name] * d.score
  }
  return Math.round((250 * points) / weight) / 10
}

function report(row: Interview): InterviewEvaluation {
  const short = (row.transcript?.length ?? 0) < 800
  const dimensions = sample.dimensions.map<InterviewDimension>((d) => ({
    ...d,
    status: 'scored',
    score: d.ai_score ?? d.score,
    ai_score: null,
    manual: false,
  }))
  if (short) {
    return {
      ...sample,
      mode: 'demo',
      total_score: null,
      recommendation: '待定',
      insufficient: true,
      manual_override: null,
      dimensions: [],
      qa_pairs: [],
      strengths: [],
      risks: [],
      confidence: '低',
      summary: '',
      notes: ['逐字稿不足 800 字，请补充完整问答。'],
      execution: {
        question_count: 1,
        followup_count: 0,
        deep_count: 0,
        followup_rate: null,
        depth_score: null,
        depth_level: '待定',
        sufficient: false,
        note: '有效问答不足 3 组。',
      },
    }
  }
  return {
    ...sample,
    mode: 'demo',
    total_score: total(dimensions),
    manual_override: null,
    dimensions,
    qa_pairs: sample.qa_pairs.map((pair) => ({
      ...pair,
      question: pair.question.replaceAll('林清禾', () => row.candidate_name || '候选人'),
      answer_speaker: row.candidate_name || '候选人',
    })),
    notes:
      row.candidate_name === '林清禾' ? [] : ['本次使用数据分析师的合成问答样例，仅供体验复核流程。'],
  }
}

export const interviews = table<Interview>('interviews', () => {
  // 第一份评价与第二份待核对草稿都是数据分析师案例，不改动方案列表本身的顺序。
  const lineup = plans.slice(0, 12)
  const analyst = lineup.findIndex(
    (plan, index) =>
      index > 0 &&
      evaluations.some((e) => e.id === plan.resume_evaluation_id && e.job_title === '数据分析师'),
  )
  if (analyst > 1) [lineup[1], lineup[analyst]] = [lineup[analyst], lineup[1]]
  return lineup.map((plan, i) => {
    const person = evaluations.find((e) => e.id === plan.resume_evaluation_id)!
    const offsetHours = [-1.5, -5, -12, 24, 48, -0.25, 32, -54, 70, 95, -80, 120][i]
    const start = Date.now() + offsetHours * hour
    const row = create(person, person.candidate_name, iso(start), iso(start + hour), plan.created_at)
    if (i === 0 || i === 2) {
      row.filename = i === 0 ? '合成面试逐字稿.txt' : '面试片段.txt'
      row.transcript = script(row, i === 2)
      row.evaluation = report(row)
      row.analysis_status = 'completed'
      row.updated_at = row.end_at
    }
    if (i === 1) row.draft = draft(row, 'media')
    if (i === 4 || i === 5 || i === 7) row.meeting = meeting(row, true)
    if (i === 9) row.schedule_status = 'cancelled'
    return row
  })
})

function conflict(personId: string, start: string, end: string, except?: string) {
  const from = Date.parse(start),
    to = Date.parse(end)
  if (!(from < to)) return fail('结束时间必须晚于开始时间', 422)
  if (
    interviews.some(
      (r) =>
        r.id !== except &&
        r.resume_evaluation_id === personId &&
        r.schedule_status !== 'cancelled' &&
        Date.parse(r.start_at) < to &&
        Date.parse(r.end_at) > from,
    )
  )
    return fail('该候选人在所选时段已有面试', 409, 'INTERVIEW_TIME_CONFLICT')
}

function archive(row: Interview, reason: string) {
  if (row.transcript)
    row.analysis_history.push({
      at: now(),
      reason,
      candidate_name: row.candidate_name,
      filename: row.filename,
      evaluation: row.evaluation,
      transcript: row.transcript,
    })
  row.evaluation = null
  row.analysis_started_at = null
  row.analysis_status = row.transcript ? 'transcript_ready' : 'not_started'
}

// 返回 202，后续由业务面试页原有的轮询读取结果，刷新时也能恢复。
function begin(row: Interview, length?: number) {
  if (length !== undefined && (!length || length > 50_000)) return fail('逐字稿应为 1 至 50,000 字', 422)
  if (length === undefined && !row.transcript) return fail('请先上传面试逐字稿', 409)
  archive(row, length !== undefined ? '重新上传材料' : '重新分析')
  if (length !== undefined) {
    // 不保留上传文件、文件名或用户粘贴的文字，只选择对应长度的合成示例。
    row.filename = row.draft?.filename ?? '合成面试逐字稿.txt'
    row.transcript = script(row, length < 800)
    row.draft = null
  }
  row.analysis_status = 'analyzing'
  row.analysis_started_at = row.updated_at = now()
  return json(row, 202)
}

function review(row: Interview, input: InterviewReview) {
  const r = row.evaluation
  if (!r || r.insufficient || r.total_score == null) return fail('评价证据不足，不能修订分数', 409)
  if (!input.note?.trim() || input.note.length > 500) return fail('请填写 500 字以内的修订原因', 422)
  const dimensions = r.dimensions.map((d) => ({ ...d }))
  const changes = []
  for (const { name, score } of input.dimensions) {
    const d = dimensions.find((t) => t.name === name)
    if (!d || !Number.isInteger(score) || score < 0 || score > d.max)
      return fail('评分维度或分数不正确', 422)
    if (d.score === score) continue
    d.ai_score ??= d.score
    changes.push({
      name,
      before_score: d.score,
      before_status: d.status,
      ai_score: d.ai_score,
      manual_score: score,
    })
    d.score = score
    d.manual = true
  }
  const decision = input.recommendation ?? r.recommendation
  if (!['推荐', '待定', '不推荐'].includes(decision)) return fail('推荐结论不正确', 422)
  if (!changes.length && decision === r.recommendation) return fail('请修改分数或推荐结论', 422)
  const after = total(dimensions)
  const history = r.manual_override?.history ?? []
  row.updated_at = now()
  history.push({
    at: row.updated_at,
    operator: '演示账号',
    note: input.note.trim(),
    changes,
    total_before: r.total_score,
    total_after: after,
    recommendation: decision === r.recommendation ? null : { from: r.recommendation, to: decision },
  })
  r.manual_override = { count: history.length, original_total_score: history[0].total_before, history }
  r.recommendation = decision
  r.dimensions = dimensions
  r.total_score = after
  return json(r)
}

function sync(row: Interview, operation: MeetingInfo['operation']) {
  if (row.meeting)
    Object.assign(row.meeting, { status: row.schedule_status, operation, updated_at: now() })
}

export async function interview({ path, method, q, body }: Context): Promise<Response | undefined> {
  if (!/^\/interviews(?:\/|$)/.test(path)) return
  if (path === '/interviews/capabilities' && method === 'GET')
    return json({ meeting_enabled: true, asr_enabled: true })
  for (const row of interviews) {
    if (row.schedule_status !== 'cancelled') row.schedule_status = schedule(row.start_at, row.end_at)
    if (
      row.analysis_status === 'analyzing' &&
      row.analysis_started_at &&
      Date.now() - Date.parse(row.analysis_started_at) > 500
    ) {
      row.analysis_status = 'completed'
      row.analysis_started_at = null
      row.evaluation = report(row)
      row.updated_at = now()
    }
  }
  if (path === '/interviews') {
    if (method === 'GET') {
      const search = (q.get('search') || '').trim().toLowerCase()
      const rows = interviews.filter(
        (r) =>
          (!q.get('schedule_status') || r.schedule_status === q.get('schedule_status')) &&
          (!q.get('resume_evaluation_id') || r.resume_evaluation_id === q.get('resume_evaluation_id')) &&
          (r.candidate_name + ' ' + r.job_title).toLowerCase().includes(search),
      )
      return json(paginate(rows, q))
    }
    if (method !== 'POST') return
    const person = evaluations.find((e) => e.id === body.resume_evaluation_id)
    if (!person || person.status !== 'interview') return fail('请先将候选人标为面试', 409)
    const error = conflict(person.id, body.start_at, body.end_at)
    if (error) return error
    const row = create(person, body.candidate_name ?? '', body.start_at, body.end_at)
    interviews.unshift(row)
    return json(row, 201)
  }
  const [, , rowId, ...rest] = path.split('/')
  const row = interviews.find((i) => i.id === rowId)
  if (!row) return fail('未找到面试记录', 404)
  const action = rest.join('/')
  if (!action && method === 'GET') return json(row)
  if (!action && method === 'DELETE') {
    if (row.meeting && !['completed', 'cancelled'].includes(row.meeting.status)) {
      if (
        !['cancel_and_delete', 'local_only'].includes(q.get('mode') ?? '') ||
        q.get('expected_updated_at') !== row.updated_at
      )
        return fail('面试已变更，请刷新并重新选择删除方式', 409)
    }
    interviews.splice(interviews.indexOf(row), 1)
    return new Response(null, { status: 204 })
  }
  if (!action && method === 'PATCH') {
    if (body.schedule_status === 'cancelled') {
      if (row.schedule_status === 'completed') return fail('已结束的面试不能取消', 409)
      row.schedule_status = 'cancelled'
      sync(row, 'cancel')
    } else if (body.start_at || body.end_at) {
      if (!['scheduled', 'ongoing'].includes(row.schedule_status))
        return fail('已结束或取消的面试不能改期', 409)
      const start = body.start_at ?? row.start_at,
        end = body.end_at ?? row.end_at
      const error = conflict(row.resume_evaluation_id, start, end, row.id)
      if (error) return error
      row.start_at = start
      row.end_at = end
      row.schedule_status = schedule(start, end)
      sync(row, 'reschedule')
    }
    if (typeof body.candidate_name === 'string' && body.candidate_name.trim() !== row.candidate_name) {
      archive(row, '修改候选人姓名')
      row.candidate_name = body.candidate_name.trim()
    }
  } else if (method === 'PATCH' && action === 'evaluation') return review(row, body as InterviewReview)
  else if (method === 'DELETE' && action.startsWith('draft/')) {
    if (!row.draft || row.draft.id !== rest[1]) return fail('转写草稿已变更', 409)
    row.draft = null
  } else if (method === 'POST') {
    if (row.analysis_status === 'analyzing') return fail('正在分析，请稍后再试', 409, 'ANALYSIS_RUNNING')
    if (action === 'meeting') {
      if (row.meeting || row.schedule_status !== 'scheduled')
        return fail('当前排期不能重复创建会议', 409)
      if (body.record && !body.consent) return fail('请确认录制授权', 422)
      row.meeting = meeting(row, !!body.record)
    } else if (action === 'meeting/sync' && row.meeting) sync(row, 'sync')
    else if (action === 'transcript/tencent' || action === 'media') {
      if (row.draft) return fail('请先校对或丢弃已有草稿', 409)
      if (action === 'transcript/tencent' && !row.meeting?.record) return fail('未启用自动云录制', 409)
      row.draft = draft(row, action === 'media' ? 'media' : 'tencent')
    } else if (action === 'draft/confirm') {
      if (!row.draft || row.draft.id !== body.draft_id) return fail('转写草稿已变更', 409)
      return begin(row, body.text.trim().length)
    } else if (action === 'materials') {
      if (row.draft) return fail('请先校对或丢弃已有草稿', 409)
      const file = body.file
      if (!(file instanceof File) || !file.size) return fail('文件为空，请重新选择', 422)
      const length = /\.(?:txt|md|markdown)$/i.test(file.name)
        ? (await file.text()).trim().length
        : transcript.length
      return begin(row, length)
    } else if (action === 'analyze') return begin(row)
    else return
  } else return
  row.updated_at = now()
  return json(row)
}
