<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { CalendarClock, X } from 'lucide-vue-next'
import { api, ApiError, type EvaluationSummary, type Interview } from '../api'

const emit = defineEmits<{ saved: [record: Interview]; refresh: [id: string, reason: string] }>()
const dialog = ref<HTMLDialogElement>()
const current = ref<Interview>()
const people = ref<EvaluationSummary[]>([])
const candidate = ref('')
const name = ref('')
const start = ref('')
const end = ref('')
const loading = ref(false)
const saving = ref(false)
const loadError = ref('')
const error = ref('')
const allowTime = computed(
  () => !current.value || ['scheduled', 'ongoing'].includes(current.value.schedule_status),
)
const analyzing = computed(() => current.value?.analysis_status === 'analyzing')
const duration = computed(() => (Date.parse(end.value) - Date.parse(start.value)) / 60_000)
let turn = 0
onBeforeUnmount(() => turn++)

// datetime-local 使用浏览器所在时区，接口传带时区的绝对时间。
function localInput(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16)
}

function setDuration(minutes: number) {
  end.value = localInput(new Date(Date.parse(start.value) + minutes * 60_000))
  error.value = ''
}

function choose() {
  name.value = people.value.find((item) => item.id === candidate.value)?.candidate_name ?? ''
  error.value = ''
}

async function loadPeople(id?: string) {
  const request = ++turn
  loading.value = true
  loadError.value = ''
  const list: EvaluationSummary[] = []
  try {
    for (let page = 1; ; page++) {
      const data = await api.listEvaluations({ status: 'interview', page, size: 100 })
      if (turn !== request) return
      list.push(...data.items)
      if (!data.items.length || list.length >= data.total) break
    }
    people.value = list
    candidate.value = id || (list.length === 1 ? list[0].id : '')
    choose()
    if (id && !list.some((item) => item.id === id)) {
      candidate.value = ''
      error.value = '该候选人已不在面试名单中，请重新选择。'
    }
  } catch (e) {
    if (turn === request) loadError.value = e instanceof ApiError ? e.message : '面试名单读取失败'
  } finally {
    if (turn === request) loading.value = false
  }
}

function open(record?: Interview, evaluationId?: string) {
  if (saving.value) return
  turn++
  current.value = record
  loading.value = false
  people.value = []
  candidate.value = record?.resume_evaluation_id ?? evaluationId ?? ''
  name.value = record?.candidate_name ?? ''
  loadError.value = error.value = ''
  // 默认排期提前半小时并向上取整到整点或半点，预留一小时。
  const halfHour = 30 * 60_000
  const next = new Date(Date.now() + halfHour)
  next.setMinutes(Math.ceil(next.getMinutes() / 30) * 30, 0, 0)
  start.value = localInput(record ? new Date(record.start_at) : next)
  end.value = localInput(new Date(record?.end_at ?? next.getTime() + 2 * halfHour))
  dialog.value?.showModal()
  if (!record) void loadPeople(evaluationId)
}
defineExpose({ open })

async function submit() {
  if (saving.value || loading.value || !candidate.value) return
  const edited = current.value
  const candidateName = name.value.trim()
  if (!candidateName) {
    error.value = '请填写候选人姓名，便于在逐字稿中识别发言。'
    return
  }
  if (!Number.isFinite(duration.value) || duration.value <= 0) {
    error.value = '结束时间必须晚于开始时间。'
    return
  }
  const rename = edited && candidateName !== edited.candidate_name
  if (rename && (edited.evaluation || analyzing.value)) {
    const warning = analyzing.value ? '修改姓名后本次分析会失效。' : '修改姓名会使当前面试评价失效。'
    if (!confirm(warning + '原逐字稿和历史记录将保留，确认后请重新分析。')) return
  }

  const times = {
    start_at: new Date(start.value).toISOString(),
    end_at: new Date(end.value).toISOString(),
  }
  const reschedule =
    edited &&
    allowTime.value &&
    (start.value !== localInput(new Date(edited.start_at)) ||
      end.value !== localInput(new Date(edited.end_at)))
  if (edited?.meeting?.meeting_id && reschedule) {
    if (rename) {
      error.value = '已绑定腾讯会议，请分开提交改名和改期。'
      return
    }
    if (!confirm('确定同时修改工作台和腾讯会议的预约时间？')) return
  }
  if (edited && !rename && !reschedule) {
    dialog.value?.close()
    return
  }
  const request = turn
  error.value = ''
  saving.value = true
  try {
    const result = edited
      ? await api.updateInterview(edited.id, {
          ...(reschedule ? times : {}),
          ...(rename ? { candidate_name: candidateName } : {}),
        })
      : await api.createInterview({
          resume_evaluation_id: candidate.value,
          candidate_name: candidateName,
          ...times,
        })
    if (request !== turn) return
    dialog.value?.close()
    emit('saved', result)
  } catch (e) {
    if (request !== turn) return
    // 改期超时可能已经在腾讯生效。先回读服务端的操作状态，避免用旧表单重发。
    if (
      edited?.meeting?.meeting_id &&
      reschedule &&
      e instanceof ApiError &&
      (['MEETING_UNRESOLVED', 'MEETING_UNKNOWN', 'NETWORK_ERROR', 'INVALID_RESPONSE'].includes(e.code) ||
        (e.status ?? 0) >= 500)
    ) {
      dialog.value?.close()
      emit('refresh', edited.id, '请先同步会议状态，核对改期结果。')
      return
    }
    error.value = e instanceof ApiError ? e.message : '保存失败，请检查网络后重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <dialog ref="dialog" aria-labelledby="schedule-title" @cancel="saving && $event.preventDefault()">
    <header>
      <h2 id="schedule-title"><CalendarClock :size="21" />{{ current ? '编辑面试' : '安排面试' }}</h2>
      <button type="button" :disabled="saving" aria-label="关闭" @click="dialog?.close()">
        <X :size="19" />
      </button>
    </header>
    <p v-if="loading" role="status">正在读取面试名单…</p>
    <div v-else-if="loadError" class="error" role="alert">
      {{ loadError }}
      <button type="button" @click="loadPeople(candidate)">重试</button>
    </div>
    <template v-else-if="!current && !people.length">
      <p>暂时没有可安排的候选人，请先在简历筛选中选择「面试」。</p>
      <footer>
        <RouterLink class="btn primary" to="/recruitment/resumes">前往简历筛选</RouterLink>
      </footer>
    </template>
    <form v-else @input="error = ''" @submit.prevent="submit">
      <template v-if="!current">
        <label for="schedule-candidate">面试名单</label>
        <select id="schedule-candidate" v-model="candidate" :disabled="saving" required @change="choose">
          <option value="" disabled>请选择候选人</option>
          <option v-for="person in people" :key="person.id" :value="person.id">
            {{ person.candidate_name || person.filename }} · {{ person.job_title }} ·
            {{ person.id.slice(0, 8) }}
          </option>
        </select>
      </template>
      <p v-else class="subject">{{ current.job_title }}</p>
      <label for="schedule-name">候选人姓名</label>
      <input
        id="schedule-name"
        v-model="name"
        required
        maxlength="200"
        :disabled="saving || !candidate"
        placeholder="请与逐字稿中的姓名保持一致"
      />
      <p v-if="analyzing">当前正在分析逐字稿。修改姓名后本次分析会失效。</p>
      <p v-else-if="current?.evaluation">
        修改姓名后需重新分析逐字稿。<template v-if="allowTime">仅调整时间会保留当前评价。</template>
      </p>
      <div class="times">
        <div>
          <label for="schedule-start">开始时间</label>
          <input
            id="schedule-start"
            v-model="start"
            type="datetime-local"
            required
            :disabled="saving || !allowTime"
          />
        </div>
        <div>
          <label for="schedule-end">结束时间</label>
          <input
            id="schedule-end"
            v-model="end"
            type="datetime-local"
            required
            :disabled="saving || !allowTime"
          />
        </div>
      </div>
      <div v-if="allowTime" class="duration">
        <span>时长</span>
        <button
          v-for="n of [30, 45, 60, 90]"
          :key="n"
          type="button"
          :disabled="saving || !start"
          :aria-pressed="duration === n"
          @click="setDuration(n)"
        >
          {{ n }} 分钟
        </button>
      </div>
      <p v-if="current?.meeting?.meeting_id">按本机时间显示。改期将同步至已关联的腾讯会议。</p>
      <p v-else>按本机时间显示。排期仅保存在工作台，不会创建外部会议或通知候选人。</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <footer>
        <button class="btn" type="button" :disabled="saving" @click="dialog?.close()">取消</button>
        <button class="btn primary" type="submit" :disabled="saving || !candidate">
          {{ saving ? '保存中…' : current ? '保存修改' : '确认安排' }}
        </button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  width: min(560px, 94vw);
  border: 0;
  border-radius: 16px;
  color: var(--text);
  padding: 24px;
  box-shadow: 0 20px 70px #17244920;
}
dialog::backdrop {
  background: #18234155;
}
header,
h2,
.duration,
footer {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  justify-content: space-between;
  margin-bottom: 18px;
}
header button {
  display: grid;
  padding: 4px;
  color: var(--muted);
}
h2 {
  font-size: 20px;
}
h2 svg,
.error button {
  color: var(--primary);
}
label {
  display: block;
  font-weight: 550;
  margin: 16px 0 6px;
}
p,
.duration {
  color: var(--muted);
  font-size: 13px;
  margin-top: 10px;
  overflow-wrap: anywhere;
}
p.error {
  color: #aa2038;
}
.subject {
  font-size: 15px;
  font-weight: 550;
  color: var(--text);
}
input,
select {
  min-width: 0;
}
.times {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.duration {
  flex-wrap: wrap;
  margin: 14px 0;
}
.duration button {
  padding: 5px 10px;
  font-size: 13px;
  color: #485670;
  background: var(--bg);
  border: 1px solid transparent;
  border-radius: 7px;
}
.duration button[aria-pressed='true'] {
  color: var(--primary);
  background: #f0efff;
  border-color: #c9c4fc;
}
footer {
  justify-content: flex-end;
  margin-top: 22px;
}
@media (max-width: 560px) {
  dialog {
    padding: 18px;
  }
  .times {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }
  .duration button {
    padding: 6px;
  }
}
</style>
