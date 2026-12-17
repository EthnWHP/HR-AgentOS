import handbook from '../../docs/examples/knowledge/员工手册.md?raw'
import type { AgentConversation, AgentMessage } from '../src/api/agent'
import type {
  KnowledgeBase,
  KnowledgeConversation,
  KnowledgeDocument,
  KnowledgeMessage,
  KnowledgeSources,
} from '../src/api/types'
import { table, id, now, json, fail, paginate, persist, stream, type Context } from './core'

type Thread = KnowledgeConversation | AgentConversation
type Message = KnowledgeMessage | AgentMessage

// 仅使用演示材料。上传操作记录名称、大小和进度，不读取文件内容。
const chapters = handbook
  .replace('青禾工作室', '青禾科技')
  .trim()
  .split(/^## /m)
  .filter(Boolean)
  .map((x) => x.trim())
const library = [
  {
    name: '员工制度与入职',
    files: [
      ['员工手册.md', chapters],
      [
        '年假与调休.md',
        [
          '上年度剩余年假需要在次年三月三十一日前休完，由直属主管确认休假安排。',
          '调休应在加班后三个月内使用。请先在考勤系统核对可用时数，再提交申请。',
        ],
      ],
      [
        '新员工培训.md',
        ['到岗第一周完成信息安全与制度培训。试卷满分 100 分，80 分合格。未通过者可在第 2 天补考一次。'],
      ],
      ['考勤管理.md', ['漏打卡后，请在两个工作日内提交补卡说明，并请直属主管在考勤系统确认。']],
    ],
  },
  {
    name: '行政与费用管理',
    files: [
      [
        '差旅报销指引.md',
        ['出差前需提交行程和预算，主管批准后方可预订。返程后十个工作日内附发票和审批单申请差旅报销。'],
      ],
      ['访客管理.md', ['预约来访需由接待人提前登记。访客卡在前台领取，当天离开时交还前台。']],
      [
        '会议室预订.md',
        ['通过办公日历预约会议室，标注参会人数和起止时间。取消会议时请同步释放会议室。'],
      ],
      ['门禁卡补办.md', ['门禁卡遗失后立即联系行政服务台挂失。携带工牌到前台核对身份并申请补办。']],
    ],
  },
  {
    name: '招聘与面试规范',
    files: [
      [
        '招聘需求审批.md',
        ['新增招聘需求需附岗位说明、预算和到岗计划，经用人部门负责人及人力资源负责人确认。'],
      ],
      [
        '简历筛选指引.md',
        ['筛选前核实岗位标准及版本。对于简历里缺少证据的经历，记录待核实项并交招聘人员复核。'],
      ],
      [
        '面试安排规范.md',
        ['提前一个工作日与候选人确认面试时间。涉及面试录音，需事先说明用途并取得同意。'],
      ],
      [
        '面试评价规范.md',
        ['面试结束后一个工作日内完成面试评价。修订分数时需填写修订原因并保留原始分数。'],
      ],
    ],
  },
] as { name: string; files: [string, string[]][] }[]
const content = new Map(library.flatMap((group) => group.files))
const topics: [RegExp, string, number][] = [
  [/转正|试用期|工作总结|目标完成清单/, '员工手册.md', 1],
  [/报到|入职|工位/, '员工手册.md', 0],
  [/投影仪|设备|显示器|视频会议终端/, '员工手册.md', 2],
  [/年假|年休假/, '年假与调休.md', 0],
  [/调休|加班/, '年假与调休.md', 1],
  [/培训|补考|合格分/, '新员工培训.md', 0],
  [/考勤|补卡|漏打卡/, '考勤管理.md', 0],
  [/差旅|报销|出差/, '差旅报销指引.md', 0],
  [/访客|来访/, '访客管理.md', 0],
  [/会议室/, '会议室预订.md', 0],
  [/门禁/, '门禁卡补办.md', 0],
  [/招聘需求|增员/, '招聘需求审批.md', 0],
  [/简历筛选|筛选简历/, '简历筛选指引.md', 0],
  [/面试安排|面试时间|面试录音/, '面试安排规范.md', 0],
  [/面试评价|面试评估|修订/, '面试评价规范.md', 0],
]
// 共享试卷在新标签页读取，预置知识库与文档必须有稳定的标识。
const sampleId = (n: number) => '0230520e-a04b-4638-8650-' + String(n).padStart(12, '0')
export const bases = table<KnowledgeBase>('bases', () =>
  library.map((x, i) => ({
    id: sampleId(i),
    name: x.name,
    is_public: i === 1,
    is_owner: true,
    can_manage: true,
    is_searchable: true,
    document_count: x.files.length,
    created_at: now(90 - i),
    updated_at: now(i + 1),
  })),
)
function makeDoc(baseId: string, name: string, size: number, day: number): KnowledgeDocument {
  return {
    id: id(),
    knowledge_base_id: baseId,
    file_name: name,
    file_size: size,
    processing_status: 'completed',
    processing_error: null,
    chunk_count: (content.get(name) ?? chapters).length,
    embedding_model: 'demo',
    created_at: now(day),
    updated_at: now(day),
  }
}
export const documents = table<KnowledgeDocument>('documents', () =>
  library.flatMap((group, i) =>
    group.files.map(([name, chunks], n) => ({
      ...makeDoc(sampleId(i), name, new Blob(chunks).size, 1 + i * 12 + n * 2),
      id: sampleId((i + 1) * 100 + n),
    })),
  ),
)
function updateCounts() {
  for (const b of bases) b.document_count = documents.filter((d) => d.knowledge_base_id === b.id).length
}
function refreshIndexes() {
  for (const doc of documents)
    if (doc.processing_status === 'processing' && Date.now() - Date.parse(doc.created_at) > 1000) {
      doc.processing_status = 'completed'
      doc.updated_at = now()
    }
}
function blocks(doc: KnowledgeDocument) {
  return (
    content.get(doc.file_name) ?? chapters.map((t) => '演示分块 · 示例员工手册（未读取所选文件）\n' + t)
  )
}
function hits(question: string, kb?: string | null) {
  refreshIndexes()
  const scope = documents.filter(
    (d) =>
      d.processing_status === 'completed' &&
      (!kb || d.knowledge_base_id === kb) &&
      bases.some((b) => b.id === d.knowledge_base_id && b.is_searchable),
  )
  return topics
    .filter(([rule]) => rule.test(question))
    .flatMap(([, file, index]) => {
      const doc =
        scope.find((d) => d.file_name === file) ??
        (file === '员工手册.md' ? scope.find((d) => !content.has(d.file_name)) : undefined)
      return doc
        ? [
            {
              file_name: doc.file_name,
              document_id: doc.id,
              chunk_index: index,
              score: 0.9684,
              content: blocks(doc)[index],
            },
          ]
        : []
    })
}

export const messages = table<Message>('messages', () => [])
export function answer(
  question: string,
  kbId?: string | null,
  conversationId?: string,
): { text: string; sources: KnowledgeSources } {
  let matches = hits(question, kbId)
  const prior = messages
    .filter((m) => m.conversation_id === conversationId && m.role === 'assistant')
    .at(-1)
  const followup = /附[上件]|哪些材料|交什么|谁审批|谁批准|多久|还需要|如何归还/.test(question)
  if (!matches.length && followup && !/津贴|补贴|餐补|工资|薪酬/.test(question)) {
    const last = prior?.context.sources?.[0]
    const doc =
      last && documents.find((d) => d.id === last.document_id && (!kbId || d.knowledge_base_id === kbId))
    if (doc && bases.some((b) => b.id === doc.knowledge_base_id && b.is_searchable))
      matches = [{ ...last, content: blocks(doc)[last.chunk_index] }]
  }
  const sources = matches.map(({ content, ...row }) => ({ ...row, text: content }))
  const text =
    matches
      .map((row, i) => {
        let response = row.content
        if (row.content.includes('试用期满前七个工作日')) {
          response = /材料|附上|交什么/.test(question)
            ? '提交转正申请时，请附上试用期工作总结和目标完成清单。材料不全时，直属主管应一次列明待补项目和补交时间。'
            : '试用期满前七个工作日，在人才系统提交申请。直属主管先核实工作成果，部门负责人最终审批，人力资源部负责核对材料和归档。'
        } else if (row.content.includes('新同事报到当天')) {
          response =
            '报到当天先到前台领取访客卡，再到三楼人事服务台核对工位与入职日期。材料按入职清单核验，手册未列明具体证件。'
        } else if (row.content.includes('借用结束后')) {
          response =
            '提前一个工作日向行政服务台预约，说明使用地点、设备型号和归还时间。领取时检查配件，到期交回服务台并核对设备。'
        }
        return response + '[' + (i + 1) + ']'
      })
      .join('\n') ||
    '未使用知识库。当前演示范围没有匹配的制度依据，请核对原文或咨询 HR。可尝试「试用期转正需要提前多久申请？」'
  return {
    text,
    sources: {
      sources,
      count: sources.length,
      used_kb: !!sources.length,
      rerank_enabled: !!sources.length,
      rerank_status: sources.length ? 'applied' : 'skipped',
      rerank_model: 'local',
    },
  }
}

const initial = [
  '试用期转正由谁审批？',
  '去年年假最迟什么时候休完？',
  '借投影仪需要预约吗？',
  '调休有效期是多久？',
  '新员工培训合格分是多少？',
  '漏打卡后如何申请补卡？',
  '差旅报销需要哪些材料？',
  '访客卡由谁保管？',
  '怎么预约会议室？',
  '门禁卡丢了怎么办？',
  '招聘需求需要哪些附件？',
  '面试评价什么时候提交？',
]
export const conversations = table<Thread>('conversations', () =>
  initial.map((title, i) => {
    const created_at = now(i * 3 + 1)
    const conversation_id = id()
    const { text, sources } = answer(title)
    const knowledge_base_id =
      documents.find((d) => d.id === sources.sources[0]?.document_id)?.knowledge_base_id ?? null
    const pair = { conversation_id, created_at }
    messages.push(
      {
        ...pair,
        id: id(),
        seq: 1,
        role: 'user',
        content: title,
        context: { knowledge_base_id, status: 'complete' },
      },
      {
        ...pair,
        id: id(),
        seq: 2,
        role: 'assistant',
        content: text,
        context: { knowledge_base_id, status: 'complete', saved: true, ...sources },
      },
    )
    return {
      id: conversation_id,
      title,
      source: 'knowledge',
      created_at,
      updated_at: created_at,
      message_count: 2,
    }
  }),
)

export function addMessage(
  conversationId: string,
  role: 'user' | 'assistant',
  content: string,
  context: object = {},
) {
  const thread = conversations.find((t) => t.id === conversationId)
  if (!thread) throw new Error('会话不存在')
  const key = id()
  thread.updated_at = now()
  messages.push({
    id: key,
    conversation_id: conversationId,
    created_at: thread.updated_at,
    seq: ++thread.message_count,
    role,
    content,
    context: { status: 'complete', saved: true, knowledge_base_id: null, ...context },
  })
  return key
}

function threads(c: Context) {
  const { path, method, body, q } = c
  if (path === '/conversations' && method === 'GET') {
    const kb = q.get('kb_id')
    const rows = conversations.filter(
      (t) =>
        t.source === q.get('source') &&
        (!kb ||
          messages.some(
            (m) =>
              m.conversation_id === t.id &&
              'knowledge_base_id' in m.context &&
              m.context.knowledge_base_id === kb,
          )),
    )
    return json(
      paginate(
        rows.sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
        q,
      ),
    )
  }
  if (path === '/conversations' && method === 'POST') {
    const t: Thread = {
      id: id(),
      source: body.source,
      title: body.title,
      created_at: now(),
      updated_at: now(),
      message_count: 0,
    }
    conversations.unshift(t)
    return json(t, 201)
  }
  const match = path.match(/^\/conversations\/([^/]+)(\/messages)?$/)
  if (!match) return
  const key = match[1]
  const t = conversations.find((t) => t.id === key)
  if (!t) return fail('会话不存在', 404)
  if (match[2] && method === 'GET') {
    // 第一页展示最新一批，页内按对话顺序排列。
    const page = paginate(
      messages.filter((m) => m.conversation_id === key).sort((a, b) => b.seq - a.seq),
      q,
    )
    page.items.reverse()
    return json(page)
  }
  if (!match[2] && method === 'DELETE') {
    conversations.splice(conversations.indexOf(t), 1)
    for (let i = messages.length - 1; i >= 0; i--)
      if (messages[i].conversation_id === key) messages.splice(i, 1)
    return new Response(null, { status: 204 })
  }
}

export async function knowledge(c: Context): Promise<Response | undefined> {
  const { method, path, q, body, signal } = c
  if (path.startsWith('/conversations')) return threads(c)
  if (path === '/knowledge-assistant/ask' && method === 'POST') {
    const thread = body.conversation_id
    if (!conversations.some((t) => t.id === thread && t.source === 'knowledge'))
      return fail('会话不存在', 404)
    const kb = body.knowledge_base_id ?? null
    if (kb && !bases.some((b) => b.id === kb && b.is_searchable))
      return fail('请选择可检索的知识库', 404)
    const { text, sources } = answer(body.question, kb, thread)
    addMessage(thread, 'user', body.question, { knowledge_base_id: kb })
    const message_id = addMessage(thread, 'assistant', text, { ...sources, knowledge_base_id: kb })
    signal?.addEventListener(
      'abort',
      () => {
        const m = messages.find((x) => x.id === message_id)
        if (m) {
          m.content = ''
          m.context.status = 'interrupted'
          m.context.error = '已停止生成，本次回答不完整。'
          persist()
        }
      },
      { once: true },
    )
    return stream(
      [
        { event: 'meta', data: { conversation_id: thread } },
        { event: 'sources', data: sources },
        ...(text.match(/[\s\S]{1,6}/g) ?? []).map((part) => ({ event: 'delta', data: { text: part } })),
        { event: 'final', data: { response: text, message_id, saved: true, ...sources } },
        { event: 'done', data: {} },
      ],
      signal,
    )
  }
  if (path === '/knowledge-bases' && method === 'GET') {
    const search = q.get('search') ?? ''
    return json({
      ...paginate(
        bases.filter((b) => b.name.includes(search)),
        q,
      ),
      embedding_model: 'demo',
      chat_model: 'demo',
      is_admin: false,
    })
  }
  if (path === '/knowledge-bases' && method === 'POST') {
    if (!body.name?.trim()) return fail('请填写知识库名称')
    const base: KnowledgeBase = {
      name: body.name.trim(),
      is_public: Boolean(body.is_public),
      is_searchable: Boolean(body.is_searchable),
      id: id(),
      document_count: 0,
      is_owner: true,
      can_manage: true,
      created_at: now(),
      updated_at: now(),
    }
    bases.unshift(base)
    return json(base, 201)
  }
  const basePath = path.match(/^\/knowledge-bases\/([^/]+)(\/search)?$/)
  if (basePath) {
    const b = bases.find((x) => x.id === basePath[1])
    if (!b) return fail('知识库不存在', 404)
    if (basePath[2] && method === 'POST') return json({ items: hits(body.question, b.id) })
    if (!basePath[2] && method === 'PUT') {
      if (!body.name?.trim()) return fail('请填写知识库名称')
      Object.assign(b, body, { updated_at: now() })
      return json(b)
    }
    if (!basePath[2] && method === 'DELETE') {
      bases.splice(bases.indexOf(b), 1)
      for (let i = documents.length - 1; i >= 0; i--)
        if (documents[i].knowledge_base_id === b.id) documents.splice(i, 1)
      return new Response(null, { status: 204 })
    }
  }
  if (!path.startsWith('/documents')) return
  refreshIndexes()
  if (path === '/documents' && method === 'GET')
    return json(
      paginate(
        documents.filter((d) => d.knowledge_base_id === q.get('knowledge_base_id')),
        q,
      ),
    )
  if (path === '/documents/upload' && method === 'POST') {
    const file = body.file as File
    if (!file?.size) return fail('请选择非空文档')
    if (!bases.some((b) => b.id === body.knowledge_base_id)) return fail('知识库不存在', 404)
    // Stable alias permits duplicate detection without retaining the original name or material.
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(file.name))
    const key = new DataView(digest).getUint32(0).toString(16).padStart(8, '0')
    const name = '模拟文档-' + key + (file.name.match(/\.(?:txt|md|pdf|docx?)$/i)?.[0] ?? '.txt')
    const old = documents.find(
      (d) =>
        d.knowledge_base_id === body.knowledge_base_id &&
        d.file_name === name &&
        d.file_size === file.size,
    )
    if (old) return json({ ...old, reused: true })
    const doc = makeDoc(body.knowledge_base_id, name, file.size, 0)
    doc.processing_status = 'processing'
    documents.unshift(doc)
    updateCounts()
    return json({ ...doc, reused: false }, 202)
  }
  const docPath = path.match(/^\/documents\/([^/]+)(\/chunks)?$/)
  if (!docPath) return
  const doc = documents.find((d) => d.id === docPath[1])
  if (!doc) return fail('文档不存在', 404)
  if (docPath[2] && method === 'GET')
    return json(
      paginate(
        blocks(doc).map((content, chunk_index) => ({ content, chunk_index })),
        q,
      ),
    )
  if (!docPath[2] && method === 'GET') return json(doc)
  if (!docPath[2] && method === 'DELETE') {
    documents.splice(documents.indexOf(doc), 1)
    updateCounts()
    return new Response(null, { status: 204 })
  }
}
