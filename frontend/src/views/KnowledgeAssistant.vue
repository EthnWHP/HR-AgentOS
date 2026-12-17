<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, reactive } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { BookOpen, MessagesSquare, Plus, Send, Square } from 'lucide-vue-next'
import { api, ApiError, type KnowledgeBase, type KnowledgeMessage } from '../api'
import { onIntentPrefill } from '../utils/intent'
import KnowledgeHistory from './KnowledgeHistory.vue'
import KnowledgeReply from './KnowledgeReply.vue'

type ChatMessage = Pick<KnowledgeMessage, 'role' | 'content' | 'context' | 'id'> & { unsaved?: boolean }
const route = useRoute()
const router = useRouter()
const history = ref<InstanceType<typeof KnowledgeHistory>>()
const thread = ref<HTMLElement>()
const input = ref<HTMLTextAreaElement>()
const bases = ref<KnowledgeBase[]>([])
const chatModel = ref('')
const embeddingsLive = ref(false)
const catalogError = ref('')
const selected = ref(String(route.query.kb_id ?? ''))
const searchable = computed(() => bases.value.filter((base) => base.is_searchable))
const missing = computed(
  () => !!selected.value && !searchable.value.some((base) => base.id === selected.value),
)
const current = ref('')
const messages = ref<ChatMessage[]>([])
const draft = ref('')
let scopeFromIntent = false
if (!route.query.conversation_id) {
  onIntentPrefill(router, ({ q, kb_id }) => {
    draft.value = q
    selected.value = kb_id ?? ''
    scopeFromIntent = !!kb_id
  })
}
const messageError = ref('')
const loading = ref(false)
const sending = ref(false)
const deleting = ref(false)
const busy = computed(() => loading.value || sending.value || deleting.value)
const hasOlder = ref(false)
const processing = computed(() => messages.value.at(-1)?.context.status === 'processing')
const available = computed(
  () => !busy.value && !processing.value && !!chatModel.value && !missing.value && !messageError.value,
)
const suggestions = [
  '试用期转正需要提前多久申请？',
  '新员工报到要准备哪些材料？',
  '临时借用办公设备需要哪些手续？',
]
const pageSize = 40
let page = 1
let firstSeq = 0
let timer: number | undefined
let controller: AbortController | undefined
let createKey = crypto.randomUUID()
let left = false

async function catalog() {
  catalogError.value = ''
  try {
    const first = await api.listKnowledgeBases(1, 100)
    const libraries = [...first.items]
    for (let n = 2; (n - 1) * first.size < first.total && !left; n++) {
      const next = await api.listKnowledgeBases(n, 100)
      libraries.push(...next.items)
    }
    bases.value = libraries
    chatModel.value = first.chat_model || 'demo'
    embeddingsLive.value = first.embedding_model !== 'demo'
  } catch (e) {
    catalogError.value = e instanceof ApiError ? e.message : '无法读取知识库，请重试'
  }
}

function updateUrl() {
  if (left) return
  const query = current.value
    ? { conversation_id: current.value }
    : { kb_id: scopeFromIntent ? undefined : selected.value || undefined }
  return router.replace({ path: '/knowledge/ask', query })
}

function changeScope() {
  scopeFromIntent = false
  if (!current.value) void updateUrl()
}

function scroll(force = false) {
  const box = thread.value
  if (box && (force || box.scrollHeight - box.scrollTop - box.clientHeight < 80)) {
    void nextTick(() => {
      box.scrollTop = box.scrollHeight
    })
  }
}

function clearChat() {
  window.clearTimeout(timer)
  messages.value = []
  current.value = ''
  draft.value = messageError.value = ''
  hasOlder.value = false
  createKey = crypto.randomUUID()
}
function newChat() {
  clearChat()
  if (missing.value) selected.value = ''
  void updateUrl()
  input.value?.focus()
}

async function open(id: string, poll = false) {
  if (busy.value || left) return
  if (!poll) {
    clearChat()
    current.value = id
    void updateUrl()
  }
  loading.value = true
  try {
    const data = await api.listMessages(id, 1, pageSize)
    if (left || current.value !== id) return
    messages.value = data.items
    selected.value = data.items.at(-1)?.context.knowledge_base_id || ''
    page = 1
    firstSeq = data.items[0]?.seq ?? 0
    hasOlder.value = data.total > pageSize
    scroll(!poll)
    if (processing.value) timer = window.setTimeout(() => void open(id, true), 2000)
  } catch (e) {
    messageError.value = e instanceof ApiError ? e.message : '历史消息读取失败'
  } finally {
    loading.value = false
  }
}

async function older() {
  loading.value = true
  const height = thread.value!.scrollHeight
  try {
    // 新消息会把上一页的末尾推入下一页。按持久化序号去重。
    while (hasOlder.value) {
      const data = await api.listMessages(current.value, page + 1, pageSize)
      page++
      hasOlder.value = page * pageSize < data.total
      const previous = data.items.filter((row) => row.seq < firstSeq)
      if (previous.length) {
        firstSeq = previous[0].seq
        messages.value.unshift(...previous)
        await nextTick()
        if (thread.value) thread.value.scrollTop += thread.value.scrollHeight - height
        break
      }
    }
  } catch {
    messageError.value = '更早的消息读取失败'
  } finally {
    loading.value = false
  }
}

function fill(text: string) {
  draft.value = text
  input.value?.focus()
}

function onEnter(event: KeyboardEvent) {
  // 输入法用回车确认候选词，部分浏览器此时只会给出 229。
  if (event.isComposing || event.keyCode === 229 || event.shiftKey) return
  event.preventDefault()
  if (!event.repeat) void send()
}

async function send() {
  const question = draft.value.trim()
  if (!available.value || !question || [...question].length > 2000) return
  sending.value = true
  draft.value = ''
  const kb = selected.value || null
  const answer = reactive<ChatMessage>({
    id: crypto.randomUUID(),
    role: 'assistant',
    content: '',
    context: { knowledge_base_id: kb, status: 'processing' },
  })
  messages.value.push(
    {
      id: crypto.randomUUID(),
      role: 'user',
      content: question,
      context: { knowledge_base_id: kb, status: 'complete' },
    },
    answer,
  )
  scroll(true)
  controller = new AbortController()
  const { signal } = controller
  try {
    if (!current.value) {
      const created = await api.createKnowledgeConversation(
        [...question].slice(0, 40).join(''),
        createKey,
      )
      if (left) return
      current.value = created.id
      await updateUrl()
    }
    signal.throwIfAborted()
    const result = await api.askKnowledge(
      current.value,
      question,
      kb,
      (data) => {
        Object.assign(answer.context, data)
        scroll()
      },
      (text) => {
        answer.content += text
        scroll()
      },
      signal,
    )
    answer.content = result.response
    answer.context.status = 'complete'
    answer.unsaved = !result.saved
  } catch (e) {
    const error = e instanceof ApiError ? e : undefined
    const context = answer.context
    if (error?.details.status === 'partial') {
      context.status = 'partial'
      context.error = error.message
    } else if (
      signal.aborted ||
      ['STREAM_INTERRUPTED', 'CHAT_INTERRUPTED', 'CHAT_CONNECTION'].includes(error?.code ?? '')
    ) {
      context.status = answer.content.trim() ? 'partial' : 'interrupted'
      context.error = signal.aborted ? '已停止生成，本次回答不完整。' : '连接中断，请核对历史或重试。'
    } else if (error?.code === 'EMPTY_CONTENT') {
      context.status = 'empty'
      answer.content = ''
    } else {
      answer.unsaved = error?.details.stage === 'persist' || error?.code === 'SAVE_FAILED'
      context.status = answer.content.trim() ? 'partial' : 'failed'
      context.error = error?.message || '提问失败，请稍后重试'
    }
  } finally {
    controller = undefined
    sending.value = false
    if (current.value && !left) void history.value?.load()
    scroll()
  }
}

function retry(index: number) {
  const original = messages.value[index - 1]
  selected.value = original.context.knowledge_base_id || ''
  fill(original.content)
  void send()
}

onMounted(() => {
  void catalog()
  if (route.query.conversation_id) void open(String(route.query.conversation_id))
})
onBeforeUnmount(() => {
  left = true
  window.clearTimeout(timer)
  controller?.abort()
})
</script>

<template>
  <header class="top">
    <div>
      <h1>制度问答</h1>
      <p>就员工制度提问，展开参考来源核对条款。</p>
    </div>
    <button class="btn primary" :disabled="busy" @click="newChat"><Plus :size="17" />新建会话</button>
  </header>
  <div class="layout">
    <KnowledgeHistory
      ref="history"
      :current="current"
      :locked="busy"
      @deleting="deleting = $event"
      :bases="bases"
      @open="open"
      @removed="(id) => id === current && newChat()"
    />
    <section class="card chat">
      <div class="scope">
        <label><BookOpen :size="17" />检索范围</label>
        <select
          v-model="selected"
          aria-label="检索范围"
          :disabled="busy || !chatModel || processing"
          @change="changeScope"
        >
          <option value="">全部可检索知识库</option>
          <option v-if="missing" :value="selected" disabled>原知识库不可用</option>
          <option v-for="base in searchable" :key="base.id" :value="base.id">
            {{ base.name }} · {{ base.is_owner ? '我的' : '公开库 ' + base.id.slice(0, 6) }} ·
            {{ base.document_count }} 份文档
          </option>
        </select>
      </div>
      <p v-if="catalogError" role="alert" class="error">
        {{ catalogError }} <button @click="catalog">重新加载</button>
      </p>
      <p v-else-if="missing && chatModel" role="alert" class="error">
        该知识库不可用，请重新选择检索范围。
      </p>
      <div ref="thread" class="thread" role="log" aria-label="问答消息">
        <button v-if="hasOlder" class="earlier" :disabled="busy || processing" @click="older">
          加载更早消息
        </button>
        <p v-if="messageError" class="error" role="alert">
          {{ messageError }} <button @click="open(current)">重新加载</button>
        </p>
        <p v-else-if="loading && !messages.length" role="status">正在读取会话…</p>
        <div v-else-if="!messages.length" class="welcome">
          <div class="icon"><MessagesSquare :size="28" /></div>
          <h2>想了解哪项制度？</h2>
          <p v-if="chatModel && !searchable.length">
            暂无可检索的知识库，可先<RouterLink to="/knowledge">上传制度文档</RouterLink>。
          </p>
          <p v-else>可以选择一个知识库，也可以在全部可访问的资料中查找。</p>
          <div class="suggestions">
            <button v-for="text in suggestions" :key="text" @click="fill(text)">{{ text }}</button>
          </div>
        </div>
        <template v-for="(item, i) in messages" :key="item.id">
          <div v-if="item.role === 'user'" class="question">{{ item.content }}</div>
          <KnowledgeReply
            v-else-if="item.role === 'assistant'"
            :content="item.content"
            :context="item.context"
            :unsaved="
              item.unsaved ||
              item.context.failure_code === 'SAVE_FAILED' ||
              (item.context.status === 'complete' && item.context.saved === false)
            "
            :retryable="available && messages[i - 1]?.role === 'user'"
            @retry="retry(i)"
          />
        </template>
      </div>
      <form @submit.prevent="send">
        <div class="composer">
          <textarea
            ref="input"
            v-model="draft"
            aria-label="提问内容"
            placeholder="输入制度问题，或继续追问…"
            rows="2"
            maxlength="2000"
            :disabled="!available"
            @keydown.enter="onEnter"
          />
          <div class="actions">
            <span
              ><span class="shortcut">Enter 发送 · Shift + Enter 换行　</span>{{ [...draft].length }} /
              2000</span
            >
            <button v-if="sending" class="btn" type="button" @click="controller?.abort()">
              <Square :size="14" />停止生成
            </button>
            <button v-else class="btn primary" :disabled="!available || !draft.trim()">
              <Send :size="15" />发送
            </button>
          </div>
        </div>
        <p v-if="chatModel" class="privacy">
          {{ chatModel === 'demo' ? '离线演示' : chatModel }} ·
          {{
            chatModel !== 'demo'
              ? '问题、近期对话和匹配片段会发送至阿里云百炼。'
              : embeddingsLive
                ? '检索问题会发送至阿里云百炼生成向量。'
                : '使用本地数据模拟回答。'
          }}
        </p>
      </form>
    </section>
  </div>
</template>

<style scoped>
.top,
.scope,
.scope label,
.actions,
.suggestions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.top,
.actions {
  justify-content: space-between;
}
.top {
  margin-bottom: 22px;
}
h1 {
  font-size: 26px;
}
h2 {
  font-size: 20px;
}
p {
  color: var(--muted);
  margin-top: 4px;
}
.layout {
  display: grid;
  grid-template-columns: 270px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
.chat {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: clamp(550px, calc(100dvh - 212px), 900px);
}
.scope {
  padding: 15px 24px;
  border-bottom: 1px solid var(--line);
  gap: 14px;
}
.scope label {
  font-weight: 550;
  flex: none;
}
.scope label svg {
  color: var(--primary);
}
.scope select {
  max-width: 410px;
  min-width: 0;
  padding: 8px;
}
.thread {
  flex: 1;
  min-height: 120px;
  padding: 22px 24px;
  overflow: auto;
  overscroll-behavior: contain;
}
.error {
  margin: 12px 20px 0;
  color: #aa2038;
}
.error button,
.earlier {
  text-decoration: underline;
}
.earlier {
  display: block;
  margin: auto;
  color: var(--primary);
  font-size: 13px;
}
.welcome {
  text-align: center;
  padding: clamp(20px, 5dvh, 64px) 8px 0;
}
.icon {
  display: inline-grid;
  place-items: center;
  padding: 15px;
  background: #eeedff;
  color: var(--primary);
  border-radius: 16px;
  margin-bottom: 14px;
}
.suggestions {
  flex-wrap: wrap;
  justify-content: center;
  margin: 18px auto 0;
  max-width: 660px;
}
.suggestions button {
  border: 1px solid var(--line);
  padding: 8px 13px;
  border-radius: 20px;
  color: #42526a;
  font-size: 13px;
}
.suggestions button:hover {
  background: #f6f5ff;
  color: var(--primary);
  border-color: #cfcaff;
}
.question {
  margin: 0 0 20px auto;
  padding: 10px 16px;
  max-width: 85%;
  width: fit-content;
  background: #efeeff;
  color: #282566;
  border-radius: 14px 14px 3px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.75;
}
.answer + .question {
  margin-top: 26px;
}
form {
  padding: 12px 20px 14px;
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
  display: block;
  box-shadow: none;
  border: 0;
  padding: 2px 3px;
  resize: none;
  font-size: 15px;
  line-height: 1.55;
}
textarea:disabled {
  background: white;
}
.actions {
  margin-top: 6px;
  color: var(--muted);
  font-size: 12px;
}
.actions .btn {
  min-height: 34px;
  padding: 6px 17px;
  font-size: 14px;
}
.privacy {
  margin-top: 8px;
  text-align: center;
  font-size: 12px;
  overflow-wrap: anywhere;
}
@container workspace (max-width: 780px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 14px;
  }
  .chat {
    grid-row: 1;
    height: clamp(510px, calc(100dvh - 190px), 720px);
  }
  .thread {
    padding: 16px;
  }
  .scope {
    padding: 12px 14px;
    gap: 9px;
  }
  .scope label {
    font-size: 13px;
    gap: 6px;
  }
  form {
    padding: 9px 12px;
  }
}
@media (max-width: 540px) {
  h1 {
    font-size: 22px;
  }
  .top {
    margin-bottom: 14px;
  }
  .top p,
  .shortcut {
    display: none;
  }
  .welcome {
    padding: 4px 0;
  }
  .welcome p {
    font-size: 13px;
  }
  .suggestions {
    margin-top: 12px;
    gap: 7px;
  }
  .suggestions button {
    padding: 6px 10px;
  }
  .icon {
    padding: 10px;
    margin-bottom: 6px;
  }
}
</style>
