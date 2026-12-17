<script setup lang="ts">
import { computed, ref } from 'vue'
import { FileText, UploadCloud, X } from 'lucide-vue-next'
import { api, ApiError, type Interview } from '../api'
import { useSession } from '../stores/session'

const props = defineProps<{ interview: Interview }>()
const emit = defineEmits<{ saved: [value: Interview] }>()
const session = useSession()
const dialog = ref<HTMLDialogElement>()
const file = ref<File>()
const text = ref('')
const paste = ref(false)
const busy = ref(false)
const error = ref('')
const ready = computed(() => !busy.value && (paste.value ? !!text.value.trim() : !!file.value))

function reset() {
  file.value = undefined
  error.value = text.value = ''
  paste.value = false
}
function setMode(isPaste: boolean) {
  paste.value = isPaste
  error.value = ''
}
function open() {
  reset()
  dialog.value?.showModal()
}
defineExpose({ open })

function select(value?: File) {
  if (busy.value || !value) return
  file.value = undefined
  if (!/\.(txt|md|markdown|doc|docx|pdf)$/i.test(value.name))
    error.value = '请上传带文字的文档，暂不支持音视频。'
  else if (!value.size) error.value = '文件为空，请重新选择。'
  else if (value.size > 10 * 1024 * 1024) error.value = '文件不能超过 10 MiB。'
  else {
    error.value = ''
    file.value = value
  }
}
function choose(event: Event) {
  const input = event.target as HTMLInputElement
  select(input.files?.[0])
  input.value = ''
}
async function submit() {
  if (!ready.value) return
  const record = props.interview
  const input = paste.value
    ? new File([text.value.trim()], '面试逐字稿.txt', { type: 'text/plain' })
    : file.value
  if (!input) return
  if (record.transcript && !confirm('确认替换当前逐字稿并重新分析？此前的评价将移入变更记录。')) return
  busy.value = true
  error.value = ''
  try {
    const saved = await api.uploadInterviewMaterial(record.id, input)
    dialog.value?.close()
    emit('saved', saved)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '上传失败，请检查网络后重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <dialog
    id="material-dialog"
    ref="dialog"
    aria-labelledby="material-title"
    @cancel="busy && $event.preventDefault()"
    @close="reset"
  >
    <form @submit.prevent="submit">
      <header>
        <h2 id="material-title">上传面试材料</h2>
        <button type="button" aria-label="关闭" :disabled="busy" @click="dialog?.close()">
          <X :size="18" />
        </button>
      </header>
      <p class="who">
        <b>{{ interview.candidate_name }}</b> · {{ interview.job_title }}
      </p>
      <p>请核对候选人姓名，按“面试官”和“{{ interview.candidate_name }}”分行标注发言人。</p>
      <div class="switch">
        <button type="button" :aria-pressed="!paste" :disabled="busy" @click="setMode(false)">
          <UploadCloud :size="16" />选择文件
        </button>
        <button type="button" :aria-pressed="paste" :disabled="busy" @click="setMode(true)">
          <FileText :size="16" />粘贴文本
        </button>
      </div>
      <template v-if="paste">
        <textarea
          id="material-text"
          v-model="text"
          rows="8"
          aria-label="面试逐字稿"
          :disabled="busy"
          :placeholder="'面试官：请介绍最近完成的项目。\n' + interview.candidate_name + '：我负责……'"
        />
        <small>当前 {{ text.trim().length }} 字 · 少于 800 字时，综合建议为待定</small>
      </template>
      <label v-else class="drop" @drop.prevent="select($event.dataTransfer?.files[0])" @dragover.prevent>
        <input
          id="material-file"
          type="file"
          :disabled="busy"
          aria-label="选择面试材料"
          accept=".txt,.md,.markdown,.pdf,.doc,.docx"
          @change="choose"
        />
        <UploadCloud :size="28" />
        <b>{{ file?.name || '拖入逐字稿或点击选择' }}</b>
        <span>TXT、MD、MARKDOWN、PDF、DOC、DOCX · 10 MiB 以内</span>
        <span>需有可复制的文字，建议至少 800 字</span>
      </label>
      <p v-if="session.mode === 'live'" class="privacy">
        分析会将材料正文发送给已配置的模型服务，请确认已获授权并移除无关个人信息。
      </p>
      <p v-else class="privacy">离线模式仅展示示例分析。</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <footer>
        <button type="button" class="btn" :disabled="busy" @click="dialog?.close()">取消</button>
        <button type="submit" class="btn primary" :disabled="!ready">
          {{ busy ? '提交中…' : '开始分析' }}
        </button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  padding: 0;
  border: 0;
  border-radius: 14px;
  width: min(520px, calc(100% - 24px));
  color: var(--text);
  box-shadow: 0 20px 55px #19243b2b;
  overflow-wrap: anywhere;
}
dialog::backdrop {
  background: #131d344f;
}
form {
  padding: 22px;
}
header,
footer,
.switch,
.switch button {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  justify-content: space-between;
}
header button {
  display: grid;
  place-items: center;
  padding: 6px;
  color: var(--muted);
}
h2 {
  font-size: 18px;
}
p {
  font-size: 13px;
  color: var(--muted);
  margin-top: 6px;
}
.who {
  font-size: 15px;
  color: var(--text);
  margin-top: 12px;
}
.switch {
  gap: 4px;
  margin: 18px 0 12px;
  padding: 4px;
  border-radius: 9px;
  background: var(--bg);
}
.switch button {
  flex: 1;
  justify-content: center;
  border-radius: 6px;
  color: var(--muted);
  padding: 7px 0;
}
.switch button[aria-pressed='true'] {
  background: white;
  color: var(--primary);
  box-shadow: 0 1px 4px #19243b14;
  font-weight: 600;
}
.drop {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 28px 12px;
  border: 1px dashed #b2b9eb;
  border-radius: 10px;
  background: #f9f9ff;
  font-size: 13px;
  cursor: pointer;
  text-align: center;
  color: var(--muted);
}
.drop b {
  font-size: 14px;
  color: var(--text);
  max-width: 100%;
}
.drop svg {
  color: var(--primary);
}
.drop:hover,
.drop:focus-within {
  border-color: var(--primary);
  background: #f4f4ff;
}
.drop input {
  position: absolute;
  opacity: 0;
  inset: 0;
  cursor: pointer;
}
textarea {
  display: block;
  line-height: 1.7;
  font-size: 14px;
}
small,
.privacy {
  font-size: 12px;
  color: var(--muted);
  margin-top: 12px;
}
footer {
  justify-content: flex-end;
  margin-top: 20px;
}
@media (max-width: 460px) {
  form {
    padding: 16px;
  }
}
</style>
