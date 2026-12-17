<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { CheckCircle2, CloudUpload, LoaderCircle, X } from 'lucide-vue-next'
import { api, ApiError, type Job } from '../api'
import { useSession } from '../stores/session'

interface Entry {
  file: File
  state: 'ready' | 'invalid' | 'running' | 'saved' | 'failed'
  message: string
}

const props = defineProps<{ jobs: Job[] }>()
const emit = defineEmits<{ saved: [id: string, count: number, jobId: string] }>()
const session = useSession()
const dialog = ref<HTMLDialogElement>()
const entries = ref<Entry[]>([])
const jobId = ref('')
const useDefault = ref(false)
const job = computed(() => props.jobs.find((item) => item.id === jobId.value))
const saved = computed(() => entries.value.filter((item) => item.state === 'saved').length)
const busy = ref(false)
const ready = computed(() => entries.value.some((item) => ['ready', 'failed'].includes(item.state)))
const canScore = computed(
  () => !busy.value && ready.value && job.value && (job.value.has_criteria || useDefault.value),
)

function open(id: string) {
  entries.value = []
  jobId.value = id
  useDefault.value = false
  dialog.value?.showModal()
}
defineExpose({ open })

function add(files?: FileList | null) {
  if (!files || busy.value) return
  for (const file of files) {
    let error = ''
    if (!/\.(pdf|docx?|txt|md|markdown)$/i.test(file.name)) error = '不支持该格式'
    else if (!file.size) error = '文件为空'
    else if (file.size > 10 * 1024 * 1024) error = '文件超过 10 MiB'
    entries.value.push({ file, state: error ? 'invalid' : 'ready', message: error || '待评分' })
  }
}
function choose(event: Event) {
  const input = event.target as HTMLInputElement
  add(input.files)
  input.value = ''
}

let left = false
onBeforeUnmount(() => {
  left = true
})
async function submit() {
  if (!canScore.value) return
  busy.value = true
  let lastId = ''
  let count = 0
  // 一份简历对应一次评价。失败后保留每份文件的进度，重试时跳过已保存的记录。
  for (const entry of entries.value) {
    if (left) return
    if (entry.state !== 'ready' && entry.state !== 'failed') continue
    entry.state = 'running'
    entry.message = '评分中…'
    try {
      const result = await api.evaluateResume(jobId.value, entry.file, useDefault.value)
      entry.state = 'saved'
      entry.message = result.total_score + ' 分 · 已保存'
      lastId = result.id
      count++
    } catch (error) {
      entry.state = 'failed'
      entry.message = error instanceof ApiError ? error.message : '评分失败，请检查网络'
    }
  }
  busy.value = false
  if (left) return
  if (lastId) emit('saved', lastId, count, jobId.value)
  if (entries.value.length === 1 && lastId) dialog.value?.close()
}
</script>

<template>
  <dialog
    ref="dialog"
    aria-labelledby="upload-title"
    @cancel="busy && $event.preventDefault()"
    @close="entries = []"
  >
    <header>
      <h2 id="upload-title">上传简历</h2>
      <button aria-label="关闭" :disabled="busy" @click="dialog?.close()"><X :size="19" /></button>
    </header>
    <template v-if="jobs.length">
      <label for="upload-job">招聘岗位</label>
      <select
        id="upload-job"
        v-model="jobId"
        aria-label="招聘岗位"
        :disabled="busy || !!saved"
        @change="useDefault = false"
      >
        <option value="">请选择招聘岗位</option>
        <option v-for="item in jobs" :key="item.id" :value="item.id">
          {{ item.title }}{{ item.status === 'archived' ? '（已归档）' : '' }} ·
          {{ item.location || item.id.slice(0, 8) }} ·
          {{ item.has_criteria ? '已有评分标准' : '未生成评分标准' }}
        </option>
      </select>
      <div v-if="job && !job.has_criteria" class="warning">
        该岗位未生成评分标准，建议先
        <RouterLink v-if="!busy" :to="'/recruitment/jd/' + job.id">制定岗位标准</RouterLink>
        <span v-else>制定岗位标准</span>。
        <label class="fallback">
          <input v-model="useDefault" type="checkbox" :disabled="busy || !!saved" />
          <span>本次使用通用评分标准<br />教育 20 · 经验 25 · 技能 25 · 项目 20 · 综合 10</span>
        </label>
      </div>
      <label class="dropzone" @dragover.prevent @drop.prevent="add($event.dataTransfer?.files)">
        <input
          type="file"
          multiple
          aria-label="选择简历文件"
          accept=".pdf,.doc,.docx,.txt,.md,.markdown"
          :disabled="busy"
          @change="choose"
        />
        <CloudUpload :size="28" />
        <b>拖入简历或点击选择文件</b>
        <span>可多选，每份不超过 10 MiB</span>
        <span>PDF、DOC、DOCX、TXT、MD、MARKDOWN</span>
      </label>
      <div v-if="entries.length" class="queue" aria-live="polite">
        <div v-for="(entry, i) in entries" :key="i" class="row" :class="entry.state">
          <span>{{ entry.file.name }}</span>
          <CheckCircle2 v-if="entry.state === 'saved'" :size="15" />
          <LoaderCircle v-if="entry.state === 'running'" class="spin" :size="15" />
          <span>{{ entry.message }}</span>
          <button
            v-if="entry.state !== 'saved' && !busy"
            :aria-label="'移除 ' + entry.file.name"
            @click="entries.splice(i, 1)"
          >
            <X :size="16" />
          </button>
        </div>
      </div>
      <p v-if="session.mode === 'live'">
        评分会将简历正文发送给已配置的模型服务。请确保有权处理这些资料，并移除无关个人信息。
      </p>
      <p v-else>当前为离线演示，分数仅供体验流程。</p>
      <footer>
        <span v-if="entries.length" role="status">{{ saved }} / {{ entries.length }} 已保存</span>
        <button class="btn" :disabled="busy" @click="dialog?.close()">
          {{ saved ? '完成' : '取消' }}
        </button>
        <button v-if="busy || !saved || ready" class="btn primary" :disabled="!canScore" @click="submit">
          {{
            busy
              ? '正在评分…'
              : entries.some((item) => item.state === 'failed')
                ? '重试未完成项'
                : '开始评分'
          }}
        </button>
      </footer>
    </template>
    <template v-else>
      <p>还没有可选的招聘岗位，请先创建职位描述并保存。</p>
      <footer><RouterLink class="btn primary" to="/recruitment/new">新建岗位</RouterLink></footer>
    </template>
  </dialog>
</template>

<style scoped>
dialog {
  color: var(--text);
  width: min(540px, 94vw);
  border: 0;
  border-radius: 16px;
  padding: 24px;
  box-shadow: 0 20px 70px #17244920;
}
dialog::backdrop {
  background: #18234155;
}
header,
.row,
footer,
.fallback,
button {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  justify-content: space-between;
  margin-bottom: 20px;
}
h2 {
  font-size: 20px;
}
button,
p,
.row,
.dropzone span,
footer span {
  color: var(--muted);
}
label {
  font-weight: 550;
}
select {
  margin-top: 6px;
}
.warning {
  background: #fff7e7;
  color: #825512;
  padding: 10px 14px;
  border-radius: 8px;
  margin-top: 10px;
  font-size: 13px;
}
.fallback {
  align-items: flex-start;
  margin-top: 6px;
  cursor: pointer;
}
.fallback input {
  width: auto;
  margin: 4px 0;
  accent-color: var(--primary);
}
.dropzone {
  position: relative;
  display: grid;
  justify-items: center;
  gap: 4px;
  background: #f8f9ff;
  border: 1px dashed #a7b1dc;
  border-radius: 10px;
  padding: 22px 10px;
  margin: 18px 0 10px;
  text-align: center;
  color: var(--primary);
}
.dropzone b {
  font-size: 14px;
  margin: 4px 0 2px;
  font-weight: 600;
}
.dropzone input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;
}
.dropzone:focus-within,
.dropzone:hover {
  outline: 2px solid var(--primary);
}
.row,
p,
.dropzone span,
footer span {
  font-size: 13px;
  font-weight: 400;
}
.queue {
  max-height: 26vh;
  overflow: auto;
}
.row {
  border-bottom: 1px solid var(--line);
  padding: 10px 0;
  overflow-wrap: anywhere;
}
.row span:first-child {
  color: var(--text);
  margin-right: auto;
  min-width: 25%;
}
.row svg {
  flex-shrink: 0;
}
.invalid,
.failed {
  color: #aa2038;
}
.saved {
  color: #05745a;
}
.running {
  color: var(--primary);
}
.spin {
  animation: rotate 1s linear infinite;
}
@keyframes rotate {
  to {
    transform: rotate(360deg);
  }
}
p {
  margin: 12px 0 0;
}
footer {
  margin-top: 22px;
  justify-content: flex-end;
  flex-wrap: wrap;
}
footer span {
  margin-right: auto;
}
@media (max-width: 540px) {
  dialog {
    padding: 18px;
  }
  .dropzone span {
    font-size: 12px;
  }
}
</style>
