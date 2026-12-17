// Data belongs to the preview origin only. No tokens, file contents or database connection.
export interface Context {
  path: string
  method: string
  q: URLSearchParams
  // Each handler interprets the JSON or multipart fields according to its endpoint.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- mirrors the untyped JSON.parse boundary
  body: Record<string, any>
  signal?: AbortSignal | null
}

export const id = () => crypto.randomUUID()
export const now = (daysAgo = 0) => new Date(Date.now() - daysAgo * 86400000).toISOString()
export const json = (value: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
export const fail = (message: string, status = 400, code = 'DEMO_ERROR') =>
  json({ message, code }, status)

export function paginate<T>(rows: T[], q: URLSearchParams) {
  const page = Math.max(1, Math.floor(Number(q.get('page'))) || 1)
  const size = Math.max(1, Math.floor(Number(q.get('size'))) || 10)
  return { items: rows.slice((page - 1) * size, page * size), total: rows.length, page, size }
}

// Keep references stable so a second tab can submit a shared exam and the first can reload results.
const prefix = 'hr-agent-os.showcase.v3.'
const tables = new Map<string, unknown[]>()
const snapshots = new Map<string, string>()
const shared = (name: string) => ['papers', 'results'].includes(name)
function storage(name: string) {
  return shared(name) ? localStorage : sessionStorage
}
export function table<T>(name: string, seed: () => T[]): T[] {
  if (!tables.has(name)) {
    let rows
    try {
      const raw = storage(name).getItem(prefix + name)
      if (raw) {
        const saved = JSON.parse(raw)
        if (saved.expires > Date.now() && Array.isArray(saved.rows)) rows = saved.rows
      }
    } catch {
      /* If storage is disabled keep the preview in memory. */
    }
    tables.set(name, rows ?? seed())
  }
  return tables.get(name) as T[]
}
export function persist() {
  for (const [name, rows] of tables) {
    const data = JSON.stringify(rows)
    if (snapshots.get(name) === data) continue
    try {
      storage(name).setItem(prefix + name, JSON.stringify({ expires: Date.now() + 86400000, rows }))
      snapshots.set(name, data)
    } catch {
      /* Private browsers may restrict Web Storage. */
    }
  }
}
if (typeof window !== 'undefined')
  window.addEventListener('storage', (event) => {
    if (!event.key?.startsWith(prefix)) return
    const name = event.key.slice(prefix.length)
    const rows = tables.get(name)
    if (!shared(name) || !rows) return
    if (!event.newValue) {
      location.reload()
      return
    }
    try {
      const update = JSON.parse(event.newValue)
      if (!Array.isArray(update.rows)) return
      rows.splice(0, rows.length, ...update.rows)
      snapshots.set(name, JSON.stringify(rows))
    } catch {
      /* Ignore invalid changes. */
    }
  })
export function resetPreview() {
  try {
    for (const name of tables.keys()) storage(name).removeItem(prefix + name)
    sessionStorage.removeItem('hr-agent-os.demo.v1')
    localStorage.removeItem('hr-agent.sidebar.collapsed')
  } finally {
    location.hash = '/dashboard'
    location.reload()
  }
}

export function stream(events: { event: string; data: unknown }[], signal?: AbortSignal | null) {
  const encoder = new TextEncoder()
  let index = 0
  const delay = Math.min(60, Math.max(5, Math.floor(1150 / Math.max(events.length, 1))))
  const body = new ReadableStream<Uint8Array>({
    async pull(controller) {
      if (index >= events.length) {
        controller.close()
        return
      }
      await new Promise((resolve) => setTimeout(resolve, delay))
      signal?.throwIfAborted()
      const { event, data } = events[index++]
      controller.enqueue(encoder.encode('event: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n'))
    },
  })
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
}
