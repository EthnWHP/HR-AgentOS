<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { CloudUpload, FileText, RefreshCw, Trash2 } from 'lucide-vue-next'
import { api, ApiError, type KnowledgeDocument } from '../api'
import { notificationRevision } from '../api/activity'
import KnowledgePager from './KnowledgePager.vue'
import KnowledgePreview from './KnowledgePreview.vue'

const props = defineProps<{ baseId: string; model: string; disabled: boolean }>()
const emit = defineEmits<{ count: [number]; busy: [boolean] }>()
const size = 10
const page = ref(1)
const total = ref(0)
const docs = ref<KnowledgeDocument[]>([])
const preview = ref<KnowledgeDocument>()
const message = ref('')
const error = ref('')
const rejected = ref<string[]>([])
const loading = ref(false)
const busy = ref(false)
const disabled = computed(() => loading.value || busy.value || props.disabled)
const labels = { completed: '已完成', failed: '处理失败', processing: '处理中' }
const date = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})
function bytes(value: number) {
  if (value < 1024) return value + ' B'
  if (value < 1024 * 1024) return (value / 1024).toFixed(1) + ' KiB'
  return (value / 1024 / 1024).toFixed(1) + ' MiB'
}

// 切库会卸载当前组件。旧轮询与分页请求不得把迟到的结果写到新列表。
let timer: number | undefined
let version = 0
let left = false
function stop() {
  window.clearTimeout(timer)
  version++
}
onBeforeUnmount(() => {
  left = true
  stop()
})

function poll() {
  const pending = docs.value.filter((doc) => doc.processing_status === 'processing')
  if (left || !pending.length) return
  const current = version
  timer = window.setTimeout(async () => {
    // 多文件处理中每轮只刷新一页，避免为每个文件并发发请求。
    if (pending.length > 1) return load(page.value, true)
    try {
      const doc = await api.getDocument(pending[0].id)
      if (current !== version) return
      if (doc.processing_status === 'failed') notificationRevision.value++
      docs.value = docs.value.map((item) => (item.id === doc.id ? doc : item))
      poll()
    } catch (e) {
      if (current !== version) return
      error.value = e instanceof ApiError ? e.message : '状态更新中断，请刷新列表'
    }
  }, 2000)
}

async function load(to: number, silent = false) {
  stop()
  const current = version
  loading.value = !silent
  error.value = ''
  try {
    const data = await api.listDocuments(props.baseId, to, size)
    if (current !== version) return
    const lastPage = Math.max(1, Math.ceil(data.total / size))
    if (to > lastPage) {
      await load(lastPage)
      return
    }
    if (
      silent &&
      data.items.some(
        (doc) =>
          doc.processing_status === 'failed' &&
          docs.value.some((old) => old.id === doc.id && old.processing_status === 'processing'),
      )
    )
      notificationRevision.value++
    docs.value = data.items
    total.value = data.total
    page.value = data.page
    emit('count', data.total)
    poll()
  } catch (e) {
    if (current !== version) return
    error.value = e instanceof ApiError ? e.message : '读取文档列表失败'
  } finally {
    if (current === version) loading.value = false
  }
}
onMounted(() => load(1))

function lock(value: boolean) {
  busy.value = value
  emit('busy', value)
  if (value) {
    stop()
    rejected.value = []
    error.value = message.value = ''
  }
}

function choose(event: Event) {
  const input = event.target as HTMLInputElement
  void upload(input.files)
  input.value = ''
}

function validate(file: File) {
  if (!/\.(pdf|docx|txt|md|markdown)$/i.test(file.name))
    return '请使用 PDF、DOCX、TXT、MD 或 MARKDOWN 格式'
  if (!file.size) return '文件为空'
  if (file.size > 50 * 1024 * 1024) return '文件超过 50 MiB'
}

async function upload(files?: FileList | null) {
  if (disabled.value || !files?.length) return
  const batch = Array.from(files)
  lock(true)
  let accepted = 0,
    reused = 0
  try {
    for (const [index, file] of batch.entries()) {
      if (left) return
      const reason = validate(file)
      if (reason) {
        rejected.value.push(file.name + '　' + reason)
        continue
      }
      message.value = '上传中（' + (index + 1) + '/' + batch.length + '）　' + file.name
      try {
        const result = await api.uploadDocument(props.baseId, file)
        if (result.reused) reused++
        accepted++
      } catch (e) {
        rejected.value.push(file.name + '　' + (e instanceof ApiError ? e.message : '上传失败，请重试'))
      }
    }
    if (left) return
    message.value = [
      accepted > reused ? '已提交 ' + (accepted - reused) + ' 份文档' : '',
      reused ? '已复用 ' + reused + ' 份已有文档' : '',
    ]
      .filter(Boolean)
      .join('，')
    if (accepted) await load(1)
    else poll()
  } finally {
    lock(false)
  }
}

async function remove(doc: KnowledgeDocument) {
  const warning =
    doc.processing_status === 'processing' ? '删除无法撤回已提交的模型请求。' : '此操作无法撤销。'
  if (disabled.value || !confirm('确定删除「' + doc.file_name + '」及其原件、分块和向量？' + warning))
    return
  lock(true)
  try {
    await api.deleteDocument(doc.id)
    if (doc.processing_status === 'failed') notificationRevision.value++
    if (left) return
    message.value = '文档已删除'
    // 即使刷新列表失败，也立即移除被删除的行及其检索结果。
    docs.value = docs.value.filter((item) => item.id !== doc.id)
    total.value--
    emit('count', total.value)
    await load(page.value)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '删除失败，请重试'
    poll()
  } finally {
    lock(false)
  }
}
</script>

<template>
  <section>
    <label
      class="drop"
      :class="{ disabled }"
      @dragover.prevent
      @drop.prevent="upload($event.dataTransfer?.files)"
    >
      <input
        aria-label="上传文档"
        type="file"
        multiple
        :disabled="disabled"
        accept=".pdf,.docx,.txt,.md,.markdown"
        @change="choose"
      />
      <CloudUpload :size="27" />
      <span>
        <b>{{ busy ? '正在处理…' : '点击上传文档或拖放到这里' }}</b>
        <small>可多选 PDF（含文字）、DOCX、TXT、MD、MARKDOWN，每份 ≤ 50 MiB、≤ 5,000 块</small>
      </span>
    </label>
    <p class="privacy" v-if="model === 'demo'">离线演示使用本地模拟向量，文档内容不会发送至模型服务。</p>
    <p class="privacy" v-else>
      上传后，文档正文将发送至阿里云百炼生成向量（{{ model }}）。请确认有权上传。
    </p>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <div v-if="rejected.length" class="error" role="alert">
      <div v-for="(reason, i) in rejected" :key="i">{{ reason }}</div>
    </div>

    <header>
      <h3>文档列表</h3>
      <button :disabled="disabled" @click="load(page)"><RefreshCw :size="14" />刷新列表</button>
    </header>
    <p v-if="loading" class="empty" role="status">正在读取文档…</p>
    <div v-else-if="error" class="error" role="alert">{{ error }}</div>
    <p v-else-if="!docs.length" class="empty">暂无文档，上传后可查看处理状态和分块内容。</p>
    <article v-for="doc in docs" :key="doc.id">
      <div class="row">
        <FileText :size="20" />
        <div class="file">
          <b>{{ doc.file_name }}</b>
          <small
            >{{ bytes(doc.file_size) }} · {{ date.format(new Date(doc.created_at)) }} ·
            {{ doc.chunk_count }} 块</small
          >
        </div>
        <span class="status" :class="doc.processing_status">{{ labels[doc.processing_status] }}</span>
        <div class="actions">
          <button
            v-if="doc.processing_status === 'completed'"
            :disabled="disabled"
            @click="preview = doc"
          >
            预览分块
          </button>
          <button class="delete" aria-label="删除文档" :disabled="disabled" @click="remove(doc)">
            <Trash2 :size="15" />删除
          </button>
        </div>
      </div>
      <p v-if="doc.processing_status === 'failed'" class="error">
        {{ doc.processing_error || '处理失败' }}。可重新上传原文件。
      </p>
      <p v-if="doc.processing_status === 'completed' && doc.embedding_model !== model" class="privacy">
        向量模型已变更，重新上传原文件后，此文档才能参与当前检索。
      </p>
    </article>
    <KnowledgePager label="文档" v-bind="{ page, size, total, disabled }" @change="load" />
    <KnowledgePreview v-if="preview" :doc="preview" @close="preview = undefined" />
  </section>
</template>

<style scoped>
section {
  padding: 20px 24px 8px;
  overflow-wrap: anywhere;
}
.drop,
header,
.row,
.actions,
button {
  display: flex;
  align-items: center;
  gap: 10px;
}
.drop {
  position: relative;
  justify-content: center;
  padding: 22px 14px;
  gap: 14px;
  border: 1px dashed #b8b8ef;
  border-radius: 10px;
  background: #fafaff;
  color: var(--primary);
  cursor: pointer;
}
.drop:hover,
.drop:focus-within {
  background: #f2f2ff;
  border-color: var(--primary);
}
.drop svg,
.row > svg {
  flex: none;
}
.drop input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  padding: 0;
}
.drop.disabled {
  cursor: wait;
  opacity: 0.7;
}
small,
.privacy,
.empty {
  display: block;
  font-size: 13px;
  color: var(--muted);
}
small {
  margin-top: 3px;
}
.privacy {
  margin-top: 8px;
  font-size: 12px;
}
.notice {
  color: #11775c;
  margin-top: 12px;
}
.error {
  margin-top: 8px;
}
header {
  justify-content: space-between;
  margin: 18px 0 10px;
}
h3 {
  font-size: 16px;
}
button {
  font-size: 13px;
  color: var(--primary);
  gap: 5px;
  padding: 5px 0;
}
button:hover:enabled {
  text-decoration: underline;
}
header button,
.delete {
  color: var(--muted);
}
.delete:hover:enabled {
  color: #aa2038;
}
article,
.empty {
  border-top: 1px solid var(--line);
  padding: 16px 0;
}
.empty {
  text-align: center;
  padding: 24px 0;
}
.row {
  gap: 14px;
}
.row > svg {
  color: var(--primary);
}
.file {
  flex: 1;
  min-width: 0;
}
.file small {
  font-size: 12px;
}
.actions {
  gap: 14px;
  justify-content: flex-end;
  min-width: 126px;
}
.status {
  border-radius: 6px;
  padding: 3px 9px;
  font-size: 12px;
  background: #f0efff;
  color: var(--primary);
}
.completed {
  background: #e7f7f1;
  color: #117257;
}
.failed {
  background: #fff2f3;
  color: #aa2038;
}
@media (max-width: 820px) {
  section {
    padding: 16px 16px 6px;
  }
}
@media (max-width: 560px) {
  .row {
    flex-wrap: wrap;
    gap: 8px;
  }
  .actions {
    width: 100%;
    justify-content: flex-end;
  }
  .drop {
    padding: 14px;
  }
  .drop small {
    font-size: 12px;
  }
}
</style>
