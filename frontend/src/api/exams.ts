import { ApiError, json, pageQuery, post, publicJson, request, type Page } from './index'
import { readGeneration } from '../utils/sse'

export const labels = {
  single_choice: '单选题',
  multiple_choice: '多选题',
  true_false: '判断题',
  short_answer: '简答题',
}
export type QuestionType = keyof typeof labels
export interface ExamConfig {
  document_ids: string[]
  question_types: QuestionType[]
  question_count: number
  question_counts?: Partial<Record<QuestionType, number>> | null
  total_score: number
  extra: string
}
export interface ExamIntent {
  question_types: QuestionType[]
  question_count: number | null
  total_score: number | null
  empty_fields: string[]
}
export interface PublicQuestion {
  id: string
  question_type: QuestionType
  question_text: string
  options: string[]
  score: number
}
export interface ExamQuestion extends Omit<PublicQuestion, 'id'> {
  id?: string
  correct_answer: string
  explanation: string
}
export interface ExamPreview {
  questions: ExamQuestion[]
  parsed_count: number
  failed_blocks: number
  material_missing: boolean
}
export interface PaperInput {
  title: string
  subject: string
  config: ExamConfig
  questions: ExamQuestion[]
}
export interface ExamPaper {
  id: string
  title: string
  subject: string
  share_token: string
  total_score: number
  question_count: number
  created_at: string
  updated_at: string
}
export type PaperDetail = ExamPaper & PaperInput
export interface SharedExam {
  exam: { title: string; subject: string; duration_minutes: 60 }
  questions: PublicQuestion[]
}
export interface Submission {
  student_name: string
  department: string
  answers: { question_id: string; answer: string | string[] }[]
}
export interface Submitted {
  result_id: string
  score: number
  full_score: number
  questions: { id: string; score: number }[]
}
export interface ExamResult {
  id: string
  exam_id: string
  exam_name: string
  student_name: string
  department: string
  submit_time: string
  score: number
  full_score: number
}
export interface ResultDetail extends ExamResult {
  questions: (PublicQuestion & {
    student_answer: string | string[]
    correct_answer: string
    full_score: number
  })[]
}
export interface ResultFilter {
  search?: string
  department?: string
  exam_id?: string
}

const papers = '/exam-management/papers'
const results = '/exam-management/results'
const shared = (token: string) => '/share/exams/' + encodeURIComponent(token)
function filters(data: ResultFilter) {
  const query = new URLSearchParams()
  for (const [name, value] of Object.entries(data)) {
    if (typeof value === 'string' && value.trim()) query.set(name, value.trim())
  }
  return query
}

export const examApi = {
  papers: (page: number, size: number, search: string) =>
    json<Page<ExamPaper>>(papers + '?' + pageQuery({ page, size, search })),
  paper: (id: string) => json<PaperDetail>(papers + '/' + encodeURIComponent(id)),
  create: (body: PaperInput, key: string) => json<PaperDetail>(papers, post(body, key)),
  update: (id: string, body: PaperInput) =>
    json<PaperDetail>(papers + '/' + encodeURIComponent(id), { ...post(body), method: 'PUT' }),
  async remove(id: string) {
    await request(papers + '/' + encodeURIComponent(id), { method: 'DELETE' })
  },
  async parse(text: string): Promise<ExamIntent> {
    const init = post({ requirement_text: text })
    const headers = new Headers(init.headers)
    headers.set('Accept', 'text/event-stream')
    const response = await request(papers + '/parse-intent', { ...init, headers })
    const parsed = await readGeneration(response.body, () => {})
    return JSON.parse(parsed.response)
  },
  async generate(
    config: ExamConfig,
    onText: (delta: string) => void,
    signal: AbortSignal,
  ): Promise<ExamPreview> {
    const response = await request(papers + '/generate', { ...post(config), signal })
    const { stats } = await readGeneration(response.body, onText)
    if (!Array.isArray(stats.questions) || !stats.questions.length)
      throw new ApiError('GENERATION_FAILED', '生成失败，未收到可预览的题目')
    return {
      questions: stats.questions,
      parsed_count: stats.questions.length,
      failed_blocks: stats.failed_blocks ?? 0,
      material_missing: stats.material_missing ?? false,
    }
  },
  share: (token: string) => publicJson<SharedExam>(shared(token)),
  submit: (token: string, body: Submission) =>
    publicJson<Submitted>(shared(token) + '/submit', post(body)),
  results: (page: number, size: number, filter: ResultFilter) =>
    json<Page<ExamResult>>(results + '?' + pageQuery({ ...filter, page, size })),
  result: (id: string) => json<ResultDetail>(results + '/' + encodeURIComponent(id)),
  async exportResults(filter: ResultFilter) {
    return (await request(results + '/export?' + filters(filter))).blob()
  },
  async removeResult(id: string) {
    await request(results + '/' + encodeURIComponent(id), { method: 'DELETE' })
  },
}
