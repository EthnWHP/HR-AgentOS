export interface JobInput {
  title: string
  content: string
  location?: string | null
  experience?: string | null
  salary?: string | null
  education?: string | null
  status?: 'draft' | 'published' | 'archived'
}

export interface Job extends Required<JobInput> {
  id: string
  has_criteria: boolean
  created_at: string
  updated_at: string
}

export interface Parsed {
  job_title: string
  location: string
  experience: string
  salary: string
  education: string
  empty_fields: string[]
}

export interface Stats {
  questions?: import('./exams').ExamQuestion[]
  failed_blocks?: number
  material_missing?: boolean
  question_count?: number
  detected_total?: number | null
  detected_dimensions?: number
  method?: string
}

export type EvaluationStatus = 'pending' | 'interview' | 'rejected'

export interface EvaluationQuery {
  page: number
  size: number
  status?: EvaluationStatus | ''
  search?: string
  job_description_id?: string
  min_score?: number
  start_date?: string
  end_date?: string
}

export interface EvaluationSummary {
  id: string
  job_description_id: string
  job_title: string
  criteria_id: string | null
  criteria_version: number | null
  filename: string
  candidate_name: string
  candidate_position: string
  work_years: number | null
  education: string
  school: string
  total_score: number
  model_score: number
  status: EvaluationStatus
  mode: 'demo' | 'live'
  created_at: string
  updated_at: string
}

export interface Evaluation extends EvaluationSummary {
  metrics: { name: string; score: number; max: number; reason: string }[]
  resume_text: string
  jd_content: string
  criteria_content: string
}

export interface InterviewPlan {
  id: string
  resume_evaluation_id: string
  content: string
  question_count: number
  created_at: string
  updated_at: string
}

export interface Criteria {
  id: string
  content: string
  version: number
  status: string
  job_description_id: string
  stats?: Stats
  updated_at: string
}

export interface DeleteResult {
  deleted: { kind: string; id: string }[]
  failed: { kind: string; id: string; reason: string }[]
}

export class ApiError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly details: Stats &
      Partial<DeleteResult> & { stage?: string; status?: string; abandoned?: boolean } = {},
    public readonly status?: number,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export type ScheduleStatus = 'scheduled' | 'ongoing' | 'completed' | 'cancelled'
export type AnalysisStatus = 'not_started' | 'transcript_ready' | 'analyzing' | 'completed' | 'failed'
export interface InterviewQuery {
  page: number
  size: number
  search?: string
  schedule_status?: ScheduleStatus | ''
  resume_evaluation_id?: string
}
export interface InterviewCreate {
  resume_evaluation_id: string
  candidate_name?: string
  start_at: string
  end_at: string
}
export interface InterviewUpdate {
  start_at?: string
  end_at?: string
  candidate_name?: string
  schedule_status?: 'cancelled'
}
export type InterviewDeleteChoice = {
  mode: 'local_only' | 'cancel_and_delete'
  expected_updated_at: string
}
export interface InterviewSummary {
  id: string
  resume_evaluation_id: string
  candidate_name: string
  job_title: string
  job_source: 'jd' | 'resume'
  plan_id: string | null
  start_at: string
  end_at: string
  schedule_status: ScheduleStatus
  analysis_status: AnalysisStatus
  analysis_error: string | null
  analysis_started_at: string | null
  filename: string | null
  created_at: string
  updated_at: string
}
export interface MeetingInfo {
  meeting_id: string | null
  meeting_code: string | null
  join_url: string | null
  status: ScheduleStatus | 'unknown'
  operation: 'create' | 'sync' | 'reschedule' | 'cancel'
  state: 'pending' | 'succeeded' | 'failed' | 'unknown'
  error: string | null
  record: boolean
  subject: string
  updated_at: string
}
export interface TranscriptDraft {
  id: string
  source: 'media' | 'tencent'
  provider?: 'dashscope' | null
  filename: string
  text: string
  created_at: string
}
export interface Interview extends InterviewSummary {
  meeting?: MeetingInfo | null
  draft?: TranscriptDraft | null
  plan_content: string | null
  transcript: string | null
  evaluation: InterviewEvaluation | null
  analysis_history: {
    at: string
    reason: string
    candidate_name: string
    filename: string | null
    evaluation: InterviewEvaluation | null
    transcript?: string | null
  }[]
}
export interface InterviewReview {
  dimensions: { name: string; score: number }[]
  note: string
  recommendation?: string
}
export interface InterviewDimension {
  name: string
  score: number
  max: number
  status: 'scored' | 'insufficient'
  reason: string
  evidence?: string | null
  derived?: boolean
  manual?: boolean
  ai_score?: number | null
}
export interface InterviewQAPair {
  question: string
  answer: string
  question_turns?: number[]
  answer_turns?: number[]
  answer_speaker?: string
  verdict: string
  substance: string
  followup: string
  note: string
}
export interface InterviewEvaluation {
  total_score: number | null
  mode: 'demo' | 'live'
  score_basis: string
  dimensions: InterviewDimension[]
  qa_pairs: InterviewQAPair[]
  risk_signals: { type: string; detail: string; quote?: string | null }[]
  execution: {
    question_count: number
    followup_count: number
    deep_count: number
    followup_rate: number | null
    depth_score: number | null
    depth_level: string
    sufficient: boolean
    note: string
  }
  summary: string
  strengths: string[]
  risks: string[]
  recommendation: string
  confidence: string
  insufficient: boolean
  notes: string[]
  prompt_version: string
  rule_version: string
  manual_override?: {
    count: number
    original_total_score: number
    history: {
      at: string
      operator: string
      note: string
      changes: {
        name: string
        ai_score: number | null
        before_score: number
        before_status?: 'insufficient' | 'scored'
        manual_score: number
      }[]
      total_before: number
      total_after: number
      recommendation?: { from: string; to: string } | null
    }[]
  } | null
}

export interface Page<T> {
  items: T[]
  page: number
  size: number
  total: number
}

export interface KnowledgeInput {
  name: string
  is_public: boolean
  is_searchable: boolean
}

export interface KnowledgeBase extends KnowledgeInput {
  id: string
  document_count: number
  is_owner: boolean
  can_manage: boolean
  created_at: string
  updated_at: string
}

export interface KnowledgePage extends Page<KnowledgeBase> {
  embedding_model: string
  chat_model?: string
  is_admin: boolean
}

export interface KnowledgeDocument {
  id: string
  knowledge_base_id: string
  file_name: string
  file_size: number
  processing_status: 'processing' | 'completed' | 'failed'
  processing_error: string | null
  chunk_count: number
  embedding_model: string
  created_at: string
  updated_at: string
}

export interface DocumentChunk {
  chunk_index: number
  content: string
}

export interface SearchHit {
  file_name: string
  document_id: string
  chunk_index: number
  score: number
  // 他人的公开知识库只提供来源标识与分数。
  content?: string
}

export interface KnowledgeConversation {
  id: string
  title: string
  source: 'knowledge'
  message_count: number
  created_at: string
  updated_at: string
}

export interface KnowledgeSource {
  file_name: string
  document_id: string
  chunk_index: number
  score: number
  // 公开库跨账号引用只含前四项，不能用文档 ID 另取片段。
  text?: string
}

export interface KnowledgeSources {
  sources: KnowledgeSource[]
  count: number
  used_kb: boolean
  rerank_enabled: boolean
  rerank_model?: string | null
  rerank_status?: 'off' | 'applied' | 'fallback' | 'skipped'
}

export interface KnowledgeAnswer {
  response: string
  saved: boolean
  message_id: string | null
}

export interface KnowledgeMessage {
  id: string
  seq: number
  conversation_id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  created_at: string
  context: Partial<KnowledgeSources> & {
    knowledge_base_id: string | null
    status: 'complete' | 'processing' | 'empty' | 'interrupted' | 'partial' | 'failed'
    error?: string
    saved?: boolean
    failure_code?: string
    not_using_kb?: boolean
  }
}
