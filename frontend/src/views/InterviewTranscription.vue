<script setup lang="ts">
import { isShowcase } from '../platform'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Download, FileAudio, LoaderCircle, Mic, Square, X } from 'lucide-vue-next'
import { api, ApiError, type Interview } from '../api'
import { useSession } from '../stores/session'

const props = defineProps<{ interview: Interview; enabled: boolean; disabled: boolean }>()
const emit = defineEmits<{ saved: [row: Interview]; busy: [value: boolean] }>()
const session = useSession()
const dialog = ref<HTMLDialogElement>()
const editor = ref<HTMLTextAreaElement>()
const visible = ref(false)
const draft = ref<Interview['draft']>()
const draftSource = computed(() => {
  if (isShowcase) return '模拟转写'
  if (draft.value?.source === 'tencent') return '腾讯会议'
  return draft.value?.provider === 'dashscope' ? '阿里云 DashScope' : '本机转写'
})
const text = ref('')
const file = ref<File>()
const error = ref('')
const busy = ref(false)
const locked = computed(() => busy.value || props.disabled)
const extensions = '.wav,.mp3,.m4a,.aac,.flac,.ogg,.amr,.wma,.opus,.mp4,.mov,.avi,.mkv,.webm,.flv,.m4v'
const maxBytes = 100 * 1024 * 1024

const useMic = ref(false)
const supported = computed(
  () => isShowcase || (!!navigator.mediaDevices?.getUserMedia && !!window.MediaRecorder),
)
const consent = ref(false)
const mic = ref<'idle' | 'asking' | 'recording' | 'stopping'>('idle')
const elapsed = ref(0)
const preview = ref('')
let active: MediaRecorder | undefined
let timer: ReturnType<typeof setInterval> | undefined
// 授权窗口或网络响应可能晚于用户关闭弹窗、切换面试。
let generation = 0

function clearFile() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = ''
  file.value = undefined
  error.value = ''
}

function removeRecording() {
  if (confirm('确认清除这段录音？')) clearFile()
}

function releaseMic() {
  clearInterval(timer)
  const recorder = active
  active = undefined
  if (recorder) {
    recorder.ondataavailable = recorder.onstop = recorder.onerror = null
    if (recorder.state !== 'inactive') recorder.stop()
    recorder.stream.getTracks().forEach((track) => track.stop())
  }
  mic.value = 'idle'
  consent.value = false
}

function reset() {
  generation++
  visible.value = false
  releaseMic()
  clearFile()
  draft.value = null
  text.value = ''
  useMic.value = false
  if (busy.value) {
    busy.value = false
    emit('busy', false)
  }
}

function close(force = false) {
  if (!force) {
    if (busy.value) return
    if (
      draft.value &&
      text.value !== draft.value.text &&
      !confirm('放弃本次校对修改？转写草稿仍会保留。')
    )
      return
    if (preview.value && !confirm('关闭会清除浏览器内的录音，请先下载需要保留的录音。确认关闭？')) return
  }
  reset()
  dialog.value?.close()
}

function open() {
  if (visible.value || props.disabled) return
  visible.value = true
  draft.value = props.interview.draft
  text.value = draft.value?.text ?? ''
  nextTick(() => {
    if (visible.value) dialog.value?.showModal()
  })
}
defineExpose({ open })

function leave() {
  close(true)
}
watch(() => props.interview.id, leave)
onMounted(() => window.addEventListener('pagehide', leave))
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', leave)
  reset()
})

function setMode(record: boolean) {
  if (locked.value || mic.value !== 'idle' || useMic.value === record) return
  if (preview.value && !confirm('切换后会清除浏览器内的录音，确认切换？')) return
  clearFile()
  consent.value = false
  useMic.value = record
}

function select(value?: File) {
  if (!value || locked.value) return
  clearFile()
  const suffix = value.name.slice(value.name.lastIndexOf('.')).toLowerCase()
  if (!extensions.split(',').includes(suffix)) error.value = '请选择支持的音频或视频文件。'
  else if (!value.size) error.value = '文件为空，请重新选择。'
  else if (value.size > maxBytes) error.value = '文件不能超过 100 MiB。'
  else file.value = value
}

function choose(event: Event) {
  const input = event.target as HTMLInputElement
  select(input.files?.[0])
  input.value = ''
}

function stop() {
  if (isShowcase && mic.value === 'recording') {
    releaseMic()
    // Placeholder only. No audio is collected, played or downloaded.
    file.value = new File(['demo'], '模拟录音.webm', { type: 'audio/webm' })
    return
  }
  if (mic.value !== 'recording' || !active) return
  mic.value = 'stopping'
  clearInterval(timer)
  // stop 之后还会收到最后一个 dataavailable，待 onstop 再组装完整录音。
  if (active.state !== 'inactive') active.stop()
}

async function record() {
  if (!supported.value || !consent.value || locked.value || mic.value !== 'idle') return
  if (isShowcase) {
    elapsed.value = 0
    mic.value = 'recording'
    timer = setInterval(() => {
      if (++elapsed.value >= 3600) stop()
    }, 1000)
    return
  }
  const attempt = generation
  mic.value = 'asking'
  error.value = ''
  let stream: MediaStream | undefined
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    if (attempt !== generation) {
      stream.getTracks().forEach((track) => track.stop())
      return
    }
    const formats = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']
    const mimeType = formats.find((type) => MediaRecorder.isTypeSupported?.(type))
    const recorder = new MediaRecorder(stream, { mimeType })
    active = recorder
    const parts: Blob[] = []
    let size = 0
    recorder.ondataavailable = ({ data }) => {
      if (recorder !== active || !data.size) return
      size += data.size
      if (size > maxBytes) {
        error.value = '录音超过 100 MiB，请分段录制。'
        releaseMic()
      } else parts.push(data)
    }
    recorder.onerror = () => {
      error.value = '录音中断，请重新录制或选择已有文件。'
      releaseMic()
    }
    recorder.onstop = () => {
      releaseMic()
      if (!size) {
        error.value = '录音为空，请检查麦克风后重试。'
        return
      }
      const type = recorder.mimeType || parts[0].type || 'audio/webm'
      const ext = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm'
      file.value = new File(parts, '面试录音.' + ext, { type })
      preview.value = URL.createObjectURL(file.value)
    }
    recorder.start(1000)
    mic.value = 'recording'
    elapsed.value = 0
    const started = Date.now()
    timer = setInterval(() => {
      elapsed.value = Math.floor((Date.now() - started) / 1000)
      if (elapsed.value >= 3599) stop()
    }, 1000)
  } catch {
    if (attempt !== generation) return
    if (!active) stream?.getTracks().forEach((track) => track.stop())
    releaseMic()
    error.value = '无法使用麦克风，请检查浏览器权限和设备，或选择已有文件。'
  }
}

// 只覆盖行首的发言人标签，保留时间戳和正文中提及的说话人编号。
const timePrefix = /^[ \t]*(?:\[\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?\][ \t]*)?/
const numberedSpeaker =
  /^(?:\[(?:说话人|说话者|speaker)[ \t]*\d+\][ \t]*[：:]?|(?:说话人|说话者|speaker)[ \t]*\d+[：:])[ \t]*/i

function mark(speaker: string) {
  const el = editor.value!
  const start = text.value.slice(0, el.selectionStart).lastIndexOf('\n') + 1
  const from = start + text.value.slice(start).match(timePrefix)![0].length
  const rest = text.value.slice(from)
  const role = ['面试官', props.interview.candidate_name, '候选人'].find(
    (name) => rest.startsWith(name + '：') || rest.startsWith(name + ':'),
  )
  const prefix = speaker + '：'
  const body = role ? rest.slice(role.length + 1) : rest.replace(numberedSpeaker, '')
  text.value = text.value.slice(0, from) + prefix + body
  const next = text.value.indexOf('\n', from)
  const cursor = next === -1 ? from + prefix.length : next + 1
  nextTick(() => {
    el.focus()
    el.setSelectionRange(cursor, cursor)
  })
}

const length = computed(() => text.value.trim().length)
const labelsMissing = computed(() => {
  const names = new Set<string>()
  for (const line of text.value.split('\n')) {
    const match = line.replace(timePrefix, '').match(/^([^：:\n]{1,32})[:：]/)
    if (match) names.add(match[1].trim())
    if (names.size >= 2) return false
  }
  return true
})

async function submit(action: 'upload' | 'confirm' | 'discard') {
  if (locked.value || mic.value !== 'idle') return
  const row = props.interview
  const current = draft.value
  if (action === 'upload') {
    if (!file.value || !props.enabled || current) return
  } else if (!current) return
  if (action === 'discard' && !confirm('丢弃这份转写草稿？已保存的逐字稿和评价不会改变。')) return
  if (action === 'confirm') {
    if (!length.value || length.value > 50_000) return
    if (row.transcript && !confirm('用校对后的内容重新分析？此前的逐字稿和评价将移入变更记录。')) return
  }

  const attempt = generation
  error.value = ''
  busy.value = true
  emit('busy', true)
  try {
    const saved =
      action === 'upload'
        ? await api.transcribeInterview(row.id, file.value!)
        : action === 'discard'
          ? await api.discardTranscript(row.id, current!.id)
          : await api.confirmTranscript(row.id, current!.id, text.value.trim())
    if (attempt !== generation) return
    if (action === 'upload') {
      if (!saved.draft?.text.trim()) {
        error.value = '未收到转写草稿，请刷新面试记录后核对。'
        return
      }
      draft.value = saved.draft
      text.value = saved.draft.text
    } else close(true)
    emit('saved', saved)
  } catch (e) {
    if (attempt === generation)
      error.value = e instanceof ApiError ? e.message : '请求失败，请稍后重试。'
  } finally {
    if (attempt === generation) {
      busy.value = false
      emit('busy', false)
    }
  }
}
</script>

<template>
  <dialog
    id="transcription-dialog"
    ref="dialog"
    aria-labelledby="transcription-title"
    @cancel.prevent="close()"
    @close="!dialog?.open && visible && reset()"
  >
    <section v-if="visible">
      <header>
        <div>
          <h2 id="transcription-title">{{ draft ? '校对转写草稿' : '音视频转写' }}</h2>
          <p>
            <b>{{ interview.candidate_name }}</b> · {{ interview.job_title }}
          </p>
        </div>
        <button class="close" aria-label="关闭" :disabled="busy" @click="close()">
          <X :size="18" />
        </button>
      </header>

      <template v-if="!draft && enabled">
        <div class="modes">
          <button :aria-pressed="!useMic" :disabled="locked || mic !== 'idle'" @click="setMode(false)">
            <FileAudio :size="16" />选择文件
          </button>
          <button :aria-pressed="useMic" :disabled="locked || mic !== 'idle'" @click="setMode(true)">
            <Mic :size="16" />浏览器录音
          </button>
        </div>
        <label
          v-if="!useMic"
          class="drop"
          @drop.prevent="select($event.dataTransfer?.files[0])"
          @dragover.prevent
        >
          <input
            id="media-file"
            type="file"
            :disabled="locked"
            aria-label="选择音视频文件"
            :accept="extensions"
            @change="choose"
          />
          <FileAudio :size="26" />
          <b :title="file?.name">{{ file?.name || '点击选择或拖入音频、视频' }}</b>
          <span>WAV、MP3、M4A、MP4、MOV 等</span>
          <span>最大 100 MiB · 最长 60 分钟</span>
        </label>
        <p v-else-if="!supported">浏览器无法录音，请改用「选择文件」上传已有录音。</p>
        <div v-else-if="isShowcase && file" class="microphone">
          <p>模拟录音已结束，转写将使用合成面试稿。</p>
          <button class="btn" @click="removeRecording">清除录音</button>
        </div>
        <div v-else-if="!preview" class="microphone">
          <template v-if="mic === 'idle'">
            <p v-if="isShowcase">仅演示录音流程，不使用麦克风。</p>
            <p v-else>
              仅录制麦克风声音。远程面试建议使用会议云录制，避免遗漏对方发言。最长录制 60 分钟。
            </p>
            <label
              ><input
                id="audio-consent"
                v-model="consent"
                type="checkbox"
                :disabled="locked"
              />已征得所有参与者同意录音和云端转写</label
            >
            <button class="btn" :disabled="locked || !consent" @click="record">
              <Mic :size="16" />开始录音
            </button>
          </template>
          <template v-else-if="mic === 'recording'">
            <b class="recording"
              >录音中 · {{ Math.floor(elapsed / 60) }}:{{ String(elapsed % 60).padStart(2, '0') }}</b
            >
            <button class="btn danger" @click="stop"><Square :size="14" />停止录音</button>
          </template>
          <p v-else role="status">{{ mic === 'asking' ? '正在等待麦克风授权…' : '正在整理录音…' }}</p>
        </div>
      </template>
      <p v-else-if="!draft">阿里云 DashScope 语音识别尚未就绪。可在「上传材料」中提交已有逐字稿。</p>

      <div v-if="preview" class="preview">
        <audio controls :src="preview" aria-label="试听录音" />
        <div>
          <a :href="preview" :download="file?.name"><Download :size="14" />下载录音</a>
          <button v-if="!draft" :disabled="locked" @click="removeRecording">清除录音</button>
        </div>
        <small>录音仅临时保留在浏览器中，如需留存，请在关闭或分析前下载。</small>
      </div>

      <template v-if="draft">
        <p class="source" :title="draft.filename">{{ draftSource }} · {{ draft.filename }}</p>
        <p>请核对原话与发言人。将光标放在对应行，点击下方按钮添加或替换发言人，光标会移到下一行。</p>
        <div class="speakers">
          <button :disabled="locked" @click="mark('面试官')">标为面试官</button>
          <button :disabled="locked" @click="mark(interview.candidate_name)">
            标为{{ interview.candidate_name }}
          </button>
        </div>
        <textarea
          ref="editor"
          id="transcript-draft"
          v-model="text"
          :disabled="locked"
          rows="9"
          aria-label="转写草稿"
          spellcheck="false"
        />
        <small :class="{ warning: length > 50000 }">
          {{ length }} 字
          <template v-if="length > 50000"> · 最多 50,000 字，请精简</template>
          <template v-else-if="length < 800"> · 不足 800 字时综合建议为待定</template>
        </small>
        <p v-if="labelsMissing" class="warning">
          请分行标注双方发言，例如「面试官：…」「{{ interview.candidate_name }}：…」。
        </p>
        <p class="hint">
          {{
            session.mode === 'live'
              ? '确认后将校对文本发送至 Dify 和模型服务，请先移除无关个人信息。'
              : '离线模式仅展示示例分析。'
          }}
        </p>
      </template>
      <p v-else-if="isShowcase" id="asr-notice" class="hint">
        演示版仅返回预置转写稿，不上传音视频。请使用合成材料。
      </p>
      <p v-else-if="enabled" id="asr-notice" class="hint">
        请仅使用已获云端转写授权的材料。点击「开始转写」后，工作台会在本机提取音轨，发送至
        <strong>阿里云 DashScope</strong> 识别。校对草稿并点击「确认并分析」后才会分析文本。
      </p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <p v-if="busy && !draft" role="status">
        {{
          isShowcase
            ? '正在生成模拟转写稿…'
            : '正在上传并转写，较长的录音可能需要几分钟，请保持窗口打开。'
        }}
      </p>
      <footer>
        <button v-if="draft" class="discard" :disabled="locked" @click="submit('discard')">
          丢弃草稿
        </button>
        <button class="btn" :disabled="busy" @click="close()">
          {{ mic === 'recording' ? '放弃录音' : '取消' }}
        </button>
        <button
          v-if="draft"
          class="btn primary"
          :disabled="locked || !length || length > 50000"
          @click="submit('confirm')"
        >
          确认并分析
        </button>
        <button
          v-else-if="enabled"
          class="btn primary"
          aria-describedby="asr-notice"
          :disabled="locked || !file"
          @click="submit('upload')"
        >
          <LoaderCircle v-if="busy" class="spin" :size="16" />{{ busy ? '转写中…' : '开始转写' }}
        </button>
      </footer>
    </section>
  </dialog>
</template>

<style scoped>
dialog {
  width: min(580px, calc(100% - 24px));
  padding: 0;
  border: 0;
  border-radius: 14px;
  overflow-wrap: anywhere;
  color: var(--text);
  box-shadow: 0 20px 55px #19243b2b;
}
dialog::backdrop {
  background: #131d344f;
}
section {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  padding: 22px;
}
header,
footer,
.modes,
.modes button,
.speakers,
.microphone label,
.preview div,
.preview a {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  justify-content: space-between;
}
.close {
  padding: 6px;
  color: var(--muted);
  align-self: start;
}
h2 {
  font-size: 18px;
  margin-bottom: 6px;
}
p,
small {
  color: var(--muted);
  font-size: 13px;
}
small,
.hint {
  font-size: 12px;
}
header b {
  color: var(--text);
  font-size: 15px;
}
.source,
.speakers button {
  background: #f4f4ff;
  color: var(--primary);
  border-radius: 7px;
  padding: 6px 10px;
}
.source,
.drop b {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}
.speakers {
  flex-wrap: wrap;
}
.speakers button {
  max-width: 100%;
  font-size: 13px;
}
.modes {
  background: var(--bg);
  padding: 4px;
  gap: 4px;
  border-radius: 9px;
}
.modes button {
  flex: 1;
  justify-content: center;
  border-radius: 6px;
  color: var(--muted);
  padding: 7px 0;
}
.modes button[aria-pressed='true'] {
  background: white;
  color: var(--primary);
  box-shadow: 0 1px 4px #19243b14;
  font-weight: 600;
}
.drop,
.microphone {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  text-align: center;
  padding: 24px 14px;
  color: var(--muted);
  font-size: 13px;
  background: #f9f9ff;
  border-radius: 10px;
}
.drop {
  position: relative;
  border: 1px dashed #b2b9eb;
  cursor: pointer;
}
.drop:hover,
.drop:focus-within {
  border-color: var(--primary);
}
.drop svg {
  color: var(--primary);
}
.drop b {
  font-size: 14px;
  color: var(--text);
  max-width: 100%;
}
.drop input {
  position: absolute;
  opacity: 0;
  inset: 0;
  cursor: pointer;
}
.microphone {
  gap: 16px;
  color: var(--text);
}
.microphone input {
  width: auto;
  accent-color: var(--primary);
}
.recording {
  font-size: 17px;
  color: #c22e43;
  font-variant-numeric: tabular-nums;
}
.preview audio {
  width: 100%;
  display: block;
}
.preview div {
  font-size: 13px;
  justify-content: space-between;
  margin: 8px 0;
}
textarea {
  line-height: 1.7;
}
.warning {
  color: #99570b;
}
footer {
  flex-wrap: wrap;
  justify-content: flex-end;
  margin-top: 4px;
}
.discard {
  color: #aa2038;
  margin-right: auto;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (max-width: 460px) {
  section {
    padding: 16px;
  }
  .modes button {
    font-size: 13px;
  }
}
</style>
