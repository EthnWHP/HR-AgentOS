import { fail, json, persist, type Context } from './core'
import { recruit } from './recruit'
import { interview } from './interview'
import { knowledge } from './knowledge'
import { exams } from './exams'
import { agent } from './agent'
import { mail } from './mail'
import { stats } from './stats'

function account({ path }: Context) {
  switch (path) {
    case '/auth/refresh':
    case '/auth/login':
      return json({ access_token: 'local-preview' })
    case '/auth/logout':
    case '/auth/register':
      return json({ ok: true })
    case '/auth/me':
      return json({ id: '67a04715-9343-4d3c-9ad7-024dba718747', username: '青禾体验官', roles: [] })
    case '/recruitment/generator':
      return json({ mode: 'demo' })
  }
}

export async function demoSend(path: string, init: RequestInit = {}): Promise<Response> {
  const url = new URL(path, 'https://preview.invalid')
  const payload = init.body
  const body =
    typeof payload === 'string'
      ? JSON.parse(payload)
      : payload instanceof FormData || payload instanceof URLSearchParams
        ? Object.fromEntries(payload.entries())
        : {}
  const c: Context = {
    path: decodeURI(url.pathname),
    q: url.searchParams,
    method: (init.method ?? 'GET').toUpperCase(),
    body,
    signal: init.signal,
  }
  init.signal?.throwIfAborted()
  for (const handler of [account, agent, recruit, interview, knowledge, exams, mail, stats]) {
    const result = await handler(c)
    if (result !== undefined) {
      persist()
      return result
    }
  }
  return fail('演示模式暂不支持此操作。请选择其他示例。', 404, 'DEMO_UNSUPPORTED')
}
