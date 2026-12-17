import { json, post, request } from './index'
import type { IntentResult } from '../utils/intent'

export type Period = 7 | 30 | 90
export type MetricKey = 'jobs' | 'resumes' | 'interviews' | 'conversations'
export interface Metric {
  label: string
  definition: string
  current: number
  previous: number
  total: number
  change_pct: number | null
}

export interface Ratio {
  key: string
  label: string
  definition: string
  numerator: number | null
  denominator: number | null
  percent: number | null
}

export interface Day {
  date: string
  jobs: number | null
  resumes: number | null
  interviews?: number | null
  conversations?: number | null
}

export interface Distribution {
  total: number
  bands: { key: 'high' | 'middle' | 'low'; label: string; count: number; percent: number | null }[]
}

export interface Dashboard {
  scope: 'personal'
  days: Period
  start_date: string
  end_date: string
  previous_start: string
  previous_end: string
  as_of: string
  metrics: Record<MetricKey, Metric | null>
  trend: Day[]
  distribution: Distribution | null
  funnel: Ratio[] | null
  ratios: Ratio[]
  unavailable: string[]
}

export const statsApi = {
  dashboard: (days: Period) => json<Dashboard>('/stats/dashboard?days=' + days),
  intent: (text: string) => json<IntentResult>('/intent/route', post({ text })),
  async download(days: Period) {
    const response = await request('/stats/export?days=' + days)
    const link = document.createElement('a')
    link.download =
      response.headers.get('Content-Disposition')?.match(/hr-stats-[0-9-]+\.csv/)?.[0] ?? 'hr-stats.csv'
    link.href = URL.createObjectURL(await response.blob())
    try {
      link.click()
    } finally {
      setTimeout(() => URL.revokeObjectURL(link.href), 1000)
    }
  },
}
