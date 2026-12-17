<script setup lang="ts">
import { isShowcase } from '../platform'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Copy, ExternalLink, FileDown, RefreshCw, Video } from 'lucide-vue-next'
import { api, ApiError, type Interview } from '../api'

const props = defineProps<{ interview: Interview; enabled: boolean; disabled: boolean }>()
const emit = defineEmits<{ saved: [record: Interview]; busy: [value: boolean] }>()
const status = {
  scheduled: '已预约',
  ongoing: '进行中',
  completed: '已结束',
  cancelled: '已取消',
  unknown: '状态未知',
}
const operation = { create: '创建', sync: '同步', reschedule: '改期', cancel: '取消' }
const outcome = { pending: '处理中', succeeded: '成功', failed: '失败', unknown: '结果未知' }
const time = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short', hour12: false })
const meeting = computed(() => props.interview.meeting)
const createDialog = ref<HTMLDialogElement>()
const record = ref(false)
const consent = ref(false)
const pending = ref<'create' | 'sync' | 'transcript'>()
const feedback = ref('')
const fault = ref('')
const lastError = computed(() => {
  // 旧记录合并了两种限额错误，不能由此推断今天的可用额度。
  if (meeting.value?.error === '腾讯会议调用过于频繁或额度已用尽')
    return '上次调用受限，会议状态可能已变化。'
  return meeting.value?.error
})
const needsRefresh = ref(false)
const locked = computed(() => !!pending.value || props.disabled || !props.enabled)
const canCreate = computed(
  () =>
    props.interview.schedule_status === 'scheduled' &&
    !meeting.value?.meeting_id &&
    (!meeting.value || meeting.value.state === 'failed') &&
    !needsRefresh.value,
)
const canSync = computed(
  () =>
    meeting.value?.meeting_id ||
    meeting.value?.state === 'unknown' ||
    meeting.value?.state === 'pending',
)
const canFetch = computed(
  () =>
    meeting.value?.meeting_id &&
    meeting.value.record &&
    meeting.value.state !== 'pending' &&
    !props.interview.draft,
)
const joinUrl = computed(() => {
  if (isShowcase) return ''
  const m = meeting.value
  if (!m?.meeting_id || !m.join_url || !['scheduled', 'ongoing'].includes(m.status)) return ''
  // 仅允许官方域名下的 HTTPS 地址，拒绝用户信息、显式端口和转义分隔符。
  return /^https:\/\/meeting\.tencent\.com\//i.test(m.join_url) && !/[\s\\\p{Cc}]/u.test(m.join_url)
    ? m.join_url
    : ''
})

let version = 0
function reset() {
  version++
  if (pending.value) emit('busy', false)
  pending.value = undefined
  needsRefresh.value = false
  feedback.value = fault.value = ''
  if (createDialog.value?.open) createDialog.value.close()
}
watch(() => props.interview.id, reset)
onBeforeUnmount(reset)

function open() {
  record.value = consent.value = false
  createDialog.value?.showModal()
}

async function run(action: 'create' | 'sync' | 'transcript') {
  if (locked.value) return
  if (action === 'create') {
    if (!canCreate.value || !createDialog.value?.open || (record.value && !consent.value)) return
    createDialog.value.close()
  }
  if (action === 'transcript' && !canFetch.value) return
  if (action === 'sync' && !canSync.value) return
  const id = props.interview.id
  const task = ++version
  pending.value = action
  feedback.value = fault.value = ''
  emit('busy', true)
  try {
    const saved = await (action === 'create'
      ? api.createMeeting(id, record.value)
      : action === 'sync'
        ? api.syncMeeting(id)
        : api.fetchMeetingTranscript(id))
    if (task !== version) return
    needsRefresh.value = false
    emit('saved', saved)
  } catch (error) {
    if (task !== version) return
    fault.value =
      error instanceof ApiError && !['NETWORK_ERROR', 'INVALID_RESPONSE'].includes(error.code)
        ? error.message
        : '未收到有效响应，操作结果待核对。'
    // 远端可能已经完成操作。失败后只回读一次，禁止自动重发创建请求。
    try {
      const latest = await api.getInterview(id)
      if (task !== version) return
      needsRefresh.value =
        action === 'create' &&
        !latest.meeting &&
        !(error instanceof ApiError && error.status && error.status < 500)
      if (latest.meeting?.error === fault.value || (action === 'create' && latest.meeting?.meeting_id)) {
        fault.value = ''
      }
      emit('saved', latest)
    } catch {
      if (task === version) needsRefresh.value = true
    }
  } finally {
    if (task === version) {
      pending.value = undefined
      emit('busy', false)
    }
  }
}

async function copyLink() {
  const task = version
  try {
    await navigator.clipboard.writeText(joinUrl.value)
    if (task === version) feedback.value = '入会链接已复制'
  } catch {
    if (task === version) feedback.value = '复制失败，请从「加入会议」手动复制链接。'
  }
}
</script>

<template>
  <section
    v-if="meeting || interview.schedule_status === 'scheduled'"
    class="meeting"
    aria-label="腾讯会议"
  >
    <div class="row">
      <strong><Video :size="16" />腾讯会议</strong>
      <template v-if="meeting">
        <span v-if="meeting.meeting_id" :data-meeting-status="meeting.status">{{
          status[meeting.status]
        }}</span>
        <span v-if="meeting.meeting_code">会议号 {{ meeting.meeting_code }}</span>
        <span v-if="meeting.record">已申请自动云录制</span>
      </template>
      <span v-else-if="enabled">仅本地排期</span>
      <span v-if="!enabled">请在后端配置腾讯会议令牌和授权用户</span>
      <button v-else-if="canCreate" class="btn" data-action="create" :disabled="locked" @click="open">
        创建腾讯会议
      </button>
    </div>

    <div class="row" v-if="meeting">
      <span :data-operation-state="meeting.state">
        {{ operation[meeting.operation] }}{{ outcome[meeting.state] }}
      </span>
      <a v-if="joinUrl" :href="joinUrl" target="_blank" rel="noopener noreferrer">
        <ExternalLink :size="14" />加入会议
      </a>
      <button v-if="joinUrl" data-action="copy" :disabled="!!pending" @click="copyLink">
        <Copy :size="14" />复制入会链接
      </button>
      <button v-if="enabled && canSync" data-action="sync" :disabled="locked" @click="run('sync')">
        <RefreshCw :size="14" />同步会议状态
      </button>
      <button
        v-if="enabled && meeting.meeting_id && meeting.record"
        data-action="transcript"
        :disabled="locked || !canFetch"
        @click="run('transcript')"
      >
        <FileDown :size="14" />获取腾讯逐字稿
      </button>
    </div>

    <p v-if="meeting?.meeting_id && !['cancelled', 'completed'].includes(meeting.status)">
      这里显示上次获取的状态。腾讯会议客户端更改后，需手动同步。
      <template v-if="fault || lastError"
        >若已在客户端取消，可在「删除记录」中选择「仅删除本地记录」。</template
      >
    </p>
    <p v-if="enabled && meeting?.meeting_id && meeting.record && interview.draft">
      请先校对或丢弃现有转写草稿，再获取腾讯逐字稿。
    </p>
    <p v-if="pending" role="status">
      {{ pending === 'transcript' ? '正在获取腾讯逐字稿…' : '正在联系腾讯会议…' }}
    </p>
    <p v-else-if="feedback" role="status">{{ feedback }}</p>
    <p v-if="meeting?.state === 'unknown'" class="warning">
      请先核对腾讯会议中的「{{ meeting.subject }}」，再同步会议状态，避免重复操作。
    </p>
    <p v-else-if="meeting?.state === 'pending'" class="warning">
      会议操作正在处理，提交满一分钟后可同步状态，请勿重复提交。
    </p>
    <p v-if="lastError || fault || needsRefresh" class="error" role="alert">
      {{ fault || lastError }} {{ needsRefresh ? '请刷新面试记录后核对结果。' : '' }}
    </p>

    <dialog v-if="enabled && canCreate" ref="createDialog" aria-label="创建腾讯会议">
      <form @submit.prevent="run('create')">
        <h3>创建腾讯会议</h3>
        <p>{{ interview.candidate_name }} · {{ interview.job_title }}</p>
        <p>{{ time.formatRange(new Date(interview.start_at), new Date(interview.end_at)) }}</p>
        <p v-if="isShowcase">仅模拟会议状态，不创建会议、不录制、不发出邀请。</p>
        <p v-else>将按当前排期创建真实会议，系统不会发送邀请。</p>
        <label>
          <input id="meeting-record" v-model="record" type="checkbox" @change="consent = false" />
          自动云录制并生成逐字稿
        </label>
        <label v-if="record" class="warning">
          <input id="record-consent" v-model="consent" type="checkbox" />
          我已获得所有参会人的录制和转写授权
        </label>
        <footer>
          <button type="button" class="btn" @click="createDialog?.close()">返回</button>
          <button
            type="submit"
            class="btn primary"
            :disabled="locked || !canCreate || (record && !consent)"
          >
            确认创建
          </button>
        </footer>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.meeting {
  margin: 0 var(--pad) 16px;
  padding: 11px 14px;
  border-radius: 9px;
  background: var(--bg);
  color: var(--muted);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.row,
strong,
a,
button,
label,
footer {
  display: flex;
  align-items: center;
  gap: 5px;
}
.row {
  flex-wrap: wrap;
  gap: 6px 16px;
}
strong,
dialog {
  color: var(--text);
}
strong svg,
.row button:not(.btn) {
  color: var(--primary);
}
.row button:not(.btn):hover {
  text-decoration: underline;
}
.row .btn {
  margin-left: auto;
  padding: 5px 10px;
  min-height: 30px;
}
.meeting > * + * {
  margin-top: 8px;
}
[data-meeting-status='ongoing'] {
  color: #07795e;
}
.warning,
[data-operation-state='unknown'],
[data-operation-state='pending'] {
  color: #915304;
}
[data-operation-state='failed'] {
  color: #aa2038;
}
.meeting dialog {
  width: min(426px, calc(100% - 28px));
  margin: auto;
  border: 0;
  border-radius: 14px;
  padding: 22px;
  font-size: 14px;
}
dialog::backdrop {
  background: #19243b66;
}
form {
  display: grid;
  gap: 12px;
}
label {
  align-items: flex-start;
  gap: 8px;
}
input {
  width: auto;
  margin: 4px 0 0;
  accent-color: var(--primary);
}
footer {
  margin-top: 5px;
  justify-content: flex-end;
  gap: 10px;
}
</style>
