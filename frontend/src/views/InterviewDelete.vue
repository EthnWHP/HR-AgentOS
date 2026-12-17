<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { Trash2 } from 'lucide-vue-next'
import type { Interview, InterviewDeleteChoice } from '../api'

const props = defineProps<{ interview: Interview; enabled: boolean; period: string }>()
const emit = defineEmits<{ confirm: [id: string, choice: InterviewDeleteChoice] }>()
const dialog = ref<HTMLDialogElement>()
const mode = ref<InterviewDeleteChoice['mode']>()
const version = ref(props.interview.updated_at)
const waiting = ref(false)
let unlock: ReturnType<typeof setTimeout> | undefined
onBeforeUnmount(() => clearTimeout(unlock))

const cancelBlocked = computed(() => {
  const m = props.interview.meeting
  if (!props.enabled) return '当前账号无法操作腾讯会议，请在腾讯会议客户端处理。'
  if (
    !m?.meeting_id ||
    ['unknown', 'pending'].includes(m.state) ||
    !['scheduled', 'ongoing'].includes(m.status)
  )
    return '会议状态尚未确认，需先同步会议状态才能在这里取消。'
  return ''
})
const changed = computed(() => version.value !== props.interview.updated_at)
const ready = computed(
  () =>
    !waiting.value &&
    !changed.value &&
    (mode.value === 'local_only' || (mode.value === 'cancel_and_delete' && !cancelBlocked.value)),
)

function open() {
  mode.value = undefined
  version.value = props.interview.updated_at
  const meeting = props.interview.meeting
  const remaining =
    meeting?.state === 'pending' ? Date.parse(meeting.updated_at) + 60_000 - Date.now() : 0
  clearTimeout(unlock)
  waiting.value = remaining > 0
  if (waiting.value) unlock = setTimeout(() => (waiting.value = false), remaining)
  dialog.value?.showModal()
}
defineExpose({ open })

function submit() {
  if (!dialog.value?.open || !mode.value || !ready.value) return
  dialog.value.close()
  emit('confirm', props.interview.id, { mode: mode.value, expected_updated_at: version.value })
}
</script>

<template>
  <dialog
    id="delete-interview-dialog"
    ref="dialog"
    aria-labelledby="delete-title"
    aria-describedby="delete-warning"
  >
    <form @submit.prevent="submit">
      <h2 id="delete-title"><Trash2 :size="19" />删除面试记录</h2>
      <p class="who">
        <strong>{{ interview.candidate_name || '未填写姓名' }}</strong> · {{ interview.job_title }}
      </p>
      <p>{{ period }}</p>
      <p id="delete-warning">本场面试的逐字稿、转写草稿、评价和变更记录将一并删除，无法恢复。</p>
      <fieldset>
        <legend>如何处理关联的腾讯会议？</legend>
        <label>
          <input
            v-model="mode"
            type="radio"
            name="delete-mode"
            value="cancel_and_delete"
            aria-labelledby="cancel-title"
            aria-describedby="cancel-hint"
            :disabled="!!cancelBlocked || changed"
          />
          <span>
            <b id="cancel-title">取消腾讯会议并删除本地记录</b>
            <small id="cancel-hint">{{
              cancelBlocked || '先请求腾讯取消会议。取消失败时，保留本地记录。'
            }}</small>
          </span>
        </label>
        <label>
          <input
            v-model="mode"
            type="radio"
            name="delete-mode"
            value="local_only"
            aria-labelledby="local-title"
            aria-describedby="local-hint"
            :disabled="waiting || changed"
          />
          <span>
            <b id="local-title">仅删除本地记录</b>
            <small id="local-hint"
              >已在腾讯会议客户端取消时可选此项。工作台不会联系腾讯，仍在预约中的会议需自行取消。</small
            >
          </span>
        </label>
      </fieldset>
      <p v-if="changed" role="alert">面试记录已更新，请返回核对后再删除。</p>
      <p v-else-if="waiting" role="status">会议操作仍在处理中，提交满一分钟后可仅删除本地记录。</p>
      <footer>
        <button class="btn" type="button" @click="dialog?.close()">返回</button>
        <button class="btn danger" type="submit" :disabled="!ready">确认删除</button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  width: min(474px, calc(100% - 24px));
  color: var(--text);
  border: 0;
  border-radius: 14px;
  padding: 22px;
  box-shadow: 0 20px 55px #19243b2b;
  overflow-wrap: anywhere;
}
dialog::backdrop {
  background: #131d3459;
}
h2,
label,
footer {
  display: flex;
  align-items: center;
  gap: 10px;
}
h2 {
  font-size: 18px;
}
p,
small {
  color: var(--muted);
  font-size: 13px;
}
.who {
  margin-top: 14px;
  color: var(--text);
  font-size: 15px;
}
svg,
#delete-warning,
[role='alert'] {
  color: #aa2038;
}
#delete-warning {
  margin-top: 8px;
}
fieldset {
  border: 0;
  min-width: 0;
  margin: 18px 0 10px;
  padding: 0;
}
legend {
  padding: 0;
  font-weight: 600;
}
label {
  align-items: flex-start;
  padding: 11px 13px;
  border: 1px solid var(--line);
  margin-top: 9px;
  border-radius: 9px;
  cursor: pointer;
}
label:has(input:checked) {
  border-color: var(--primary);
  background: #f6f6ff;
}
label:has(input:disabled) {
  cursor: not-allowed;
  background: var(--bg);
  color: var(--muted);
}
input {
  width: auto;
  accent-color: var(--primary);
  margin: 4px 0 0;
}
input:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 2px;
}
small {
  display: block;
  margin-top: 3px;
}
footer {
  justify-content: flex-end;
  margin-top: 20px;
}
</style>
