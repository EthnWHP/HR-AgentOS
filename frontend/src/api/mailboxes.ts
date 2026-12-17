import { json, post, request, type Evaluation } from './index'

type Security = 'ssl' | 'starttls'
export interface MailSettings {
  email: string
  imap_host: string
  imap_port: number
  imap_security: Security
  smtp_host: string
  smtp_port: number
  smtp_security: Security
  enabled: boolean
  auto_fetch: boolean
  interval_minutes: number
  keywords: string[]
  job_titles: string[]
  use_default: boolean
}

export interface Mailbox extends MailSettings {
  id: string
  connection_status: 'untested' | 'connected' | 'error'
  connection_message: string
  last_test_at: string | null
  last_fetch_at: string | null
  created_at: string
  updated_at: string
}

export interface MailLog {
  id: string
  trigger: 'manual' | 'scheduled'
  status: 'running' | 'success' | 'partial' | 'failed'
  found: number
  scanned: number
  skipped: number
  duplicates: number
  saved: number
  evaluated: number
  failed: number
  by_type: Record<string, number>
  message: string
  created_at: string
}

export interface LatestEmail {
  subject: string
  sender: string
  received_at: string
  filenames: string[]
}

export interface Attachment {
  id: string
  config_id: string
  filename: string
  subject: string
  created_at: string
  status: 'pending' | 'failed' | 'evaluated'
  evaluation_id: string | null
  job_title: string
  error: string
}

const root = '/email-configs'
const config = (id: string) => root + '/' + encodeURIComponent(id)
const attachment = (id: string) => root + '/attachments/' + encodeURIComponent(id)

export const mailApi = {
  list: () => json<Mailbox[]>(root),
  save: (input: MailSettings & { password?: string }, id?: string) =>
    id ? json<Mailbox>(config(id), { ...post(input), method: 'PUT' }) : json<Mailbox>(root, post(input)),
  async remove(id: string) {
    await request(config(id), { method: 'DELETE' })
  },
  test: (id: string) => json<Mailbox>(config(id) + '/test', { method: 'POST' }),
  fetch: (id: string) => json<MailLog>(config(id) + '/fetch', { method: 'POST' }),
  logs: (id: string) => json<MailLog[]>(config(id) + '/logs'),
  latest: (id: string) => json<LatestEmail | null>(config(id) + '/latest-email'),
  attachments(configId: string | undefined, page: number, size: number) {
    const query = new URLSearchParams({ page: String(page), size: String(size) })
    if (configId) query.set('config_id', configId)
    return json<{ items: Attachment[]; total: number }>(root + '/attachments?' + query)
  },
  async download(id: string) {
    return (await request(attachment(id) + '/file')).blob()
  },
  retry: (id: string) => json<Attachment>(attachment(id) + '/retry', { method: 'POST' }),
  evaluation: (id: string) => json<Evaluation>(root + '/evaluations/' + encodeURIComponent(id)),
}
