<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ChartNoAxesColumn,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  FileArchive,
  FileText,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  UsersRound,
  X,
} from 'lucide-vue-next'
import {
  api,
  ApiError,
  type Evaluation,
  type EvaluationSummary,
  type EvaluationStatus,
  type Job,
} from '../api'
import { notificationRevision } from '../api/activity'
import ResumeUpload from './ResumeUpload.vue'

const router = useRouter()
const route = useRoute()
const jobs = ref<Job[]>([])
const jobError = ref('')
const jobsLoading = ref(true)
const upload = ref<InstanceType<typeof ResumeUpload>>()
const evidence = ref<HTMLDialogElement>()
const labels = { pending: '待定', interview: '已选面试', rejected: '未通过' }
const date = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', year: 'numeric' })
const filters = ref(emptyFilters())
const page = ref(1)
const size = ref(10)
const total = ref(0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))
const items = ref<EvaluationSummary[]>([])
const selectedId = ref('')
const detail = ref<Evaluation>()
const selected = ref<string[]>([])
const all = computed({
  get: () => items.value.length > 0 && selected.value.length === items.value.length,
  set: (checked: boolean) => {
    selected.value = checked ? items.value.map((row) => row.id) : []
  },
})
const hasFilters = computed(() => Object.values(filters.value).some(Boolean))
const loading = ref(true)
const busy = ref(false)
const listError = ref('')
const detailError = ref('')
const error = ref('')
const notice = ref('')
let listTurn = 0
let detailTurn = 0
let left = false
onBeforeUnmount(() => {
  left = true
  listTurn++
  detailTurn++
})

function emptyFilters() {
  return { job: '', score: 0, days: 0, status: '' as EvaluationStatus | '', search: '' }
}
function errorText(e: unknown) {
  return e instanceof ApiError ? e.message : '请求失败，请检查网络后重试'
}
function name(item: EvaluationSummary) {
  return item.candidate_name || item.filename || '未识别姓名'
}
function since(days: number) {
  const d = new Date()
  d.setDate(d.getDate() - days + 1)
  return [
    d.getFullYear(),
    String(d.getMonth() + 1).padStart(2, '0'),
    String(d.getDate()).padStart(2, '0'),
  ].join('-')
}

async function loadJobs() {
  jobsLoading.value = true
  jobError.value = ''
  try {
    const options: Job[] = []
    let p = 1
    while (!left) {
      const result = await api.listJobs(p++, 100, '', '')
      options.push(...result.items)
      if (!result.items.length || options.length >= result.total) break
    }
    jobs.value = options
    if (!options.some((job) => job.id === filters.value.job)) filters.value.job = ''
  } catch (e) {
    jobError.value = errorText(e)
  } finally {
    jobsLoading.value = false
  }
}

async function select(id: string) {
  const turn = ++detailTurn
  selectedId.value = id
  detail.value = undefined
  detailError.value = ''
  error.value = ''
  try {
    const result = await api.getEvaluation(id)
    if (turn === detailTurn) detail.value = result
  } catch (e) {
    if (turn === detailTurn) detailError.value = errorText(e)
  }
}

// 过滤、分页只请求当前页。快速切换简历时，较早完成或迟到的详情都不能覆盖新选择。
async function load(to = 1, preferred = selectedId.value, direct = false) {
  const turn = ++listTurn
  ++detailTurn
  loading.value = true
  listError.value = ''
  error.value = ''
  selected.value = []
  page.value = to
  const f = filters.value
  try {
    const result = await api.listEvaluations({
      page: to,
      size: size.value,
      status: f.status || undefined,
      search: f.search.trim() || undefined,
      job_description_id: f.job || undefined,
      min_score: f.score || undefined,
      start_date: f.days ? since(f.days) : undefined,
    })
    if (turn !== listTurn) return
    total.value = result.total
    if (to > pages.value) return await load(pages.value)
    items.value = result.items
    // 从智能助手指定评价时，即使不在第一页也按该 ID 读取，避免误选同名候选人。
    const id = direct
      ? preferred
      : (items.value.find((row) => row.id === preferred)?.id ?? items.value[0]?.id)
    if (id) void select(id)
    else {
      detail.value = undefined
      selectedId.value = ''
    }
  } catch (e) {
    if (turn === listTurn) listError.value = errorText(e)
  } finally {
    if (turn === listTurn) loading.value = false
  }
}
function applyRoute() {
  const { job, evaluation, status } = route.query
  filters.value = emptyFilters()
  if (typeof job === 'string' && (jobError.value || jobs.value.some((item) => item.id === job)))
    filters.value.job = job
  if (status === 'pending') filters.value.status = status
  const id = typeof evaluation === 'string' ? evaluation : ''
  void load(1, id, !!id)
}
onMounted(async () => {
  await loadJobs()
  if (!left) applyRoute()
})
watch(
  () => route.query,
  () => {
    if (!jobsLoading.value) applyRoute()
  },
)

function filter(reset = false) {
  if (reset) filters.value = emptyFilters()
  notice.value = ''
  void load()
}
async function refresh() {
  notice.value = ''
  await loadJobs()
  if (!left) await load(page.value)
}
function uploaded(id: string, count: number, jobId: string) {
  notificationRevision.value++
  filters.value = { ...emptyFilters(), job: filters.value.job ? jobId : '' }
  notice.value = '已完成 ' + count + ' 份简历评分，请核对原文和评分依据。'
  void load(1, id)
}

async function change(action: 'interview' | 'rejected' | 'delete') {
  const item = detail.value
  if (!item || busy.value) return
  const target = '「' + name(item) + '」'
  const message = {
    delete:
      '确定删除' +
      target +
      '的简历原件、评价和关联面试方案？若来源为招聘邮箱，收件附件仍会保留。此操作无法撤销。',
    rejected: '确定将' + target + '标记为不通过？',
    interview: '确定将' + target + '标记为面试并进入面试方案？',
  }
  if (!confirm(message[action])) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    if (action === 'delete') await api.deleteEvaluation(item.id)
    else await api.setEvaluationStatus(item.id, action)
    if (left) return
    if (action === 'interview') {
      await router.push('/recruitment/interview-plans?evaluation=' + item.id)
      return
    }
    if (item.status === 'pending') notificationRevision.value++
    notice.value = target + (action === 'delete' ? '的简历已删除' : '已标记为不通过')
    await load(page.value)
  } catch (e) {
    error.value = errorText(e)
  } finally {
    busy.value = false
  }
}
async function download(item?: Evaluation) {
  if (busy.value || (!item && !selected.value.length)) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    const blob = item ? await api.downloadResume(item.id) : await api.exportResumes([...selected.value])
    if (left) return
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = item ? item.filename : '简历附件.zip'
    a.click()
    URL.revokeObjectURL(a.href)
  } catch (e) {
    error.value = errorText(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <header class="heading">
    <div>
      <h1>简历筛选</h1>
      <p>对照简历与评分依据，确认候选人是否进入面试</p>
    </div>
    <button
      class="btn primary"
      :disabled="busy || jobsLoading || !!jobError"
      @click="upload?.open(filters.job)"
    >
      <Upload :size="17" />上传简历
    </button>
  </header>
  <div v-if="jobError" role="alert" class="error">
    无法获取岗位列表，{{ jobError }} <button @click="refresh">重新加载</button>
  </div>
  <form @submit.prevent="filter()">
    <fieldset class="card filters" :disabled="busy || jobsLoading">
      <div class="search">
        <input
          v-model="filters.search"
          type="search"
          aria-label="搜索候选人或岗位"
          placeholder="搜索候选人或岗位"
          maxlength="200"
          @input="!filters.search && filter()"
        />
        <button type="submit" aria-label="搜索"><Search :size="17" /></button>
      </div>
      <select v-model="filters.job" aria-label="按岗位筛选" @change="filter()">
        <option value="">全部岗位</option>
        <option v-for="j in jobs" :key="j.id" :value="j.id">
          {{ j.title }}{{ j.status === 'archived' ? '（已归档）' : '' }} ·
          {{ j.location || j.id.slice(0, 8) }}
        </option>
      </select>
      <select v-model="filters.status" aria-label="按状态筛选" @change="filter()">
        <option value="">全部状态</option>
        <option v-for="(label, key) in labels" :key="key" :value="key">{{ label }}</option>
      </select>
      <select v-model.number="filters.score" aria-label="最低分" @change="filter()">
        <option :value="0">全部分数</option>
        <option v-for="score in [60, 70, 80, 90]" :key="score" :value="score">
          {{ score }} 分及以上
        </option>
      </select>
      <select v-model.number="filters.days" aria-label="上传时间" @change="filter()">
        <option :value="0">全部时间</option>
        <option :value="1">今天</option>
        <option v-for="n in [3, 7, 30]" :key="n" :value="n">近 {{ n }} 天</option>
      </select>
      <div class="controls">
        <button type="button" :disabled="!hasFilters" @click="filter(true)">重置</button>
        <button type="button" :disabled="loading" @click="refresh"><RefreshCw :size="15" />刷新</button>
      </div>
    </fieldset>
  </form>
  <p v-if="notice" role="status" class="notice">{{ notice }}</p>
  <p v-if="error" role="alert" class="error">{{ error }}</p>
  <div v-if="loading" class="card empty" role="status">正在读取简历…</div>
  <div v-else-if="listError" class="card empty" role="alert">
    <p>{{ listError }}</p>
    <button class="btn" @click="load(page)">重新加载</button>
  </div>
  <div v-else-if="!items.length" class="card empty">
    <span class="tile"><UsersRound :size="34" /></span>
    <template v-if="hasFilters">
      <h2>没有符合条件的简历</h2>
      <button class="btn" @click="filter(true)">清除筛选</button>
    </template>
    <template v-else-if="jobs.length">
      <h2>还没有简历</h2>
      <p>选择招聘岗位，上传简历后查看分项得分和评价理由。</p>
      <button class="btn" :disabled="!!jobError" @click="upload?.open('')">上传第一份简历</button>
    </template>
    <template v-else-if="!jobError">
      <h2>先创建一个岗位</h2>
      <p>保存职位描述后，就可以为这个岗位筛选简历。</p>
      <RouterLink class="btn" to="/recruitment/new">新建岗位</RouterLink>
    </template>
  </div>
  <div v-else class="layout">
    <aside class="card">
      <header class="list-top">
        <h2>
          简历列表 <small>{{ total }}</small>
        </h2>
        <button class="link" :disabled="busy || !selected.length" @click="download()">
          <FileArchive :size="15" />导出选中（{{ selected.length }}）
        </button>
      </header>
      <label class="select-all">
        <input
          v-model="all"
          type="checkbox"
          aria-label="全选本页"
          :disabled="busy"
          :indeterminate="!all && selected.length > 0"
        />
        全选本页
      </label>
      <div class="list">
        <div
          v-for="item in items"
          :key="item.id"
          class="row"
          :class="{ current: selectedId === item.id }"
        >
          <input
            v-model="selected"
            type="checkbox"
            :value="item.id"
            :disabled="busy"
            :aria-label="'选择 ' + name(item)"
          />
          <button
            class="candidate"
            :disabled="busy"
            :aria-pressed="item.id === selectedId"
            @click="select(item.id)"
          >
            <span class="truncate">{{ name(item) }}</span>
            <strong>{{ item.total_score }} 分</strong>
            <span class="truncate">{{ item.job_title }}</span>
            <span class="status" :class="item.status">{{ labels[item.status] }}</span>
            <time :datetime="item.created_at">{{ date.format(new Date(item.created_at)) }}</time>
          </button>
        </div>
      </div>
      <footer>
        <select v-model.number="size" aria-label="每页条数" :disabled="busy" @change="filter()">
          <option v-for="n in [10, 20, 50]" :key="n" :value="n">{{ n }} 条 / 页</option>
        </select>
        <button aria-label="上一页" :disabled="page <= 1 || busy" @click="load(page - 1)">
          <ChevronLeft :size="16" />
        </button>
        {{ page }} / {{ pages }}
        <button aria-label="下一页" :disabled="page >= pages || busy" @click="load(page + 1)">
          <ChevronRight :size="16" />
        </button>
      </footer>
    </aside>
    <section v-if="detailError" class="card empty" role="alert">
      <p>{{ detailError }}</p>
      <button class="btn" @click="select(selectedId)">重试</button>
    </section>
    <section v-else-if="!detail" class="card empty" role="status">正在读取评价…</section>
    <section v-else :key="detail.id" class="card details">
      <header class="profile">
        <div class="identity">
          <div class="who">
            <h2>{{ name(detail) }}</h2>
            <span class="status" :class="detail.status">{{ labels[detail.status] }}</span>
          </div>
          <b>{{ detail.job_title }}</b>
          <p v-if="detail.candidate_position && detail.candidate_position !== detail.job_title">
            简历自述职位 · {{ detail.candidate_position }}
          </p>
          <p>
            {{
              [
                detail.work_years != null ? detail.work_years + ' 年工作经验' : '',
                detail.education,
                detail.school,
              ]
                .filter(Boolean)
                .join(' · ')
            }}
          </p>
        </div>
        <div class="score-total" :style="{ '--score': detail.total_score + '%' }">
          <strong>{{ detail.total_score }}</strong>
          <small>{{ detail.mode === 'demo' ? '演示分' : '综合评分' }}</small>
        </div>
      </header>
      <div class="actions">
        <button class="btn" :disabled="busy" @click="download(detail)">
          <Download :size="15" />下载原件
        </button>
        <button class="remove" :disabled="busy" @click="change('delete')">
          <Trash2 :size="15" />删除
        </button>
        <div class="decision">
          <button
            v-if="detail.status !== 'rejected'"
            class="btn"
            :disabled="busy"
            @click="change('rejected')"
          >
            <X :size="16" />不通过
          </button>
          <button
            v-if="detail.status !== 'interview'"
            class="btn primary"
            :disabled="busy"
            @click="change('interview')"
          >
            <Check :size="16" />面试
          </button>
          <RouterLink
            v-else
            class="btn primary"
            :to="'/recruitment/interview-plans?evaluation=' + detail.id"
            >面试方案</RouterLink
          >
        </div>
      </div>
      <div class="compare">
        <section>
          <h3><FileText :size="17" />简历原文</h3>
          <small>{{ detail.filename }}</small>
          <div class="resume-text">{{ detail.resume_text }}</div>
        </section>
        <section class="metrics">
          <h3><ChartNoAxesColumn :size="17" />评价结果</h3>
          <div class="source">
            <small :title="detail.criteria_id || ''">{{
              detail.criteria_version
                ? '岗位标准 v' + detail.criteria_version + ' · ' + detail.criteria_id?.slice(0, 8)
                : '通用标准'
            }}</small>
            <button class="link" @click="evidence?.showModal()">查看评分标准</button>
          </div>
          <p v-if="detail.model_score !== detail.total_score" class="normalized">
            原始得分 {{ detail.model_score }}，已按满分折算为百分制。
          </p>
          <div v-for="(m, i) in detail.metrics" :key="i" class="metric">
            <header>
              <b>{{ m.name }}</b><span
                ><strong>{{ m.score }}</strong> / {{ m.max }} 分</span
              >
            </header>
            <progress v-if="m.max > 0" :value="m.score" :max="m.max" :aria-label="m.name" />
            <p>{{ m.reason || '未提供评分理由' }}</p>
          </div>
        </section>
      </div>
      <dialog ref="evidence" aria-label="评分依据">
        <header>
          <h2>评分依据</h2>
          <button class="btn" @click="evidence?.close()">关闭</button>
        </header>
        <p v-if="detail.criteria_id">
          岗位标准 v{{ detail.criteria_version }} · {{ detail.criteria_id }}
        </p>
        <p v-else>通用标准</p>
        <div class="snapshot">{{ detail.criteria_content }}</div>
        <details>
          <summary>查看评分时的 JD</summary>
          <div class="snapshot">{{ detail.jd_content }}</div>
        </details>
      </dialog>
    </section>
  </div>
  <ResumeUpload ref="upload" :jobs="jobs" @saved="uploaded" />
</template>

<style scoped>
.heading,
.controls,
.controls button,
.list-top,
.select-all,
.link,
.row,
footer,
.profile,
.who,
.actions,
.remove,
.decision,
h3,
.source,
.metric header,
dialog header {
  display: flex;
  align-items: center;
  gap: 8px;
}
.heading,
.list-top,
.controls,
.profile,
.source,
.metric header,
dialog header {
  justify-content: space-between;
}
.heading {
  margin-bottom: 22px;
}
h1 {
  font-size: 26px;
  font-weight: 680;
}
h2 {
  font-size: 17px;
  font-weight: 600;
}
h3 {
  font-size: 15px;
  margin: 0 0 5px;
}
h3 svg,
.link,
strong,
.controls button:hover:not(:disabled) {
  color: var(--primary);
}
p,
small,
.controls button,
.select-all,
footer {
  color: var(--muted);
}
small,
.controls button,
.link,
.select-all,
.actions,
footer {
  font-size: 13px;
}
p {
  margin-top: 5px;
}
.filters {
  margin: 0;
  min-width: 0;
  padding: 16px;
  display: grid;
  align-items: center;
  gap: 10px;
  grid-template-columns: minmax(160px, 2fr) minmax(120px, 1.6fr) repeat(3, minmax(110px, 1fr)) 110px;
}
select,
input {
  font-size: 13px;
  padding: 9px 10px;
  min-width: 0;
}
.search {
  position: relative;
}
.search input {
  padding-left: 36px;
}
.search button {
  position: absolute;
  inset: 0 auto 0 0;
  width: 36px;
  display: grid;
  place-items: center;
  color: var(--muted);
}
.controls {
  padding-inline: 5px;
}
.controls button {
  gap: 4px;
  white-space: nowrap;
}
.error,
.notice {
  margin: 16px 0 0;
}
.error button {
  text-decoration: underline;
}
.notice {
  padding: 10px 14px;
  background: #e9f8f1;
  color: #05745a;
  border-radius: 8px;
  font-size: 13px;
}
.empty {
  margin-top: 18px;
  min-height: 360px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 24px;
  gap: 12px;
}
.empty p {
  margin: 0;
}
.empty .btn {
  margin-top: 8px;
}
.tile {
  width: 72px;
  height: 72px;
  display: grid;
  place-items: center;
  color: var(--primary);
  background: #eef0ff;
  border-radius: 22px;
  margin-bottom: 6px;
}
.layout {
  display: grid;
  grid-template-columns: minmax(285px, 28%) minmax(0, 1fr);
  height: clamp(560px, calc(100dvh - 310px), 1000px);
  margin-top: 18px;
  gap: 18px;
}
aside,
.details {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}
.list-top {
  padding: 16px 18px;
}
.list-top small {
  margin-left: 2px;
}
.select-all {
  padding: 8px 18px;
  background: #f8f9fc;
  border-block: 1px solid var(--line);
  cursor: pointer;
  gap: 12px;
}
input[type='checkbox'] {
  width: 15px;
  height: 15px;
  accent-color: var(--primary);
  margin: 0;
  cursor: pointer;
  flex-shrink: 0;
}
.list {
  flex: 1;
  overflow: auto;
}
.row {
  padding-left: 18px;
  border-bottom: 1px solid var(--line);
}
.row:hover {
  background: #fafbff;
}
.row.current {
  background: #f1f2ff;
  box-shadow: inset 3px 0 var(--primary);
}
.candidate {
  flex: 1;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 3px 6px;
  text-align: left;
  justify-items: start;
  align-items: center;
  color: var(--muted);
  font-size: 13px;
  padding: 13px 18px 13px 4px;
}
.candidate :first-child {
  color: var(--text);
  font-weight: 620;
  font-size: 15px;
}
.candidate strong,
.candidate .status {
  justify-self: end;
}
.candidate strong {
  font-size: 14px;
}
.truncate {
  max-width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
time {
  font-size: 12px;
}
.status {
  background: #fff4da;
  color: #8c6213;
  white-space: nowrap;
  padding: 2px 7px;
  border-radius: 5px;
  font-size: 12px;
}
.interview {
  color: #05745a;
  background: #e4f7ef;
}
.rejected {
  background: #f3f4f7;
  color: #606b7f;
}
footer {
  justify-content: flex-end;
  padding: 12px 16px;
  border-top: 1px solid var(--line);
}
footer select {
  width: auto;
  margin-right: auto;
}
footer button,
footer select {
  padding: 5px 7px;
  border: 1px solid var(--line);
  border-radius: 6px;
  display: grid;
  place-items: center;
}
.profile,
.actions {
  padding: 18px 22px;
}
.profile {
  overflow: auto;
  min-height: 90px;
  flex-shrink: 0;
  max-height: 32%;
}
.details {
  overflow-wrap: anywhere;
}
.identity p,
.identity b {
  font-size: 13px;
  margin: 3px 0 0;
}
.identity b {
  display: block;
  font-weight: 550;
}
.identity h2 {
  font-size: 22px;
}
.score-total {
  background: conic-gradient(var(--primary) var(--score), #eeefff var(--score));
  border-radius: 50%;
  width: 88px;
  height: 88px;
  flex-shrink: 0;
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}
.score-total::before {
  content: '';
  position: absolute;
  inset: 5px;
  background: white;
  border-radius: 50%;
}
.score-total strong,
.score-total small {
  position: relative;
}
.score-total strong {
  font-size: 22px;
  line-height: 1.25;
}
.score-total small {
  font-size: 11px;
}
.actions {
  gap: 16px;
  flex-wrap: wrap;
  padding-top: 0;
}
.actions .btn,
dialog .btn {
  font-size: 13px;
  min-height: 35px;
  padding: 6px 11px;
}
.remove {
  color: #ad3045;
  gap: 5px;
}
.decision {
  margin-left: auto;
}
.compare {
  border-top: 1px solid var(--line);
  display: grid;
  grid-template-columns: 1fr 1fr;
  min-height: 0;
  flex: 1;
}
.compare section {
  overflow: auto;
  padding: 18px 22px;
}
.resume-text,
.snapshot,
.metric p {
  white-space: pre-wrap;
  font-size: 14px;
  line-height: 1.85;
  color: #384562;
}
.resume-text,
.snapshot {
  margin-top: 14px;
}
.metrics {
  border-left: 1px solid var(--line);
}
.source {
  flex-wrap: wrap;
}
.source small,
.source button {
  font-size: 12px;
}
.metric {
  margin-top: 16px;
}
.metric span,
.metric p,
.normalized {
  font-size: 13px;
  color: var(--muted);
}
.metric strong {
  font-size: 15px;
}
.metric p {
  color: #485772;
}
progress {
  display: block;
  margin: 6px 0;
  width: 100%;
  height: 5px;
  appearance: none;
  border: none;
  border-radius: 5px;
  overflow: hidden;
  background: #eff1f7;
}
progress::-webkit-progress-bar {
  background: #eff1f7;
}
progress::-webkit-progress-value {
  background: #746dee;
  border-radius: 5px;
}
progress::-moz-progress-bar {
  background: #746dee;
}
dialog {
  width: min(650px, 94vw);
  max-height: 80dvh;
  padding: 24px;
  border: 0;
  border-radius: 16px;
  color: var(--text);
  overflow-wrap: anywhere;
}
dialog::backdrop {
  background: #18234155;
}
dialog details {
  margin-top: 18px;
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
dialog summary {
  cursor: pointer;
  color: var(--primary);
}
@container workspace (max-width: 1000px) {
  .filters {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
  .search,
  .filters select:first-of-type {
    grid-column: span 2;
  }
  .compare {
    display: block;
    overflow: auto;
  }
  .metrics {
    border-left: none;
    border-top: 1px solid var(--line);
  }
}
@container workspace (max-width: 760px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }
  aside {
    max-height: 375px;
  }
  .list {
    flex: auto;
  }
  .profile {
    max-height: none;
  }
  .compare {
    flex: auto;
  }
  .profile,
  .actions,
  .compare section {
    padding-inline: 16px;
  }
  .resume-text {
    max-height: 300px;
    overflow: auto;
  }
  .heading p {
    display: none;
  }
  h1 {
    font-size: 22px;
  }
}
@media (max-width: 560px) {
  .filters {
    grid-template-columns: 1fr 1fr;
    padding: 12px;
    gap: 8px;
  }
  .search {
    grid-column: span 2;
  }
  .filters select:first-of-type {
    grid-column: auto;
  }
  .actions {
    gap: 10px;
  }
  .actions .btn {
    padding: 6px 8px;
  }
  .remove {
    font-size: 12px;
  }
  .score-total {
    width: 78px;
    height: 78px;
  }
  .identity h2 {
    font-size: 19px;
  }
}
</style>
