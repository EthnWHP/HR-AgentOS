<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import {
  ArrowUpRight,
  BookOpen,
  ClipboardList,
  FilePenLine,
  FileUser,
  History,
  ListChecks,
  Mail,
  Plus,
  RefreshCw,
  Send,
  Sparkles,
  Square,
  UsersRound,
} from 'lucide-vue-next'
import { ApiError } from '../api'
import { notificationRevision } from '../api/activity'
import { agentApi, type AgentCard, type AgentEvents, type AgentMessage } from '../api/agent'
import { onIntentPrefill } from '../utils/intent'
import Confirmation from './AgentCard.vue'
import AgentReply from './AgentReply.vue'
import ConversationHistory from './KnowledgeHistory.vue'

const starters = [
  {
    icon: FilePenLine,
    title: '生成 JD 和评分标准',
    text: '上海招聘数据分析师，要求 3 年经验、本科，熟悉 SQL 和 Python。请生成 JD 和评分标准。',
  },
  { icon: FileUser, title: '筛选简历', text: '帮我筛选一份简历。' },
  { icon: UsersRound, title: '制定面试方案', text: '为已进入面试的候选人生成面试方案。' },
  {
    icon: Mail,
    title: '起草招聘邮件',
    text: '请起草一封数据分析师岗位的面试邀请邮件，邀请候选人回复本周适合线上面试的时间，署名招聘团队。',
  },
  {
    icon: ClipboardList,
    title: '生成培训试卷',
    text: '出一份培训试卷，单选、多选、判断、简答各 1 题，共 4 题，总分 100 分。',
  },
  { icon: BookOpen, title: '查询员工制度', text: '试用期转正申请要提前多久提交？' },
  { icon: ListChecks, title: '查看招聘岗位', text: '查看我的岗位列表' },
]

type Message = Pick<AgentMessage, 'id' | 'role' | 'content' | 'context'> & {
  seq?: number
  progress?: string
}
const router = useRouter()
const route = useRoute()
const history = ref<InstanceType<typeof ConversationHistory>>()
const thread = ref<HTMLElement>()
const input = ref<HTMLTextAreaElement>()
const showHistory = ref(false)
const current = ref('')
const draft = ref('')
if (!route.query.conversation_id) onIntentPrefill(router, ({ q }) => (draft.value = q))
const messages = ref<Message[]>([])
const card = ref<AgentCard | null>(null)
const hasOlder = ref(false)
const loading = ref(false)
const deleting = ref(false)
const sending = ref(false)
const submittingMail = ref(false)
const notice = ref('')
const error = ref('')
const needsReload = ref(false)
const processing = computed(() => messages.value.at(-1)?.context.status === 'processing')
const busy = computed(() => loading.value || sending.value || deleting.value)
const locked = computed(() => busy.value || processing.value || needsReload.value)
const pageSize = 30
const abandoned = '已开始新需求，上一张确认卡已失效。'
let page = 1
let timer: number | undefined
let controller: AbortController | undefined
let createKey = crypto.randomUUID()
let left = false

function explain(e: unknown) {
  if (!(e instanceof ApiError)) return '请求失败，请稍后重试'
  if (e.code === 'CONFIRMATION_DUPLICATE') return '该确认已处理，请刷新查看结果。'
  if (e.code === 'CONFIRMATION_ABANDONED' || e.code === 'CONFIRMATION_MISSING')
    return '该确认已失效，请刷新后重新发起。'
  return e.message
}

// 同一确认的输入按顺序送达，只保留最后一份待写草稿。提交、切换前等待草稿写完。
const draftState = ref('')
let changed: Record<string, unknown> | undefined
let patching: Promise<boolean> | undefined
let debounce: number | undefined
function edit(values: Record<string, unknown>) {
  changed = values
  draftState.value = 'saving'
  window.clearTimeout(debounce)
  debounce = window.setTimeout(flush, 350)
}

function flush(): Promise<boolean> {
  window.clearTimeout(debounce)
  if (patching) return patching
  if (!changed || !card.value) return Promise.resolve(true)
  patching = saveDraft(current.value, card.value.digest).finally(() => {
    patching = undefined
  })
  return patching
}

async function saveDraft(id: string, digest: string) {
  while (changed) {
    const values = changed
    changed = undefined
    try {
      await agentApi.patch(id, digest, values)
    } catch (e) {
      if (left || current.value !== id || card.value?.digest !== digest) return false
      if (e instanceof ApiError && e.status === 409) {
        await restore(id)
        error.value = explain(e)
      } else {
        changed ??= values
        draftState.value = 'failed'
        error.value = '填写内容未保存。' + explain(e)
      }
      return false
    }
    if (left || current.value !== id || card.value?.digest !== digest) return false
  }
  draftState.value = 'saved'
  error.value = ''
  return true
}

function clearDraft() {
  window.clearTimeout(debounce)
  changed = undefined
  draftState.value = ''
}

function scroll(force = false) {
  const box = thread.value
  if (box && (force || box.scrollHeight - box.scrollTop - box.clientHeight < 100)) {
    void nextTick(() => {
      box.scrollTop = box.scrollHeight
    })
  }
}

function updateUrl() {
  return router.replace({
    path: '/agent',
    query: current.value ? { conversation_id: current.value } : {},
  })
}

// 消息用于回读产物，确认卡只认待确认接口。处理中刷新后，等待原请求到达终态。
async function restore(id: string, poll = false) {
  window.clearTimeout(timer)
  clearDraft()
  if (!poll) {
    showHistory.value = false
    messages.value = []
    card.value = null
    if (id !== current.value || !id) draft.value = ''
    current.value = id
    createKey = crypto.randomUUID()
    hasOlder.value = needsReload.value = false
    notice.value = error.value = ''
  }
  if (!id) {
    await nextTick()
    input.value?.focus()
    return
  }
  loading.value = true
  try {
    const [result, pending] = await Promise.all([
      agentApi.messages(id, 1, pageSize),
      agentApi.pending(id),
    ])
    if (left || current.value !== id) return
    messages.value = result.items
    page = 1
    hasOlder.value = result.total > pageSize
    card.value = pending
    scroll(!poll)
    if (processing.value) timer = window.setTimeout(() => void restore(id, true), 2000)
  } catch (e) {
    needsReload.value = true
    error.value = '无法恢复对话。' + explain(e)
  } finally {
    loading.value = false
  }
}

async function open(id: string) {
  if (busy.value || left) return
  loading.value = true
  try {
    if (!(await flush()) || left) return
    await restore(id)
    if (!left) await updateUrl()
  } finally {
    loading.value = false
  }
}

function removed(id: string) {
  if (current.value !== id) return
  void restore('')
  void updateUrl()
}

async function older() {
  const el = thread.value!
  const height = el.scrollHeight
  const first = messages.value[0].seq!
  loading.value = true
  error.value = ''
  try {
    while (hasOlder.value && !left) {
      const result = await agentApi.messages(current.value, page + 1, pageSize)
      page++
      hasOlder.value = page * pageSize < result.total
      // 本页追加消息后，下一页可能重叠。按服务端序号去重。
      const rows = result.items.filter((item) => item.seq < first)
      if (rows.length) {
        messages.value.unshift(...rows)
        await nextTick()
        el.scrollTop += el.scrollHeight - height
        break
      }
    }
  } catch (e) {
    error.value = '读取更早消息失败。' + explain(e)
  } finally {
    loading.value = false
  }
}

function eventsFor(answer: Message) {
  const handlers: AgentEvents = {
    onText(text) {
      answer.content += text
      scroll()
    },
    onProgress(_node, step, status) {
      if (status === 'running') answer.progress = step
      scroll()
    },
    onArtifact(item) {
      answer.context.artifacts!.push(item)
      if (item.kind === 'resume_evaluation' || item.kind === 'interview_plan') {
        notificationRevision.value++
      }
      scroll()
    },
    onInterrupt(next) {
      card.value = next
      scroll(true)
    },
    onSources(sources) {
      Object.assign(answer.context, sources)
    },
  }
  return handlers
}

function fill(text: string) {
  draft.value = text
  input.value?.focus()
}

function onEnter(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229 || event.shiftKey) return
  event.preventDefault()
  if (!event.repeat) void send()
}

async function send(values?: Record<string, unknown>, file?: File) {
  const question = draft.value.trim()
  const pending = card.value
  if (locked.value || (values ? !pending : !question)) return
  sending.value = true
  error.value = notice.value = ''
  let answer: Message | undefined
  controller = new AbortController()
  const { signal } = controller
  try {
    if (!(await flush()) || left) return
    clearDraft()
    if (!current.value) {
      const created = await agentApi.create([...question].slice(0, 40).join(''), createKey)
      if (left) return
      current.value = created.id
      await updateUrl()
    }
    signal.throwIfAborted()
    if (!values) draft.value = ''
    answer = reactive<Message>({
      id: crypto.randomUUID(),
      role: 'assistant',
      content: '',
      context: { status: 'processing', artifacts: [] },
    })
    messages.value.push(
      {
        id: crypto.randomUUID(),
        role: 'user',
        content: !values
          ? question
          : pending!.type === 'email'
            ? '确认并发送邮件'
            : '确认 · ' + pending!.title,
        context: { status: 'complete' },
      },
      answer,
    )
    scroll(true)
    const handlers = eventsFor(answer)
    let result
    if (values && pending) {
      const confirmed = { ...values, digest: pending.digest }
      submittingMail.value = pending.type === 'email'
      result = submittingMail.value
        ? await agentApi.sendEmail(current.value, confirmed, handlers, signal)
        : await agentApi.resume(current.value, confirmed, file, handlers, signal)
    } else {
      result = await agentApi.chat(current.value, question, handlers, signal)
    }
    if (left) return
    answer.content = result.response
    answer.context = {
      ...answer.context,
      status: 'complete',
      saved: result.saved,
      artifacts: result.artifacts,
    }
    if (result.abandoned) notice.value = abandoned
    if (!result.requires_confirmation) card.value = null
    else if (card.value === pending) {
      // 同一需求的补充轮不会再次触发中断。卡片暂时不可读时保留这轮已收到的回复。
      try {
        card.value = await agentApi.pending(current.value)
      } catch (e) {
        needsReload.value = true
        error.value = '确认卡读取失败。' + explain(e)
      }
    }
    if (!result.message_id) {
      error.value = '本次回复未写入对话历史，请刷新核对。'
      needsReload.value = true
    }
    scroll(true)
  } catch (e) {
    if (left) return
    if (!answer) {
      error.value = explain(e)
    } else if (
      e instanceof ApiError &&
      e.status &&
      (!submittingMail.value || (e.status < 500 && e.status !== 408))
    ) {
      // 流开始前被拒绝，不将本地占位作为真实消息保留。
      messages.value.splice(-2)
      if (!values) draft.value = question
      if (e.status === 409) await restore(current.value)
      error.value = explain(e)
    } else {
      const interrupted = signal.aborted || (e instanceof ApiError && e.code === 'STREAM_INTERRUPTED')
      const partial = answer.content || answer.context.artifacts?.length
      answer.context.status = interrupted ? 'interrupted' : partial ? 'partial' : 'failed'
      if (e instanceof ApiError && e.details.abandoned) notice.value = abandoned
      if (submittingMail.value) {
        // 可能已提交给邮件服务器。网络中断和服务器异常都不能当作明确拒收。
        answer.context.error =
          e instanceof ApiError && e.code === 'MAIL_SUBMISSION_UNKNOWN'
            ? e.message
            : '未收到完整的邮件提交结果，请刷新并核对发件记录，避免重复发送。'
      } else {
        answer.context.error = signal.aborted ? '已停止接收，请刷新核对处理结果。' : explain(e)
      }
      // 断流时可能已有部分写入。只读恢复，绝不自动重放已提交的动作。
      needsReload.value = true
      scroll(true)
    }
  } finally {
    controller = undefined
    submittingMail.value = false
    sending.value = false
    if (!left && current.value) void history.value?.load()
    if (!left && !card.value) void nextTick(() => input.value?.focus())
  }
}

onMounted(() => {
  if (typeof route.query.conversation_id === 'string') void restore(route.query.conversation_id)
  window.addEventListener('pagehide', flush)
})
onBeforeRouteUpdate(async (to) => {
  const id = String(to.query.conversation_id || '')
  if (id === current.value) return
  if (busy.value || !(await flush())) return false
  await restore(id)
})
onBeforeRouteLeave(async (to) => {
  if (to.path !== '/login' && !(await flush())) return window.confirm('填写内容尚未保存，确定离开？')
})
onBeforeUnmount(() => {
  left = true
  window.clearTimeout(timer)
  clearDraft()
  controller?.abort()
  window.removeEventListener('pagehide', flush)
})
</script>

<template>
  <header class="top">
    <h1>智能助手</h1>
    <div class="actions">
      <button
        class="btn history-toggle"
        :aria-expanded="showHistory"
        @click="showHistory = !showHistory"
      >
        <History :size="16" />历史会话
      </button>
      <button class="btn primary" :disabled="busy" @click="open('')"><Plus :size="17" />新建对话</button>
    </div>
  </header>
  <div class="layout">
    <ConversationHistory
      ref="history"
      :class="{ expanded: showHistory }"
      :current="current"
      :locked="busy"
      :list="agentApi.list"
      @deleting="deleting = $event"
      @open="open"
      @removed="removed"
    >
      <p class="hint">仅显示智能助手中的对话</p>
    </ConversationHistory>
    <section class="card chat" aria-label="智能助手对话">
      <header v-if="current" class="bar">
        <span v-if="processing || sending" role="status">正在处理…</span>
        <span v-else-if="card && !needsReload" class="pending">等待你确认</span>
        <span v-else>{{ loading ? '正在读取对话…' : '当前对话' }}</span>
        <button :disabled="busy" aria-label="刷新对话" @click="open(current)">
          <RefreshCw :size="14" />刷新对话
        </button>
      </header>
      <div ref="thread" class="thread" role="log" aria-label="对话消息">
        <button v-if="hasOlder" class="older" :disabled="locked" @click="older">加载更早消息</button>
        <section v-if="!messages.length && !card && !locked" class="welcome">
          <span class="icon"><Sparkles :size="27" /></span>
          <h2>今天想处理什么工作？</h2>
          <p>直接描述需求，或从下面选择一项开始。</p>
          <div class="starters">
            <button v-for="s in starters" :key="s.title" @click="fill(s.text)">
              <component :is="s.icon" :size="18" />
              {{ s.title }}<ArrowUpRight :size="14" />
            </button>
          </div>
        </section>
        <template v-for="item in messages" :key="item.id">
          <div v-if="item.role === 'user'" class="question">{{ item.content }}</div>
          <AgentReply v-else :content="item.content" :context="item.context" :progress="item.progress" />
        </template>
        <p class="notice" v-if="notice" role="status">{{ notice }}</p>
        <div v-if="card && !needsReload" v-show="!sending || !!draftState" class="pending-card">
          <Confirmation :key="card.digest" :card="card" :busy="locked" @change="edit" @confirm="send" />
          <p v-if="draftState" class="draft" role="status">
            {{
              draftState === 'saving'
                ? '正在保存填写内容…'
                : draftState === 'saved'
                  ? '已保存填写内容'
                  : '填写内容未保存'
            }}
            <button v-if="draftState === 'failed'" :disabled="busy" @click="flush">重试保存</button>
          </p>
        </div>
      </div>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <p v-if="needsReload" class="notice" role="alert">请刷新对话，核对最新进度和已保存的记录。</p>
      <form @submit.prevent="send()">
        <div class="composer">
          <textarea
            ref="input"
            :disabled="locked"
            v-model="draft"
            maxlength="4000"
            rows="2"
            aria-label="输入消息"
            :placeholder="
              card?.type === 'email'
                ? '输入消息与助手对话，发送邮件请使用草稿上的确认按钮…'
                : card
                  ? '补充当前需求，或描述另一项工作…'
                  : '描述招聘、邮件、出题需求，或询问公司制度…'
            "
            @keydown.enter="onEnter"
          />
          <div class="actions">
            <span class="shortcut">Enter 发送消息 · Shift + Enter 换行</span>
            <span>{{ draft.length }} / 4000</span>
            <button v-if="submittingMail" class="btn" type="button" disabled>正在提交邮件…</button>
            <button v-else-if="sending" class="btn" type="button" @click="controller?.abort()">
              <Square :size="14" />停止接收
            </button>
            <button v-else type="submit" class="btn primary" :disabled="locked || !draft.trim()">
              <Send :size="15" />{{ card?.type === 'email' ? '发送消息' : '发送' }}
            </button>
          </div>
        </div>
        <p class="hint">
          写入或删除业务记录前会请你确认。真实模式下，对话和相关材料可能发送给模型服务。
        </p>
      </form>
    </section>
  </div>
</template>

<style scoped>
.top,
.actions,
.bar,
.bar button,
.starters button {
  display: flex;
  align-items: center;
  gap: 9px;
}
.top,
.bar {
  justify-content: space-between;
}
.top {
  margin-bottom: 18px;
}
h1 {
  font-size: 26px;
}
.history-toggle {
  display: none;
}
.layout {
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
.hint,
.draft {
  color: var(--muted);
  margin: 6px 0 14px;
  font-size: 12px;
}
.chat {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: clamp(550px, calc(100dvh - 201px), 1040px);
}
.bar {
  color: var(--muted);
  padding: 13px 22px;
  font-size: 13px;
  border-bottom: 1px solid var(--line);
}
.bar button {
  gap: 5px;
}
.bar button:hover,
.pending,
.older,
.draft button {
  color: var(--primary);
}
.pending {
  font-weight: 600;
}
.thread {
  min-height: 130px;
  flex: 1;
  padding: 24px clamp(18px, 4vw, 46px);
  overflow: auto;
  overflow-wrap: anywhere;
  overscroll-behavior: contain;
}
.older {
  display: block;
  margin: 0 auto 16px;
}
.welcome {
  max-width: 580px;
  margin: clamp(12px, 6dvh, 76px) auto 0;
  text-align: center;
}
.icon {
  display: inline-grid;
  place-items: center;
  width: 54px;
  height: 54px;
  color: var(--primary);
  background: #efeeff;
  border-radius: 16px;
}
h2 {
  margin: 14px 0 5px;
  font-size: 22px;
}
.welcome p {
  color: var(--muted);
}
.starters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 26px;
}
.starters button {
  padding: 15px;
  font-size: 14px;
  font-weight: 550;
  border: 1px solid var(--line);
  border-radius: 10px;
  text-align: left;
}
.starters button:last-child:nth-child(odd) {
  grid-column: 1/-1;
}
.starters button:hover {
  background: #f8f8ff;
  border-color: #cfcaff;
  color: var(--primary);
}
.starters svg:first-child {
  color: var(--primary);
}
.starters svg:last-child {
  margin-left: auto;
  color: #8491a8;
}
.question {
  max-width: 85%;
  width: fit-content;
  white-space: pre-wrap;
  background: #eeedff;
  color: #282566;
  border-radius: 14px 14px 3px;
  padding: 10px 16px;
  margin: 24px 0 20px auto;
  line-height: 1.75;
}
.question:first-child {
  margin-top: 0;
}
.pending-card {
  margin: 16px 0 0;
}
.draft {
  text-align: right;
  margin-bottom: 0;
}
.error,
.notice {
  margin: 8px 20px 0;
}
.notice {
  border-radius: 8px;
  background: #f1f3fb;
  color: #455578;
  padding: 8px 12px;
  font-size: 13px;
}
.thread .notice {
  margin: 12px 0;
}
form {
  padding: 8px 20px 12px;
}
.composer {
  padding: 10px 12px;
  border: 1px solid #ced6e8;
  border-radius: 12px;
}
.composer:focus-within {
  border-color: #7a73ee;
  box-shadow: 0 0 0 3px #5146dd12;
}
textarea {
  resize: none;
  display: block;
  font-size: 15px;
  padding: 2px;
  border: 0;
  box-shadow: none;
  background: white;
}
.composer .actions {
  margin-top: 6px;
  color: var(--muted);
  font-size: 12px;
}
.composer button {
  margin-left: auto;
  min-height: 34px;
  padding: 6px 17px;
  font-size: 14px;
}
form .hint {
  text-align: center;
  margin: 7px 0 0;
}
@container workspace (max-width: 780px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
  .history-toggle {
    display: inline-flex;
  }
  aside:not(.expanded) {
    display: none;
  }
  h1 {
    font-size: 21px;
  }
  .welcome {
    margin-top: 12px;
  }
  .thread {
    padding: 16px;
  }
  form {
    padding: 8px 12px 10px;
  }
  .bar {
    padding: 12px 16px;
  }
}
@media (max-width: 550px) {
  .top,
  .actions {
    gap: 5px;
  }
  .top button {
    font-size: 13px;
    padding-inline: 8px;
  }
  .starters {
    grid-template-columns: 1fr;
    gap: 6px;
    margin-top: 16px;
  }
  .starters button {
    padding: 10px 12px;
  }
  .icon {
    display: none;
  }
  h2 {
    font-size: 18px;
    margin-top: 0;
  }
  .welcome p,
  .hint {
    font-size: 12px;
  }
  .shortcut {
    display: none;
  }
  .welcome {
    margin-top: 0;
  }
  .chat {
    height: clamp(570px, calc(100dvh - 248px), 780px);
  }
}
</style>
