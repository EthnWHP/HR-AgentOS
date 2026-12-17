<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import {
  ArrowLeft,
  CalendarPlus,
  Check,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  Copy,
  Download,
  FileText,
  ListChecks,
  PencilLine,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Square,
  Trash2,
  UsersRound,
} from 'lucide-vue-next'
import { api, ApiError, type Evaluation, type EvaluationSummary, type InterviewPlan } from '../api'
import JobPreview from './JobPreview.vue'

const route = useRoute()
const router = useRouter()
const selected = computed(() =>
  typeof route.query.evaluation === 'string' ? route.query.evaluation : '',
)
const people = ref<EvaluationSummary[]>([])
const page = ref(1)
const total = ref(0)
const size = 8
const pages = computed(() => Math.max(1, Math.ceil(total.value / size)))
const keyword = ref('')
const search = ref('')
const loading = ref(true)
const listError = ref('')
let listRequest = 0

function reason(error: unknown) {
  if (!(error instanceof ApiError)) return '请检查网络后重试'
  const count = error.details.question_count
  if (count === undefined || error.message.includes(count + ' 道')) return error.message
  return `${error.message}（识别到 ${count} 道，至少需要 15 道）`
}

function choose(id: string) {
  if (id && selected.value !== id) void router.replace({ path: route.path, query: { evaluation: id } })
}

async function list(to = 1, keepSelection = false) {
  const request = ++listRequest
  listError.value = ''
  loading.value = true
  page.value = to
  try {
    const data = await api.listEvaluations({ status: 'interview', page: to, size, search: search.value })
    if (request !== listRequest) return
    people.value = data.items
    total.value = data.total
    if (to > pages.value) return await list(pages.value, keepSelection)
    // 直接进入指定候选人时，即使不在第一页也不替换。手动筛选后避免误操作名单外的人。
    if (selected.value && (keepSelection || data.items.some((person) => person.id === selected.value)))
      return
    if (data.items.length) choose(data.items[0].id)
    else if (selected.value) void router.replace({ path: route.path })
  } catch (error) {
    if (request === listRequest) listError.value = '名单读取失败，' + reason(error)
  } finally {
    if (request === listRequest) loading.value = false
  }
}

function filter(value: string) {
  search.value = keyword.value = value.trim()
  void list()
}

const tabs = [
  { id: 'resume', label: '简历原文', icon: FileText },
  { id: 'score', label: '评分明细', icon: ListChecks },
  { id: 'plan', label: '面试方案', icon: ClipboardList },
] as const

type Action = 'load' | 'generate' | 'save' | 'verify' | 'delete'
function blank() {
  return {
    person: null as Evaluation | null,
    plan: null as InterviewPlan | null,
    tab: 'resume' as (typeof tabs)[number]['id'],
    draft: '',
    stream: '',
    editingFrom: null as string | null,
    attempt: null as { content: string; key: string } | null,
    busy: null as Action | null,
    failure: null as { action: Action; message: string } | null,
    note: '',
  }
}
const desk = ref(blank())
type Desk = typeof desk.value
const editing = computed(() => desk.value.editingFrom !== null)
const generating = computed(() => desk.value.busy === 'generate')
const writing = computed(() => desk.value.busy === 'save' || desk.value.busy === 'delete')
const changed = computed(() => desk.value.draft !== (desk.value.plan?.content ?? ''))
const locked = computed(() => !!desk.value.busy || desk.value.failure?.action === 'verify')
const updated = computed(
  () => desk.value.plan && new Date(desk.value.plan.updated_at).toLocaleString('zh-CN'),
)
let controller: AbortController | undefined

// 切换候选人即换一份独立的编辑状态。迟到的读取或生成结果不能写入新候选人的方案。
async function open(id: string) {
  controller?.abort()
  desk.value = blank()
  if (!id) return
  const d = desk.value
  d.busy = 'load'
  try {
    const [person, plan] = await Promise.all([api.getEvaluation(id), api.getPlanFor(id)])
    if (person.id !== id || (plan && plan.resume_evaluation_id !== id))
      throw new ApiError('READ_MISMATCH', '候选人与面试方案不匹配，请重新读取')
    if (person.status !== 'interview')
      throw new ApiError('NOT_SELECTED', '请先在简历筛选中将候选人标为面试')
    d.person = person
    if (plan) assign(d, plan)
  } catch (error) {
    d.failure = { action: 'load', message: '读取失败，' + reason(error) }
  } finally {
    d.busy = null
  }
}
watch(selected, open, { immediate: true })

function canLeave() {
  if (writing.value) return false
  if (generating.value) return window.confirm('离开将停止本次生成，继续吗？')
  return !changed.value || window.confirm('面试方案尚未保存，确定放弃修改吗？')
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (changed.value || generating.value || writing.value) event.preventDefault()
}
onBeforeRouteLeave((to) => to.path === '/login' || canLeave())
onBeforeRouteUpdate((to) => to.query.evaluation === selected.value || canLeave())
onMounted(() => {
  window.addEventListener('beforeunload', beforeUnload)
  void list(1, true)
})
onBeforeUnmount(() => {
  ++listRequest
  controller?.abort()
  desk.value = blank()
  window.removeEventListener('beforeunload', beforeUnload)
})

function assign(d: Desk, plan: InterviewPlan) {
  d.plan = plan
  d.draft = plan.content
  d.tab = 'plan'
  d.editingFrom = null
  d.attempt = null
}

async function verify(d: Desk) {
  if (!d.plan) return
  d.busy = 'verify'
  d.failure = null
  try {
    const plan = await api.getPlanFor(d.plan.resume_evaluation_id)
    if (
      !plan ||
      plan.resume_evaluation_id !== d.plan.resume_evaluation_id ||
      plan.id !== d.plan.id ||
      plan.content !== d.draft
    )
      throw new ApiError('READ_MISMATCH', '当前方案与保存内容不一致，请刷新核对')
    assign(d, plan)
  } catch (error) {
    d.failure = { action: 'verify', message: '已保存但回读失败，' + reason(error) }
  } finally {
    d.busy = null
  }
}

async function save(d: Desk) {
  if (!d.person || !d.draft.trim() || locked.value) return
  d.busy = 'save'
  d.failure = null
  d.note = ''
  const content = d.draft.trim()
  // 同一份正文重试沿用原键。保存已返回时只重试读取，不再触发生成或写入。
  if (d.attempt?.content !== content) d.attempt = { content, key: crypto.randomUUID() }
  try {
    const plan = await api.savePlan(d.person.id, content, d.attempt.key)
    if (plan.resume_evaluation_id !== d.person.id || plan.content !== content)
      throw new ApiError('SAVE_MISMATCH', '返回的方案与本次提交不一致，请重新核对')
    assign(d, plan)
    if (desk.value === d) await verify(d)
  } catch (error) {
    d.failure = { action: 'save', message: '保存失败，正文已保留。' + reason(error) }
  } finally {
    d.busy = null
  }
}

async function generate() {
  const d = desk.value
  if (!d.person || locked.value || editing.value) return
  if (d.draft && !window.confirm('新方案生成成功后将覆盖当前方案并自动保存，继续吗？')) return
  controller = new AbortController()
  const { signal } = controller
  d.tab = 'plan'
  d.busy = 'generate'
  d.failure = null
  d.note = ''
  d.stream = ''
  try {
    const result = await api.generatePlan(d.person.id, (part) => (d.stream += part), signal)
    // 只有 SSE 正常结束并通过题数校验才保存，断流或主动停止时保留原稿。
    if (signal.aborted || desk.value !== d) return
    if (!result.response.trim()) throw new ApiError('EMPTY_CONTENT', '未收到方案正文')
    if (result.stats.question_count === undefined)
      throw new ApiError('INVALID_RESPONSE', '未收到题数校验结果，请重新生成')
    if (result.stats.question_count < 15)
      throw new ApiError('CONTENT_BELOW_THRESHOLD', '面试题数量不足', result.stats)
    d.draft = result.response
  } catch (error) {
    if (!signal.aborted) d.failure = { action: 'generate', message: '生成失败，' + reason(error) }
    return
  } finally {
    d.busy = null
    d.stream = ''
    if (signal.aborted) d.note = '已停止生成'
  }
  await save(d)
}

function edit() {
  desk.value.editingFrom = desk.value.draft
  desk.value.note = ''
}

function cancelEdit() {
  const d = desk.value
  d.draft = d.editingFrom!
  d.editingFrom = null
  d.failure = null
}

async function remove() {
  const d = desk.value
  if (!d.plan || !window.confirm('确定删除这份面试方案吗？简历和评分会保留。')) return
  d.busy = 'delete'
  d.failure = null
  d.note = ''
  try {
    await api.deletePlan(d.plan.id)
    d.plan = null
    d.draft = ''
    d.note = '面试方案已删除'
  } catch (error) {
    d.failure = { action: 'delete', message: '删除失败，' + reason(error) }
  } finally {
    d.busy = null
  }
}

async function copy() {
  const d = desk.value
  try {
    await navigator.clipboard.writeText(d.draft)
    d.note = '已复制'
  } catch {
    d.note = '未获剪贴板权限，请手动复制'
  }
}

const menu = ref<HTMLDetailsElement>()
function download(ext: 'md' | 'txt') {
  if (menu.value) menu.value.open = false
  const { person, draft } = desk.value
  if (!person) return
  const title = [person.candidate_name, person.job_title, '面试方案'].filter(Boolean).join(' · ')
  const body = (ext === 'md' ? '# ' : '') + title + '\n\n' + draft
  const type = ext === 'md' ? 'text/markdown' : 'text/plain'
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([body], { type: type + ';charset=utf-8' }))
  link.download = title.replace(/[\\/:*?"<>|]/g, '_') + '.' + ext
  link.click()
  URL.revokeObjectURL(link.href)
}
</script>

<template>
  <header class="heading">
    <h1>面试方案</h1>
    <RouterLink to="/recruitment/resumes"><ArrowLeft :size="16" /> 返回简历筛选</RouterLink>
  </header>
  <div class="layout">
    <aside class="card">
      <header>
        <h2>
          <UsersRound :size="18" /> 面试名单 <small>{{ total }} 人</small>
        </h2>
        <button aria-label="刷新名单" :disabled="loading" @click="list(page)">
          <RefreshCw :size="15" />
        </button>
      </header>
      <form role="search" @submit.prevent="filter(keyword)">
        <input
          v-model="keyword"
          type="search"
          placeholder="搜索姓名或岗位"
          aria-label="搜索姓名或岗位"
          maxlength="100"
        />
        <button aria-label="搜索" type="submit"><Search :size="17" /></button>
      </form>
      <p v-if="listError" role="alert" class="error">
        {{ listError }} <button class="link" @click="list(page)">重试</button>
      </p>
      <p v-else-if="loading" class="empty">正在读取名单…</p>
      <div v-else-if="!people.length" class="empty">
        <template v-if="search">
          没有匹配的候选人 <button class="link" @click="filter('')">清除筛选</button>
        </template>
        <template v-else>尚未添加面试候选人</template>
      </div>
      <div v-else class="people">
        <button
          v-for="item in people"
          :key="item.id"
          class="person"
          :aria-pressed="selected === item.id"
          :disabled="writing"
          @click="choose(item.id)"
        >
          <span class="initial">{{ (item.candidate_name || '候')[0] }}</span>
          <span class="identity">
            <strong>{{ item.candidate_name || item.filename }}</strong>
            <small>{{ item.job_title }}</small>
          </span>
          <span class="mark">{{ item.total_score }} 分</span>
        </button>
      </div>
      <footer v-if="pages > 1" class="pager">
        <button aria-label="上一页" :disabled="page === 1 || loading" @click="list(page - 1)">
          <ChevronLeft :size="16" />
        </button>
        {{ page }} / {{ pages }}
        <button aria-label="下一页" :disabled="page === pages || loading" @click="list(page + 1)">
          <ChevronRight :size="16" />
        </button>
      </footer>
    </aside>

    <section class="card document">
      <div v-if="desk.busy === 'load' || (loading && !selected)" class="empty" role="status">
        正在读取候选人…
      </div>
      <div v-else-if="desk.failure?.action === 'load'" class="empty" role="alert">
        {{ desk.failure.message }}
        <button class="btn" @click="open(selected)">重新读取</button>
      </div>
      <div v-else-if="!desk.person" class="empty">
        <ClipboardList :size="36" />
        <h2>
          {{ total ? '请从名单中选择候选人' : search ? '请更换筛选条件' : '还没有待面试的候选人' }}
        </h2>
        <p>在简历筛选中将候选人标为面试，即可根据简历和岗位生成专属面试题。</p>
        <RouterLink to="/recruitment/resumes" class="btn primary">前往简历筛选</RouterLink>
      </div>
      <template v-else>
        <header class="profile">
          <div>
            <h2>
              {{ desk.person.candidate_name || desk.person.filename }}
              <span class="mark">简历评分 {{ desk.person.total_score }} 分</span>
            </h2>
            <p>
              {{ desk.person.job_title }}
              <span v-if="desk.person.work_years != null"> · {{ desk.person.work_years }} 年经验</span>
              <span v-if="desk.person.education"> · {{ desk.person.education }}</span>
            </p>
          </div>
          <div class="plan-actions">
            <button v-if="generating" class="btn" @click="controller?.abort()">
              <Square :size="15" /> 停止生成
            </button>
            <button
              v-else
              class="btn"
              :class="{ primary: !desk.plan }"
              :disabled="locked || editing"
              @click="generate"
            >
              <Sparkles :size="16" />
              {{ desk.draft || desk.failure?.action === 'generate' ? '重新生成' : '生成面试方案' }}
            </button>
            <button
              class="btn"
              :class="{ primary: !!desk.plan }"
              :disabled="locked || editing || changed"
              @click="
                router.push({ path: '/recruitment/interviews', query: { evaluation: desk.person.id } })
              "
            >
              <CalendarPlus :size="16" /> 安排面试
            </button>
          </div>
        </header>
        <nav aria-label="候选人资料">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            :aria-pressed="desk.tab === tab.id"
            :disabled="!!desk.busy || editing"
            @click="desk.tab = tab.id"
          >
            <component :is="tab.icon" :size="16" /> {{ tab.label }}
          </button>
        </nav>
        <div v-if="desk.tab === 'resume'" class="canvas">
          <JobPreview :value="desk.person.resume_text" :streaming="false" />
        </div>
        <section v-else-if="desk.tab === 'score'" class="canvas">
          <div class="scores">
            <p>
              {{ desk.person.mode === 'demo' ? '离线示例' : 'Dify 评分' }} ·
              {{
                desk.person.criteria_version
                  ? '岗位评分标准 v' + desk.person.criteria_version
                  : '内置评分标准'
              }}
            </p>
            <section v-for="(metric, index) in desk.person.metrics" :key="index" class="metric">
              <header>
                <h3>{{ metric.name }}</h3>
                <b>{{ metric.score }} / {{ metric.max }} 分</b>
              </header>
              <p>{{ metric.reason || '暂无评分说明' }}</p>
            </section>
            <details>
              <summary>查看评分标准原文</summary>
              <p>{{ desk.person.criteria_content }}</p>
            </details>
          </div>
        </section>
        <div v-else-if="!desk.draft && !generating && !editing" class="empty">
          <ClipboardList :size="34" />
          <h2>尚未生成面试方案</h2>
          <p>将根据简历和岗位描述生成至少 15 道面试题，生成完成后自动保存。</p>
        </div>
        <div v-else class="canvas">
          <textarea
            v-if="editing"
            id="plan-body"
            v-model="desk.draft"
            aria-label="面试方案正文"
            maxlength="50000"
            :disabled="locked"
            @input="desk.failure = null"
          />
          <JobPreview v-else :value="generating ? desk.stream : desk.draft" :streaming="generating" />
        </div>
        <template v-if="desk.tab === 'plan'">
          <div v-if="desk.failure" role="alert" class="error">
            {{ desk.failure.message }}
            <button v-if="desk.failure.action === 'save'" class="link" @click="save(desk)">
              重试保存
            </button>
            <button v-if="desk.failure.action === 'verify'" class="link" @click="verify(desk)">
              重新读取
            </button>
          </div>
          <div class="summary" role="status">
            <span v-if="generating">正在生成面试方案…</span>
            <span v-else-if="desk.busy === 'save'">正在保存…</span>
            <span v-else-if="desk.busy === 'verify'">正在核对保存结果…</span>
            <span v-else-if="changed" class="dirty">未保存</span>
            <span v-else-if="desk.plan" class="saved">
              <Check :size="15" /> 已保存 · {{ desk.plan.question_count }} 道题 · {{ updated }}
            </span>
            <span>{{ desk.note }}</span>
          </div>
          <footer v-if="(desk.draft || editing) && !generating" class="tools">
            <template v-if="editing">
              <button class="btn" :disabled="locked" @click="cancelEdit">取消编辑</button>
              <button
                class="btn primary"
                :disabled="locked || !desk.draft.trim() || !changed"
                @click="save(desk)"
              >
                <Save :size="16" /> 保存修改
              </button>
            </template>
            <template v-else>
              <button class="link" :disabled="locked" @click="copy"><Copy :size="15" /> 复制</button>
              <details ref="menu" class="export">
                <summary><Download :size="15" /> 下载</summary>
                <div class="card">
                  <button @click="download('txt')">纯文本 (.txt)</button>
                  <button @click="download('md')">Markdown (.md)</button>
                </div>
              </details>
              <button
                v-if="desk.plan && !changed"
                class="link remove"
                :disabled="locked"
                @click="remove"
              >
                <Trash2 :size="15" /> 删除方案
              </button>
              <button class="btn" :disabled="locked" @click="edit">
                <PencilLine :size="16" /> 编辑方案
              </button>
              <button
                v-if="changed && desk.failure?.action !== 'save'"
                class="btn primary"
                :disabled="locked"
                @click="save(desk)"
              >
                <Save :size="16" /> 保存方案
              </button>
            </template>
          </footer>
        </template>
        <footer v-else class="hint">根据这份简历与岗位描述生成至少 15 道面试题，完成后自动保存。</footer>
      </template>
    </section>
  </div>
</template>

<style scoped>
header,
footer,
nav,
.person,
.heading a,
.summary {
  display: flex;
  align-items: center;
  gap: 12px;
}
header,
footer,
.summary {
  justify-content: space-between;
}
h1 {
  font-size: 24px;
}
h2,
button,
.mark,
.saved,
.export summary {
  display: flex;
  align-items: center;
  gap: 7px;
}
h2 {
  font-size: 16px;
}
h3 {
  font-size: 15px;
}
small,
.summary,
.hint,
aside button,
.export summary {
  font-size: 13px;
  font-weight: 400;
  color: var(--muted);
}
button:not(:disabled):not(.btn):hover,
.link,
h2 svg,
.empty svg,
summary:hover {
  color: var(--primary);
}
summary {
  cursor: pointer;
}
.layout {
  margin-top: 20px;
  display: grid;
  grid-template-columns: minmax(280px, 29%) minmax(0, 1fr);
  gap: 20px;
}
aside {
  padding: 20px 14px;
  align-self: start;
}
aside header,
form {
  margin: 0 6px 16px;
}
aside header button,
.pager button {
  padding: 6px;
}
form {
  position: relative;
}
form input {
  padding: 8px 34px 8px 12px;
}
form button {
  position: absolute;
  inset: 0 2px 0 auto;
  padding: 7px;
}
.people {
  display: grid;
  gap: 3px;
}
.person {
  width: 100%;
  min-width: 0;
  text-align: left;
  border-radius: 9px;
  border: 1px solid transparent;
  padding: 12px 11px;
}
.person:hover {
  background: var(--bg);
}
.person[aria-pressed='true'] {
  background: #f4f4ff;
  border-color: #d5d3ff;
}
.initial {
  color: #525e78;
  font-size: 15px;
  font-weight: 600;
  background: #edf1f7;
  flex: none;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  display: grid;
  place-items: center;
}
.person[aria-pressed='true'] .initial {
  background: var(--primary);
  color: white;
}
.identity {
  min-width: 0;
  flex: 1;
}
.identity strong {
  color: var(--text);
  font-size: 15px;
}
.identity > * {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mark {
  font-size: 13px;
  color: #117a65;
  font-weight: 550;
  white-space: nowrap;
  background: #e9f8f3;
  border-radius: 6px;
  padding: 3px 8px;
}
.pager {
  margin-top: 14px;
  border-top: 1px solid var(--line);
  padding: 12px 6px 0;
}
.document {
  display: flex;
  flex-direction: column;
  min-height: clamp(560px, 75vh, 860px);
}
.profile {
  padding: 22px 24px 16px;
  overflow-wrap: anywhere;
  flex-wrap: wrap;
}
.plan-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.profile h2 {
  font-size: 20px;
  flex-wrap: wrap;
  gap: 12px;
}
.profile p {
  color: var(--muted);
  margin-top: 4px;
}
nav {
  gap: 28px;
  padding: 0 24px;
  border-bottom: 1px solid var(--line);
}
nav button {
  padding: 12px 0;
  color: var(--muted);
  font-weight: 550;
  border-bottom: 3px solid transparent;
}
nav button[aria-pressed='true'] {
  color: var(--primary);
  border-color: currentColor;
}
.empty {
  flex: 1;
  display: grid;
  place-content: center;
  justify-items: center;
  text-align: center;
  color: var(--muted);
  gap: 10px;
  padding: 28px 14px;
}
.empty h2 {
  color: var(--text);
}
.empty .btn {
  margin-top: 8px;
}
.canvas {
  flex: 1;
  min-height: 310px;
  position: relative;
}
.scores,
textarea {
  position: absolute;
  inset: 0;
  overflow: auto;
  padding: 22px 24px;
  line-height: 1.8;
  overflow-wrap: anywhere;
}
textarea {
  height: 100%;
  resize: none;
  border-radius: 0;
  font-size: 15px;
}
.scores p {
  white-space: pre-wrap;
  color: var(--muted);
}
.metric {
  margin: 16px 0;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.metric b {
  color: var(--primary);
  white-space: nowrap;
}
.metric p,
.scores details p {
  margin-top: 6px;
}
.summary {
  flex-wrap: wrap;
  padding: 12px 24px;
  gap: 4px;
}
.saved {
  color: #0c7c60;
}
.dirty {
  color: #975300;
}
.error {
  margin: 10px 12px;
}
.error button {
  display: inline;
  margin-left: 8px;
}
.tools,
.hint {
  padding: 16px 24px;
  border-top: 1px solid var(--line);
}
.tools {
  gap: 18px;
  flex-wrap: wrap;
  justify-content: end;
}
.tools .link {
  color: var(--muted);
  font-size: 13px;
}
.tools .remove {
  color: #b52a43;
}
.tools .btn:first-of-type,
.tools :not(.btn) + .btn {
  margin-left: auto;
}
.export {
  position: relative;
}
.export summary {
  list-style: none;
}
.export .card {
  z-index: 1;
  position: absolute;
  bottom: calc(100% + 8px);
  left: -24px;
  padding: 5px;
  box-shadow: 0 8px 26px #1d31501c;
}
.export button {
  border-radius: 6px;
  padding: 8px 12px;
  width: 100%;
  white-space: nowrap;
}
.export button:hover {
  background: var(--bg);
}
@container workspace (max-width: 810px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 14px;
  }
  aside {
    padding: 12px;
  }
  aside header,
  form {
    margin: 0 3px 10px;
  }
  .people {
    display: flex;
    overflow-x: auto;
    gap: 8px;
  }
  .person {
    flex: 0 0 min(240px, 90%);
    padding: 8px;
    gap: 8px;
  }
  .document {
    min-height: 565px;
  }
  .pager {
    margin: 4px 0 0;
    padding: 4px 0 0;
  }
}
@media (max-width: 540px) {
  h1 {
    font-size: 21px;
  }
  .profile {
    align-items: start;
    flex-wrap: wrap;
    padding: 16px;
  }
  .profile h2 {
    font-size: 18px;
  }
  nav,
  .summary,
  .hint,
  .tools,
  .scores {
    padding-inline: 16px;
  }
  .tools {
    gap: 13px;
    justify-content: start;
  }
  .tools :not(.btn) + .btn {
    margin: 0;
  }
  nav {
    gap: 0;
    justify-content: space-between;
  }
  nav button {
    gap: 4px;
    font-size: 13px;
  }
  .tools svg {
    display: none;
  }
}
</style>
