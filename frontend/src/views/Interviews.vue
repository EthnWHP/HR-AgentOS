<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import {
  CalendarDays,
  CalendarPlus,
  ChevronLeft,
  ChevronRight,
  Clock3,
  FileText,
  FileUp,
  History,
  LoaderCircle,
  Mic,
  MessagesSquare,
  NotebookPen,
  Pencil,
  RefreshCw,
  Search,
  Trash2,
  X,
} from 'lucide-vue-next'
import {
  api,
  ApiError,
  type Interview,
  type InterviewDeleteChoice,
  type InterviewEvaluation,
  type InterviewSummary,
  type ScheduleStatus,
} from '../api'
import { notificationRevision } from '../api/activity'
import InterviewDelete from './InterviewDelete.vue'
import InterviewMaterial from './InterviewMaterial.vue'
import InterviewMeeting from './InterviewMeeting.vue'
import InterviewTranscription from './InterviewTranscription.vue'
import InterviewSchedule from './InterviewSchedule.vue'
import InterviewReport from './InterviewReport.vue'
import JobPreview from './JobPreview.vue'

const scheduleLabels = {
  scheduled: '已安排',
  ongoing: '进行中',
  completed: '已结束',
  cancelled: '已取消',
}
const analysisLabels = {
  not_started: '待上传',
  transcript_ready: '待分析',
  analyzing: '分析中',
  completed: '已分析',
  failed: '分析失败',
}
const tabs = [
  { id: 'report', text: '面试评价', icon: MessagesSquare },
  { id: 'transcript', text: '逐字稿', icon: FileText },
  { id: 'plan', text: '方案快照', icon: NotebookPen },
  { id: 'history', text: '变更记录', icon: History },
] as const
const tab = ref<(typeof tabs)[number]['id']>('report')
const date = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' })
const time = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
function stamp(iso: string) {
  const d = new Date(iso)
  return date.format(d) + ' ' + time.format(d)
}
function period(item: InterviewSummary) {
  const end = new Date(item.end_at)
  return (
    stamp(item.start_at) +
    ' – ' +
    (date.format(end) === date.format(new Date(item.start_at)) ? time.format(end) : stamp(item.end_at))
  )
}
function message(e: unknown) {
  return e instanceof ApiError ? e.message : '网络异常，请稍后重试。'
}

const route = useRoute()
const router = useRouter()
const schedule = ref<InstanceType<typeof InterviewSchedule>>()
const deletion = ref<InstanceType<typeof InterviewDelete>>()
const materials = ref<InstanceType<typeof InterviewMaterial>>()
const transcription = ref<InstanceType<typeof InterviewTranscription>>()
const capabilities = ref({ asr_enabled: false, meeting_enabled: false })
const capabilityError = ref(false)
const rows = ref<InterviewSummary[]>([])
const page = ref(1)
const size = 8
const total = ref(0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / size)))
const search = ref('')
const status = ref<ScheduleStatus | ''>('')
const loading = ref(true)
const listError = ref('')
const selected = ref('')
const current = ref<Interview>()
// 仅同一场面试的排期、转写复核或分析状态变化才刷新待办，普通轮询不重复查询。
watch(current, (item, previous) => {
  if (!item || item.id !== previous?.id) return
  if (
    item.schedule_status !== previous.schedule_status ||
    item.analysis_status !== previous.analysis_status ||
    !!item.draft !== !!previous.draft
  )
    notificationRevision.value++
})
const readError = ref('')
const actionError = ref('')
const showActionError = computed(() => {
  // 远端拒绝时，回读后的会议区已显示服务端保存的错误。
  const persisted = current.value?.meeting?.error
  return actionError.value && !(persisted && actionError.value.startsWith(persisted))
})
const actionBusy = ref(false)
const meetingBusy = ref(false)
const mediaBusy = ref(false)
const busy = computed(() => actionBusy.value || meetingBusy.value || mediaBusy.value)
const meetingUnresolved = computed(() =>
  ['pending', 'unknown'].includes(current.value?.meeting?.state ?? ''),
)
const needsDeleteChoice = computed(() => {
  const meeting = current.value?.meeting
  return (
    meetingUnresolved.value ||
    (!!meeting?.meeting_id && !['cancelled', 'completed'].includes(meeting.status))
  )
})
const active = computed(
  () => current.value?.schedule_status === 'scheduled' || current.value?.schedule_status === 'ongoing',
)
const analyzing = computed(() => current.value?.analysis_status === 'analyzing')
const expired = ref(false)

let listRequest = 0
let readRequest = 0
let timer: ReturnType<typeof setTimeout> | undefined
onBeforeUnmount(() => {
  listRequest++
  stopPoll()
})

function stopPoll() {
  readRequest++
  clearTimeout(timer)
}

function syncStatus(item: Interview) {
  const row = rows.value.find((r) => r.id === item.id)
  if (row) {
    row.analysis_status = item.analysis_status
    row.schedule_status = item.schedule_status
  }
}

function accept(item: Interview) {
  stopPoll()
  current.value = item
  syncStatus(item)
  expired.value =
    item.analysis_status === 'analyzing' &&
    (!item.analysis_started_at || Date.now() - Date.parse(item.analysis_started_at) >= 600_000)
  if (item.analysis_status === 'analyzing' && !expired.value) {
    // 上次读取完成后再排下一次，轮询只读取进度，不重发模型请求。
    timer = setTimeout(() => void read(item.id), 2000)
  }
}

async function read(id: string) {
  stopPoll()
  const request = readRequest
  readError.value = ''
  try {
    const item = await api.getInterview(id)
    if (request === readRequest) accept(item)
  } catch (e) {
    if (request === readRequest) readError.value = '面试记录读取失败，' + message(e)
  }
}
function select(id: string, saved?: Interview) {
  stopPoll()
  selected.value = id
  current.value = undefined
  tab.value = 'report'
  readError.value = actionError.value = ''
  if ((route.query.id ?? '') !== id || route.query.evaluation)
    void router.replace({ path: route.path, query: id ? { id } : {} })
  if (saved) accept(saved)
  else if (id) void read(id)
}

async function list(to = 1, focus = '', keepSelection = false) {
  const request = ++listRequest
  loading.value = true
  listError.value = ''
  try {
    const data = await api.listInterviews({
      page: to,
      size,
      search: search.value.trim(),
      schedule_status: status.value,
    })
    if (request !== listRequest) return
    rows.value = data.items
    page.value = to
    total.value = data.total
    if (to > pages.value) return await list(pages.value, focus, keepSelection)
    // 保存后的列表可能晚于上传或分析结果返回。仅同步列表，避免覆盖较新的详情。
    if (keepSelection) {
      if (current.value) syncStatus(current.value)
    } else select(focus || data.items[0]?.id || '')
  } catch (e) {
    if (request === listRequest) listError.value = '列表读取失败，' + message(e)
  } finally {
    if (request === listRequest) loading.value = false
  }
}
function clearFilters() {
  status.value = ''
  search.value = ''
  void list()
}

async function checkCapabilities() {
  try {
    capabilities.value = await api.interviewCapabilities()
    capabilityError.value = false
  } catch {
    capabilityError.value = true
  }
}
onMounted(() => {
  void checkCapabilities()
  const { evaluation, id } = route.query
  if (typeof evaluation === 'string' && evaluation) schedule.value?.open(undefined, evaluation)
  void list(1, typeof id === 'string' ? id : '')
})

// 面试页内点击另一条待办时组件会被复用。内部选中后写回 URL 无需再次读取。
onBeforeRouteUpdate(({ query }) => {
  if (query.id && query.id !== selected.value && (busy.value || document.querySelector('dialog[open]')))
    return false
})
watch(
  () => route.query.id,
  (id) => {
    if (typeof id !== 'string' || !id || id === selected.value) return
    select(id)
    if (loading.value) void list(page.value, '', true)
  },
)

function saved(item: Interview) {
  // 首次安排的候选人可能不在列表第一页，优先展示服务端返回的记录。
  search.value = status.value = ''
  select(item.id, item)
  void list(1, '', true)
}

function uploaded(item: Interview) {
  if (item.id !== selected.value) return
  actionError.value = readError.value = ''
  tab.value = 'report'
  accept(item)
}

function meetingSaved(item: Interview) {
  if (item.id !== selected.value) return
  actionError.value = readError.value = ''
  accept(item)
  void list(page.value, '', true)
}

async function refreshSchedule(id: string, reason: string) {
  if (id !== selected.value) return
  actionError.value = reason
  await read(id)
  if (id === selected.value) void list(page.value, '', true)
}

function deleteLinked(id: string, choice: InterviewDeleteChoice) {
  if (id === current.value?.id && needsDeleteChoice.value) void act('delete', choice)
}

function reviewed(item: Interview, evaluation: InterviewEvaluation) {
  if (item.id !== current.value?.id) return
  current.value.evaluation = evaluation
  // 人工改分只返回评价。关联会议的删除确认还需要这次修改后的面试版本。
  if (needsDeleteChoice.value) void read(item.id)
}

async function act(action: 'cancel' | 'delete' | 'analyze', choice?: InterviewDeleteChoice) {
  const item = current.value
  if (!item || busy.value) return
  if (action === 'delete' && needsDeleteChoice.value && !choice) {
    deletion.value?.open()
    return
  }
  const prompt = {
    cancel:
      '确定取消「' +
      item.candidate_name +
      '」的面试排期' +
      (item.meeting?.meeting_id ? '和关联的腾讯会议' : '') +
      '？逐字稿与评价会保留。',
    delete:
      '确定删除「' + item.candidate_name + '」的这场面试及其逐字稿、评价和变更记录？此操作无法撤销。',
    analyze: item.evaluation ? '将当前评价移入变更记录并重新分析？' : '',
  }[action]
  if (prompt && !choice && !confirm(prompt)) return
  stopPoll()
  const request = readRequest
  actionError.value = ''
  actionBusy.value = true
  try {
    if (action === 'delete') {
      if (choice) await api.deleteInterview(item.id, choice)
      else await api.deleteInterview(item.id)
      if (request !== readRequest) return
      select('')
      await list(page.value)
    } else if (action === 'cancel') {
      const updated = await api.updateInterview(item.id, { schedule_status: 'cancelled' })
      if (request === readRequest) saved(updated)
    } else {
      const updated = await api.analyzeInterview(item.id)
      if (request === readRequest) uploaded(updated)
    }
  } catch (e) {
    if (request !== readRequest) return
    // 取消或删除失败时仍可跟踪原分析，重复提交的 409 只恢复查询。
    const duplicate = e instanceof ApiError && e.code === 'ANALYSIS_RUNNING'
    if (!duplicate) {
      actionError.value = message(e)
      if (e instanceof ApiError && e.code === 'MEETING_QUOTA_EXHAUSTED') {
        actionError.value += ' 如已在腾讯会议客户端取消，点击「删除记录」可选「仅删除本地记录」。'
      }
    }
    if (analyzing.value || duplicate || item.meeting) await read(item.id)
  } finally {
    actionBusy.value = false
  }
}
</script>

<template>
  <header class="heading">
    <div>
      <h1>面试记录</h1>
      <p>管理本地排期，核对面试问答和评价依据</p>
    </div>
    <button class="btn primary" :disabled="busy" @click="schedule?.open()">
      <CalendarPlus :size="17" />安排面试
    </button>
  </header>
  <div class="interviews">
    <aside class="card">
      <header>
        <h2>
          面试列表 <small>{{ total }}</small>
        </h2>
        <button
          aria-label="刷新"
          title="刷新"
          class="icon"
          :disabled="loading || busy"
          @click="list(page, selected)"
        >
          <RefreshCw :size="16" />
        </button>
      </header>
      <form role="search" @submit.prevent="list()">
        <div class="keyword">
          <input
            type="search"
            v-model="search"
            placeholder="姓名或岗位"
            aria-label="姓名或岗位"
            maxlength="100"
            :disabled="busy"
          /><button :disabled="busy" aria-label="搜索"><Search :size="16" /></button>
        </div>
        <select v-model="status" aria-label="排期状态" :disabled="busy" @change="list()">
          <option value="">全部排期</option>
          <option v-for="(label, key) in scheduleLabels" :value="key" :key="key">{{ label }}</option>
        </select>
      </form>
      <div class="error" role="alert" v-if="listError">
        {{ listError }} <button class="link" @click="list(page, selected)">重试</button>
      </div>
      <div class="placeholder" v-else-if="loading" role="status">正在读取面试列表…</div>
      <div class="record-list" v-else-if="rows.length">
        <button
          v-for="row in rows"
          :key="row.id"
          class="record"
          :disabled="busy"
          :aria-pressed="selected === row.id"
          @click="select(row.id)"
        >
          <span class="row-title"
            ><b>{{ row.candidate_name || '未填写姓名' }}</b
            ><span class="badge" :class="row.schedule_status">{{
              scheduleLabels[row.schedule_status]
            }}</span></span
          >
          <span class="job">{{ row.job_title || '岗位未填写' }}</span>
          <span class="row-meta"
            ><Clock3 :size="13" />{{ stamp(row.start_at)
            }}<span class="analysis" :class="row.analysis_status">{{
              analysisLabels[row.analysis_status]
            }}</span></span
          >
        </button>
      </div>
      <div v-else class="placeholder">
        <template v-if="search || status"
          >没有符合条件的面试 <button class="link" @click="clearFilters">清除筛选</button></template
        >
        <template v-else>尚未安排面试</template>
      </div>
      <footer v-if="pages > 1">
        <button
          class="icon"
          aria-label="上一页"
          :disabled="page === 1 || busy || loading"
          @click="list(page - 1)"
        >
          <ChevronLeft :size="17" />
        </button>
        {{ page }} / {{ pages }}
        <button
          class="icon"
          aria-label="下一页"
          :disabled="page >= pages || busy || loading"
          @click="list(page + 1)"
        >
          <ChevronRight :size="17" />
        </button>
      </footer>
    </aside>

    <section class="card detail" id="interview-detail">
      <div class="error" v-if="readError" role="alert">
        {{ readError }} <button class="link" @click="read(selected)">重试</button>
      </div>
      <template v-if="current">
        <header class="intro">
          <div class="details">
            <div class="identity">
              <h2>{{ current.candidate_name || '未填写姓名' }}</h2>
              <span
                class="badge"
                :class="current.schedule_status"
                :data-status="current.schedule_status"
                >{{ scheduleLabels[current.schedule_status] }}</span
              >
              <span
                class="analysis"
                :class="current.analysis_status"
                :data-analysis="current.analysis_status"
                >{{ analysisLabels[current.analysis_status] }}</span
              >
            </div>
            <p>
              {{ current.job_title || '未填写岗位'
              }}<small v-if="current.job_source === 'resume'"> · 来自简历自述</small>
            </p>
            <p class="period"><CalendarDays :size="15" />{{ period(current) }}</p>
          </div>
          <button
            class="btn primary"
            :disabled="busy || !!current.draft || (analyzing && !expired)"
            @click="materials?.open()"
          >
            <FileUp :size="16" />上传材料
          </button>
        </header>
        <div class="controls">
          <button
            v-if="capabilities.asr_enabled || current.draft"
            :class="{ link: !!current.draft }"
            :disabled="busy || (analyzing && !expired)"
            @click="transcription?.open()"
          >
            <Mic :size="15" />{{ current.draft ? '校对逐字稿' : '音视频转写' }}
          </button>
          <button :disabled="busy || meetingUnresolved" @click="schedule?.open(current)">
            <Pencil :size="14" />{{ active ? '调整排期' : '修改姓名' }}
          </button>
          <button v-if="active" :disabled="busy || meetingUnresolved" @click="act('cancel')">
            <X :size="15" />取消面试
          </button>
          <button
            v-if="current.transcript && (!analyzing || expired)"
            :disabled="busy"
            @click="act('analyze')"
          >
            <RefreshCw :size="14" />{{
              expired || current.analysis_status === 'failed'
                ? '重试分析'
                : current.evaluation
                  ? '重新分析'
                  : '开始分析'
            }}
          </button>
          <button class="danger" :disabled="busy" @click="act('delete')">
            <Trash2 :size="14" />删除记录
          </button>
        </div>
        <p v-if="showActionError" class="error" role="alert">{{ actionError }}</p>
        <p v-if="capabilityError" class="error" role="alert">
          会议和转写配置读取失败。<button class="link" @click="checkCapabilities">重新检查</button>
        </p>
        <p v-else-if="!capabilities.asr_enabled && !current.draft" class="feature-hint">
          阿里云 DashScope 语音识别未就绪，仍可上传文字逐字稿。
        </p>
        <p v-if="current.draft" class="feature-hint">
          {{
            current.draft.source === 'tencent' ? '腾讯会议' : '音视频'
          }}转写草稿已保存，点击「校对逐字稿」确认后再分析。
        </p>
        <InterviewMeeting
          :key="current.id"
          :interview="current"
          :enabled="capabilities.meeting_enabled"
          :disabled="actionBusy || mediaBusy || (analyzing && !expired)"
          @busy="meetingBusy = $event"
          @saved="meetingSaved"
        />
        <nav aria-label="面试详情">
          <template v-for="option in tabs" :key="option.id">
            <button
              v-if="option.id !== 'history' || current.analysis_history.length"
              :aria-pressed="tab === option.id"
              @click="tab = option.id"
            >
              <component :is="option.icon" :size="15" />{{ option.text }}
            </button>
          </template>
        </nav>
        <div v-if="tab === 'report'" class="report">
          <InterviewReport
            v-if="current.evaluation"
            :key="current.id"
            :interview="current"
            :disabled="busy"
            @saved="reviewed(current, $event)"
          />
          <div class="empty" v-else-if="analyzing && !expired" role="status">
            <LoaderCircle class="spin" :size="26" />
            <h3>正在分析逐字稿</h3>
            <p>完成后会自动刷新。你也可以先查看逐字稿或方案快照。</p>
          </div>
          <div v-else-if="expired || current.analysis_status === 'failed'" class="error" role="alert">
            {{
              expired
                ? '分析已超过 10 分钟，可重试分析。'
                : current.analysis_error || '分析失败，请重试。'
            }}
          </div>
          <div class="empty" v-else-if="current.transcript">
            <FileText :size="28" />
            <h3>逐字稿已保留</h3>
            <p>请核对发言人与候选人姓名，点击「开始分析」生成评价。</p>
          </div>
          <div class="empty" v-else>
            <MessagesSquare :size="31" />
            <h3>等待面试逐字稿</h3>
            <p>
              点击「上传材料」，选择文本文档或粘贴对话。<br />分析后可查看问答证据、分项得分并人工复核。
            </p>
          </div>
        </div>
        <div v-else-if="tab === 'transcript'" class="pane">
          <template v-if="current.transcript">
            <h3>{{ current.filename }} · {{ current.transcript.length }} 字</h3>
            <p class="transcript">{{ current.transcript }}</p>
          </template>
          <p v-else>还没有逐字稿，请先上传材料。</p>
        </div>
        <div v-else-if="tab === 'plan'">
          <div v-if="current.plan_content" class="snapshot">
            <JobPreview :streaming="false" :value="current.plan_content" />
          </div>
          <p v-else class="pane">安排本次面试时没有已保存的方案。</p>
        </div>
        <div v-else class="pane">
          <p>以下为材料更新、修改姓名或重新分析前的记录。</p>
          <details
            v-for="(entry, index) in [...current.analysis_history].reverse()"
            :key="entry.at + index"
          >
            <summary>{{ entry.reason }} · {{ stamp(entry.at) }}</summary>
            <h3>{{ entry.candidate_name }} · {{ entry.filename || '无材料' }}</h3>
            <template v-if="entry.evaluation">
              <p>
                原评价 · {{ entry.evaluation.recommendation }} ·
                {{
                  entry.evaluation.total_score == null ? '待定' : entry.evaluation.total_score + ' 分'
                }}
                · {{ entry.evaluation.rule_version }}
              </p>
              <p>{{ entry.evaluation.summary }}</p>
              <p v-for="dimension in entry.evaluation.dimensions" :key="dimension.name">
                {{ dimension.name }} ·
                {{
                  dimension.status === 'scored' ? dimension.score + ' / ' + dimension.max : '样本不足'
                }}
                · {{ dimension.reason }}
              </p>
              <p v-for="item in entry.evaluation.manual_override?.history" :key="item.at">
                人工复核 · {{ item.total_before }} → {{ item.total_after }} · {{ item.note }}
              </p>
            </template>
            <p v-else>当时尚未生成评价。</p>
            <details v-if="entry.transcript">
              <summary>查看当时的逐字稿</summary>
              <p class="transcript">{{ entry.transcript }}</p>
            </details>
          </details>
        </div>
        <InterviewMaterial :key="current.id" ref="materials" :interview="current" @saved="uploaded" />
        <InterviewDelete
          v-if="needsDeleteChoice"
          :key="'delete' + current.id"
          ref="deletion"
          :interview="current"
          :enabled="capabilities.meeting_enabled"
          :period="period(current)"
          @confirm="deleteLinked"
        />
        <InterviewTranscription
          :key="'media' + current.id"
          ref="transcription"
          :interview="current"
          :enabled="capabilities.asr_enabled"
          :disabled="actionBusy || meetingBusy"
          @busy="mediaBusy = $event"
          @saved="uploaded"
        />
      </template>
      <div v-else-if="!readError" class="empty">
        <CalendarDays :size="33" />
        <h3 v-if="loading || selected">正在读取面试记录…</h3>
        <h3 v-else-if="search || status || listError">未选择面试</h3>
        <template v-else>
          <h3>安排第一场面试</h3>
          <p>选择已进入面试名单的候选人，排期时会保留当前方案。</p>
          <RouterLink class="btn" to="/recruitment/interview-plans">查看面试名单</RouterLink>
        </template>
      </div>
    </section>
  </div>
  <InterviewSchedule ref="schedule" @saved="saved" @refresh="refreshSchedule" />
</template>

<style scoped>
.feature-hint {
  margin: 0;
  padding: 0 22px 12px;
  color: var(--muted);
  font-size: 13px;
}
.heading,
aside header,
aside footer,
.intro,
.row-title,
.row-meta,
.controls,
.identity,
.period,
nav,
nav button,
.controls button {
  display: flex;
  align-items: center;
  gap: 8px;
}
.heading,
aside header,
aside footer,
.intro,
.row-title {
  justify-content: space-between;
}
.heading {
  margin-bottom: 20px;
}
h1 {
  font-size: 23px;
}
.heading p,
.details p,
.placeholder,
.empty p,
.pane > p,
.job,
.row-meta,
aside footer {
  font-size: 13px;
  color: var(--muted);
}
.heading p,
.details p {
  margin-top: 4px;
}
.interviews {
  display: grid;
  grid-template-columns: minmax(260px, 26%) minmax(0, 1fr);
  align-items: start;
  gap: 20px;
  overflow-wrap: anywhere;
}
aside {
  position: sticky;
  top: calc(var(--header-height) + 20px);
  min-width: 0;
  padding: 14px;
}
aside header {
  margin-bottom: 12px;
}
aside h2 {
  font-size: 16px;
}
small {
  color: var(--muted);
  font-size: 12px;
}
aside small {
  background: var(--bg);
  padding: 2px 7px;
  border-radius: 7px;
  font-weight: 500;
}
.icon,
.keyword button {
  display: grid;
  place-items: center;
  color: var(--muted);
  padding: 7px;
  border-radius: 6px;
}
.icon:not(:disabled):hover,
.keyword button:hover {
  color: var(--primary);
  background: #f0f0ff;
}
form {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 95px;
  gap: 7px;
  margin-bottom: 12px;
}
input,
select {
  font-size: 13px;
  height: 36px;
  padding: 6px 8px;
}
.keyword {
  position: relative;
}
.keyword input {
  padding-right: 30px;
}
.keyword button {
  position: absolute;
  right: 3px;
  top: 3px;
}
.record-list {
  max-height: clamp(240px, calc(100vh - 360px), 740px);
  overflow-y: auto;
}
.record {
  display: block;
  width: 100%;
  text-align: left;
  padding: 12px;
  border-radius: 8px;
  border: 1px solid transparent;
}
.record:focus-visible {
  outline-offset: -3px;
}
.record:hover {
  background: var(--bg);
}
.record[aria-pressed='true'] {
  background: #f2f3ff;
  border-color: #d4d5fe;
}
.row-title b,
.job {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.record[aria-pressed='true'] b {
  color: #4338ca;
}
.job {
  margin: 3px 0 6px;
}
.row-meta {
  gap: 5px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.row-meta .analysis {
  margin-left: auto;
}
.badge,
.analysis {
  white-space: nowrap;
  font-size: 12px;
  font-weight: 500;
  color: var(--muted);
}
.badge {
  border-radius: 5px;
  padding: 2px 7px;
  background: #f1f3f7;
}
.badge.scheduled {
  color: #3554bb;
  background: #e8edff;
}
.badge.ongoing {
  color: #06735c;
  background: #daf8ed;
}
.analysis.completed {
  color: #07795e;
}
.analysis.analyzing,
.analysis.transcript_ready,
.link {
  color: var(--primary);
}
.analysis.failed {
  color: #aa2038;
}
aside footer {
  padding-top: 12px;
  margin-top: 8px;
  border-top: 1px solid var(--line);
}
.placeholder {
  padding: 35px 0;
  text-align: center;
}
.detail {
  --pad: 22px;
  min-width: 0;
}
.intro {
  padding: var(--pad) var(--pad) 0;
  flex-wrap: wrap;
  gap: 14px;
}
.identity,
.controls,
.period,
nav {
  flex-wrap: wrap;
}
.identity h2 {
  font-size: 20px;
}
.period {
  font-variant-numeric: tabular-nums;
}
.controls {
  padding: 12px var(--pad) 14px;
  gap: 6px 18px;
}
.controls button {
  font-size: 13px;
  color: var(--muted);
  gap: 5px;
  padding: 4px 0;
}
.controls .danger {
  margin-left: auto;
}
.controls button:hover {
  color: var(--primary);
}
.controls .danger:hover {
  color: #bd233d;
}
.detail > .error {
  margin: 12px var(--pad);
}
nav {
  padding: 0 var(--pad);
  border-block: 1px solid var(--line);
  background: #fafbfe;
  gap: 0 26px;
}
nav button {
  font-size: 14px;
  gap: 6px;
  color: var(--muted);
  padding: 13px 0;
  border-bottom: 2px solid transparent;
}
nav button[aria-pressed='true'] {
  border-color: var(--primary);
  color: var(--primary);
  font-weight: 600;
}
nav button:hover {
  color: var(--primary);
}
.report,
.pane {
  padding: var(--pad);
}
.empty {
  display: grid;
  justify-items: center;
  text-align: center;
  gap: 10px;
  padding: 60px 12px;
}
.detail > .empty {
  padding: 116px 15px;
}
.empty svg {
  color: var(--primary);
  margin-bottom: 4px;
}
.empty p {
  line-height: 1.9;
}
.empty .btn {
  margin-top: 8px;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.pane h3 {
  font-size: 15px;
}
.pane .transcript {
  white-space: pre-wrap;
  font-size: 14px;
  line-height: 2;
  color: var(--text);
  margin-top: 14px;
}
.snapshot {
  position: relative;
  height: clamp(400px, 65vh, 740px);
}
details {
  margin-top: 15px;
  border-top: 1px solid var(--line);
}
details p,
details h3 {
  margin: 8px 0;
  line-height: 1.75;
}
summary {
  font-weight: 550;
  cursor: pointer;
  color: var(--primary);
  padding-top: 14px;
}
@container workspace (max-width: 900px) {
  .interviews {
    gap: 14px;
  }
  .detail {
    --pad: 16px;
  }
  nav {
    gap: 0 15px;
  }
}
@container workspace (max-width: 760px) {
  .interviews {
    grid-template-columns: minmax(0, 1fr);
  }
  aside {
    position: static;
  }
  .record-list {
    max-height: 203px;
  }
  .intro {
    gap: 10px;
  }
}
@media (max-width: 520px) {
  .heading {
    margin-bottom: 14px;
  }
  .heading h1 {
    font-size: 20px;
  }
  .heading p,
  nav svg {
    display: none;
  }
  .intro .btn {
    font-size: 13px;
    min-height: 34px;
    padding: 6px 12px;
  }
  .controls {
    gap: 4px 12px;
  }
  nav {
    justify-content: space-between;
    gap: 0 6px;
  }
  nav button {
    font-size: 13px;
  }
  .detail {
    --pad: 14px;
  }
  .empty {
    padding: 36px 0;
  }
  .detail > .empty {
    padding: 50px 14px;
  }
}
</style>
