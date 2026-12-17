<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import {
  ArrowRight,
  Check,
  ChevronRight,
  ClipboardList,
  Copy,
  Eye,
  FileText,
  ListChecks,
  LoaderCircle,
  PencilLine,
  Save,
  ScanText,
  Sparkles,
} from 'lucide-vue-next'
import { api, ApiError, type Criteria, type Job, type Stats } from '../api'
import { onIntentPrefill } from '../utils/intent'
import JobPreview from './JobPreview.vue'

const route = useRoute()
const router = useRouter()
const fields = [
  ['title', '岗位名称', '如 数据分析师'],
  ['location', '工作地点', '如 上海'],
  ['salary', '薪资范围', '如 20K-30K'],
  ['experience', '工作经验', '如 3 年以上'],
  ['education', '学历要求', '如 本科'],
] as const
const example = '上海招聘数据分析师，月薪20K-30K，3年经验，本科，熟悉 SQL 与 Python。'
type Tab = 'jd' | 'criteria'
type Action = 'load' | 'parse' | 'generate' | 'save' | 'verify'
type Failure = { action: Action; message: string; stats?: Stats; uncertain?: boolean }

// 每个路由一份独立草稿。异步请求只更新发起时的页面，切换岗位后丢弃迟到的结果。
function newPage() {
  return {
    job: null as Job | null,
    criteria: null as Criteria | null,
    form: { title: '', location: '', salary: '', experience: '', education: '' },
    requirement: '',
    extra: '',
    emptyFields: [] as string[],
    tab: 'jd' as Tab,
    jd: '',
    generatedTitle: '',
    standard: '',
    stream: '',
    stats: undefined as Stats | undefined,
    busy: null as Action | null,
    failure: null as Failure | null,
    attempts: {} as Partial<Record<Tab, { body: string; key: string }>>,
    preview: false,
    copied: false,
  }
}
const page = ref(newPage())
type Page = typeof page.value
const scoring = computed(() => page.value.tab === 'criteria')
const label = computed(() => (scoring.value ? '评分标准' : 'JD'))
const jdChanged = computed(() => {
  const { job, form, jd } = page.value
  return jd !== (job?.content ?? '') || fields.some(([key]) => form[key] !== (job?.[key] ?? ''))
})
const criteriaChanged = computed(() => page.value.standard !== (page.value.criteria?.content ?? ''))
const changed = computed(() => (scoring.value ? criteriaChanged.value : jdChanged.value))
const verifying = computed(() => page.value.failure?.action === 'verify')
const locked = computed(() => !!page.value.busy || verifying.value || page.value.failure?.uncertain)
const generating = computed(() => page.value.busy === 'generate')
const content = computed({
  get: () => (scoring.value ? page.value.standard : page.value.jd),
  set: (value: string) => {
    const p = page.value
    if (scoring.value) {
      p.standard = value
      p.stats = undefined
    } else p.jd = value
    p.copied = false
    p.failure = null
  },
})
const validDraft = computed(
  () => !!(changed.value && content.value.trim() && page.value.form.title.trim()),
)
const stats = computed(() => page.value.stats)

function switchTab(tab: Tab) {
  const p = page.value
  if (tab === p.tab) return
  p.tab = tab
  p.preview = !!content.value
  p.failure = null
  p.copied = false
}

function assignJob(p: Page, job: Job) {
  p.job = job
  p.jd = job.content
  for (const [key] of fields) p.form[key] = job[key] ?? ''
}

function assignCriteria(p: Page, criteria: Criteria) {
  p.criteria = criteria
  p.standard = criteria.content
  p.stats = criteria.stats
}

function reason(error: unknown) {
  return error instanceof ApiError ? error.message : '请检查网络后重试'
}

let controller = new AbortController()
async function openJob() {
  controller.abort()
  controller = new AbortController()
  page.value = newPage()
  const p = page.value
  const id = route.params.id
  if (typeof id !== 'string' || !id) {
    if (typeof route.query.q === 'string') p.requirement = route.query.q
    return
  }
  p.busy = 'load'
  try {
    const requested = route.query.tab === 'criteria' && route.query.criteria
    const [job, criteria] = await Promise.all([
      api.getJob(id),
      typeof requested === 'string' && requested ? api.getCriteriaById(requested) : api.getCriteria(id),
    ])
    if (criteria && criteria.job_description_id !== job.id)
      throw new ApiError('READ_MISMATCH', '评分标准与所选岗位不匹配')
    assignJob(p, job)
    if (criteria) assignCriteria(p, criteria)
    if (route.query.tab === 'criteria') p.tab = 'criteria'
    p.preview = true
  } catch (error) {
    p.failure = { action: 'load', message: '岗位详情读取失败，' + reason(error) }
  } finally {
    p.busy = null
  }
}
watch(
  () => route.params.id,
  (id) => {
    // 首次保存后仅替换地址，保留原始需求和待回读状态。
    if (!id || id !== page.value.job?.id) void openJob()
  },
  { immediate: true },
)
if (!route.params.id) onIntentPrefill(router, ({ q }) => (page.value.requirement = q))
onBeforeUnmount(() => controller.abort())
function canLeave() {
  return (
    !(jdChanged.value || criteriaChanged.value) || window.confirm('修改尚未保存，确定离开岗位编辑页吗？')
  )
}
onBeforeRouteLeave((to) => to.path === '/login' || canLeave())
onBeforeRouteUpdate((to) => to.params.id === page.value.job?.id || canLeave())

async function parse() {
  const p = page.value
  p.busy = 'parse'
  p.failure = null
  try {
    const data = await api.parse(p.requirement.trim())
    for (const [key] of fields) p.form[key] = data[key === 'title' ? 'job_title' : key]
    p.emptyFields = data.empty_fields.map((key) => (key === 'job_title' ? 'title' : key))
  } catch (error) {
    p.failure = { action: 'parse', message: '生成失败，需求未回填。' + reason(error) }
  } finally {
    p.busy = null
  }
}

function requirements(p: Page) {
  const lines = fields
    .filter(([k]) => p.form[k].trim())
    .map(([k, name]) => (k === 'title' ? '职位' : name) + '：' + p.form[k].trim())
  const text = p.requirement.trim()
  if (!lines.length) return text
  if (text) lines.push('其他要求：' + text)
  return lines.join('\n')
}

async function generate() {
  const p = page.value
  const text = requirements(p)
  if (locked.value || (!scoring.value && !text)) return
  if (!scoring.value && text.length > 10000) {
    p.failure = { action: 'generate', message: '岗位信息与需求合计超过 10,000 字，请精简后重试。' }
    return
  }
  const savedContent = scoring.value ? p.criteria?.content : p.job?.content
  if (
    content.value &&
    content.value !== savedContent &&
    !window.confirm('重新生成将覆盖未保存的正文，继续吗？')
  )
    return
  const { signal } = controller
  p.busy = 'generate'
  p.failure = null
  p.stream = ''
  const onText = (delta: string) => {
    p.stream += delta
  }
  try {
    const result = scoring.value
      ? await api.generateCriteria(p.jd, p.extra.trim(), onText, signal)
      : await api.generateJD(text, onText, signal)
    // 只有完整的成功终态才替换编辑内容。断流或校验失败时保留上次正文。
    if (!result.response.trim()) throw new ApiError('EMPTY_CONTENT', '未收到正文')
    if (result.response.length > 50000) throw new ApiError('TOO_LONG', '正文超过 50,000 字，请精简要求')
    if (p.tab === 'jd') {
      p.jd = result.response
      p.generatedTitle = p.form.title.trim()
    } else {
      p.standard = result.response
      p.stats = result.stats
    }
    p.copied = false
    p.preview = true
  } catch (error) {
    const code = error instanceof ApiError ? error.code : ''
    const message =
      code === 'STREAM_INTERRUPTED'
        ? '连接中断，未收到完整正文。'
        : code === 'EMPTY_CONTENT'
          ? '未收到正文，请重新生成。'
          : '生成失败，' + reason(error)
    p.failure = {
      action: 'generate',
      message,
      stats: error instanceof ApiError ? error.details : undefined,
    }
  } finally {
    p.busy = null
    p.stream = ''
  }
}

// 同一份草稿失败重试时复用幂等键。正文或表单修改后视为新的保存请求。
function submissionKey(p: Page, body: string) {
  const last = p.attempts[p.tab]
  if (last?.body === body) return last.key
  const key = crypto.randomUUID()
  p.attempts[p.tab] = { body, key }
  return key
}

async function save() {
  const p = page.value
  if (p.busy || !validDraft.value) return
  const { signal } = controller
  p.busy = 'save'
  p.failure = null
  try {
    if (p.tab === 'jd') {
      const data = { ...p.form, content: p.jd }
      const job = await api.saveJob(data, submissionKey(p, JSON.stringify(data)), p.job?.id)
      const isNew = !p.job
      assignJob(p, job)
      if (isNew && !signal.aborted) await router.replace('/recruitment/jd/' + job.id)
    } else if (p.job) {
      assignCriteria(p, await api.saveCriteria(p.job.id, p.standard, submissionKey(p, p.standard)))
      if (route.query.criteria && !signal.aborted)
        await router.replace({ path: route.path, query: { tab: 'criteria' } })
    }
    delete p.attempts[p.tab]
    if (!signal.aborted) await readBack(p)
  } catch (error) {
    // 请求可能已提交。先用同一键确认，避免用户修改后以新键重复建档。
    const uncertain =
      error instanceof ApiError && ['NETWORK_ERROR', 'INVALID_RESPONSE'].includes(error.code)
    p.failure = {
      action: 'save',
      uncertain,
      message: uncertain
        ? '未收到保存结果，请用原请求重试确认。'
        : (p.tab === 'jd' ? 'JD 未保存。' : 'JD 已保存，评分标准未保存。') + reason(error),
      stats: error instanceof ApiError ? error.details : undefined,
    }
  } finally {
    p.busy = null
  }
}

async function readBack(p: Page) {
  if (!p.job) return
  p.busy = 'verify'
  p.failure = null
  try {
    if (p.tab === 'jd') {
      const result = await api.getJob(p.job.id)
      if (result.id !== p.job.id || result.content !== p.jd) {
        throw new ApiError('READ_MISMATCH', '返回的 JD 与本次保存不一致，请刷新页面核对')
      }
      assignJob(p, result)
    } else {
      const criteria = await api.getCriteria(p.job.id)
      if (!criteria) throw new ApiError('NOT_FOUND', '未查到评分标准')
      if (criteria.id !== p.criteria?.id || criteria.job_description_id !== p.job.id) {
        throw new ApiError('READ_MISMATCH', '当前版本与本次保存不一致，请刷新页面核对')
      }
      assignCriteria(p, criteria)
    }
    p.preview = true
  } catch (error) {
    p.failure = { action: 'verify', message: '保存成功但回读失败，保存结果待确认。' + reason(error) }
  } finally {
    p.busy = null
  }
}

async function copyBody() {
  const p = page.value
  try {
    await navigator.clipboard.writeText(content.value)
    p.copied = true
  } catch {
    p.preview = false
    await nextTick()
    if (page.value === p) document.querySelector<HTMLTextAreaElement>('#body')?.select()
  }
}
</script>

<template>
  <div class="editor">
    <header class="heading">
      <RouterLink to="/recruitment">岗位列表</RouterLink>
      <ChevronRight :size="16" />
      <h1>{{ page.job?.title || (route.params.id ? '岗位详情' : '新建岗位') }}</h1>
      <template v-if="page.job">
        <span class="tag">{{
          { draft: '草稿', published: '已发布', archived: '已归档' }[page.job.status]
        }}</span>
        <small :title="page.job.id">ID {{ page.job.id.slice(0, 8) }}</small>
      </template>
    </header>
    <div v-if="page.busy === 'load'" class="loading card" role="status">正在读取岗位…</div>
    <div v-else-if="page.failure?.action === 'load'" role="alert" class="notice">
      {{ page.failure.message }}
      <button class="link" @click="openJob">重新读取</button>
    </div>
    <div v-else class="workspace">
      <section class="card requirements" :class="{ scoring }">
        <header class="row">
          <h2><ClipboardList :size="18" />岗位需求</h2>
          <button class="link" :disabled="locked || scoring" @click="page.requirement = example">
            填入示例
          </button>
        </header>
        <fieldset :disabled="locked || scoring">
          <textarea
            id="requirement"
            v-model="page.requirement"
            aria-label="岗位需求"
            rows="4"
            maxlength="10000"
            placeholder="描述希望招聘的人选，可补充工作性质、岗位职责、技能要求与福利待遇。"
          />
          <div class="row parse">
            <small>可直接填写下方信息</small>
            <button class="btn" :disabled="!page.requirement.trim()" @click="parse">
              <LoaderCircle v-if="page.busy === 'parse'" class="spin" :size="16" />
              <ScanText v-else :size="16" />
              {{ page.busy === 'parse' ? '解析中…' : '解析需求' }}
            </button>
          </div>
          <div v-if="page.failure?.action === 'parse'" role="alert" class="notice">
            {{ page.failure.message }}
            <button class="link" :disabled="!page.requirement.trim()" @click="parse">重试</button>
          </div>
          <div class="fields">
            <label v-for="[key, name, hint] in fields" :key="key" :for="key">
              {{ name }}<span v-if="key === 'title'" class="required"> *</span>
              <input
                :id="key"
                v-model="page.form[key]"
                maxlength="200"
                :required="key === 'title'"
                :placeholder="hint"
                :aria-invalid="page.emptyFields.includes(key) && !page.form[key].trim()"
              />
            </label>
          </div>
          <small
            v-if="fields.some(([k]) => page.emptyFields.includes(k) && !page.form[k].trim())"
            class="missing"
            role="status"
            >高亮字段未识别，请按需补充。</small
          >
        </fieldset>
      </section>

      <section class="card document">
        <header class="row tools">
          <nav aria-label="编辑内容">
            <button :aria-pressed="!scoring" :disabled="locked" @click="switchTab('jd')">
              <FileText :size="17" />职位描述
            </button>
            <button
              :aria-pressed="scoring"
              :disabled="locked || !page.job || jdChanged"
              :title="!page.job || jdChanged ? '请先保存 JD' : '查看或编辑评分标准'"
              @click="switchTab('criteria')"
            >
              <ListChecks :size="18" />评分标准
            </button>
          </nav>
          <div class="actions">
            <button class="link" :disabled="locked || !content" @click="page.preview = !page.preview">
              <PencilLine v-if="page.preview" :size="16" /><Eye v-else :size="16" />
              {{ page.preview ? '编辑' : '预览' }}
            </button>
            <button
              class="link"
              :disabled="locked || !content"
              aria-label="复制正文"
              :title="page.copied ? '已复制' : '复制正文'"
              @click="copyBody"
            >
              <Check v-if="page.copied" :size="16" /><Copy v-else :size="16" />
              {{ page.copied ? '已复制' : '复制' }}
            </button>
          </div>
        </header>
        <div v-if="scoring" class="extra">
          <label for="extra">附加要求 <small>（选填）</small></label>
          <textarea
            id="extra"
            v-model="page.extra"
            rows="2"
            maxlength="2000"
            :disabled="locked"
            placeholder="默认权重为技能 40%、经验 30%、教育 15%、项目 15%。可补充重点考察内容。"
          />
        </div>
        <div class="canvas">
          <JobPreview
            v-if="generating || page.preview"
            :value="generating ? page.stream : content"
            :streaming="generating"
          />
          <template v-else>
            <textarea
              id="body"
              v-model="content"
              :aria-label="label + ' 正文'"
              :disabled="locked"
              maxlength="50000"
              rows="10"
            />
            <div v-if="!content" class="guide">
              <span>
                <ListChecks v-if="scoring" :size="34" /><FileText v-else :size="32" />
                <Sparkles :size="19" />
              </span>
              <strong>{{ scoring ? '为这个岗位制定评分标准' : '撰写职位描述' }}</strong>
              <p>
                {{
                  scoring
                    ? '根据已保存的 JD 生成，或点击此处输入。'
                    : '填写岗位需求后生成 JD，或点击此处直接输入。'
                }}
              </p>
            </div>
          </template>
        </div>
        <div
          v-if="
            !scoring &&
            !page.failure &&
            !locked &&
            jdChanged &&
            page.generatedTitle &&
            !page.jd.includes(page.generatedTitle)
          "
          class="notice"
          role="status"
        >
          生成正文中未找到「{{ page.generatedTitle }}」。请检查是否收到模型追问，编辑确认后再保存。
        </div>
        <div v-if="page.failure && page.failure.action !== 'parse'" role="alert" class="notice">
          <span>
            {{ page.failure.message }}
            <template v-if="page.failure.stats?.detected_dimensions != null">
              总分 {{ page.failure.stats.detected_total ?? '未识别' }}，{{
                page.failure.stats.detected_dimensions
              }}
              个维度
            </template>
          </span>
          <button v-if="verifying" class="link" @click="readBack(page)">重新读取</button>
          <button
            v-else-if="page.failure.action === 'save'"
            class="link"
            :disabled="!validDraft"
            @click="save"
          >
            重试保存
          </button>
          <button v-else class="link" :disabled="!scoring && !requirements(page)" @click="generate">
            重试
          </button>
        </div>
        <div class="summary row" role="status">
          <span v-if="generating">正在生成{{ label }}…</span>
          <span v-else-if="page.busy === 'verify'">正在确认保存结果…</span>
          <span v-else-if="verifying">等待重新读取</span>
          <span v-else-if="page.failure?.uncertain">保存结果待确认</span>
          <span v-else-if="content && !page.form.title.trim()" class="dirty">请先填写岗位名称</span>
          <span v-else-if="changed" class="dirty">未保存</span>
          <span v-else-if="scoring && page.criteria && page.criteria.status !== 'active'" class="dirty">
            历史版本 · v{{ page.criteria.version }}，修改保存后会启用新版本
          </span>
          <span v-else-if="scoring && page.criteria" class="saved">
            <Check :size="15" />已启用 · v{{ page.criteria.version }}
          </span>
          <span v-else-if="!scoring && page.job" class="saved"><Check :size="15" />JD 已保存</span>
          <span v-else>{{
            scoring ? '需总分 100 分，至少 4 个带权重维度' : '保存 JD 后可制定评分标准'
          }}</span>
          <span v-if="scoring && stats?.detected_dimensions != null && !page.failure && !generating">
            总分 {{ stats.detected_total }} · {{ stats.detected_dimensions }} 个维度
          </span>
          <span>{{ (generating ? page.stream : content).length }} 字</span>
        </div>
        <footer class="row">
          <button
            class="btn"
            :class="{ primary: !content }"
            :disabled="locked || (!scoring && !requirements(page))"
            @click="generate"
          >
            <LoaderCircle v-if="generating" :size="16" class="spin" /><Sparkles v-else :size="16" />
            {{ scoring ? '生成评分标准' : '生成 JD' }}
          </button>
          <button
            v-if="!scoring && page.job && !jdChanged && !verifying && !page.busy"
            class="btn primary"
            @click="switchTab('criteria')"
          >
            {{ page.criteria ? '查看评分标准' : '制定评分标准' }}<ArrowRight :size="16" />
          </button>
          <button
            v-else
            class="btn primary"
            :disabled="locked || !validDraft"
            :title="!page.form.title.trim() ? '请先填写岗位名称' : undefined"
            @click="save"
          >
            <LoaderCircle v-if="page.busy === 'save'" :size="16" class="spin" /><Save
              v-else
              :size="16"
            />
            {{ scoring ? '保存评分标准' : '保存 JD' }}
          </button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.heading,
.row,
h2,
nav,
.actions,
.link,
nav button,
.saved {
  display: flex;
  align-items: center;
  gap: 8px;
}
.heading {
  color: var(--muted);
  margin-bottom: 22px;
  gap: 12px;
}
.heading a {
  color: inherit;
  text-decoration: none;
  white-space: nowrap;
}
.heading a:hover {
  color: var(--primary);
}
h1,
h2 {
  color: var(--text);
  margin: 0;
  font-weight: 650;
}
h1 {
  font-size: 23px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
h2 {
  font-size: 16px;
}
h2 svg {
  color: var(--primary);
}
.tag {
  padding: 3px 9px;
  background: #e9edfa;
  border-radius: 6px;
  font-size: 12px;
  white-space: nowrap;
}
.heading small {
  margin-left: auto;
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.workspace {
  display: grid;
  grid-template-columns: minmax(326px, 36%) minmax(0, 1fr);
  gap: 20px;
}
.row {
  justify-content: space-between;
}
.requirements,
.loading {
  padding: 22px;
}
small,
.summary {
  font-size: 13px;
  color: var(--muted);
  font-weight: 400;
}
button.link,
nav button {
  border: none;
  padding: 4px 0;
  background: transparent;
  font-weight: 500;
}
.link {
  color: var(--primary);
  white-space: nowrap;
  font-size: 13px;
  gap: 6px;
}
.link:not(:disabled):hover {
  text-decoration: underline;
}
fieldset {
  border: 0;
  min-width: 0;
  padding: 0;
  margin: 18px 0 0;
}
textarea,
input {
  display: block;
  width: 100%;
}
textarea {
  resize: vertical;
  line-height: 1.7;
}
.parse {
  margin: 12px 0 20px;
}
.parse .btn {
  background: #f4f5ff;
  color: var(--primary);
  border-color: #dadcfe;
}
.parse .btn:not(:disabled):hover {
  background: #eaeaff;
}
.fields {
  border-top: 1px solid var(--line);
  padding-top: 20px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px 14px;
}
label {
  font-weight: 500;
  font-size: 14px;
}
.fields label:first-child {
  grid-column: 1/-1;
}
.fields input,
.extra textarea {
  margin-top: 7px;
}
.required {
  color: #cc4343;
}
.fields [aria-invalid='true'] {
  background: #fffaf1;
  border-color: #db9529;
}
.missing {
  display: block;
  margin-top: 12px;
  color: #9b5a05;
}
.notice {
  background: #fff4f2;
  color: #ac3229;
  border-radius: 8px;
  font-size: 13px;
  padding: 12px 14px;
  margin-bottom: 16px;
  line-height: 1.55;
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}
.document {
  display: flex;
  flex-direction: column;
  min-height: clamp(540px, 72vh, 810px);
}
.tools {
  padding: 0 22px;
  border-bottom: 1px solid var(--line);
}
nav {
  gap: 24px;
}
nav button {
  gap: 6px;
  color: var(--muted);
  font-size: 15px;
  padding: 19px 0 16px;
  border-bottom: 3px solid transparent;
}
nav [aria-pressed='true'] {
  color: var(--primary);
  border-bottom-color: var(--primary);
  font-weight: 600;
}
.actions {
  gap: 18px;
}
.actions .link {
  color: var(--muted);
}
.actions .link:not(:disabled):hover,
nav button:not(:disabled):hover {
  color: var(--primary);
}
.extra {
  padding: 16px 22px;
  border-bottom: 1px solid var(--line);
}
.canvas {
  position: relative;
  flex: 1;
  min-height: 250px;
}
#body {
  position: absolute;
  inset: 0;
  height: 100%;
  padding: 22px 26px;
  border-color: transparent;
  border-radius: 0;
  resize: none;
  line-height: 1.85;
  font-size: 15px;
}
#body:focus {
  outline: 2px solid #c4c6fc;
  outline-offset: -2px;
  box-shadow: none;
}
#body:focus + .guide {
  display: none;
}
.guide {
  position: absolute;
  inset: 0;
  pointer-events: none;
  text-align: center;
  padding: 16px;
  display: grid;
  place-content: center;
  justify-items: center;
}
.guide > span {
  display: grid;
  place-items: center;
  position: relative;
  width: 66px;
  height: 66px;
  border-radius: 20px;
  background: #f0f1ff;
  color: #7069df;
  margin-bottom: 20px;
}
.guide svg:last-child {
  position: absolute;
  top: -5px;
  right: -5px;
  color: #a99af8;
}
.guide strong {
  font-size: 16px;
  font-weight: 600;
}
.guide p {
  color: var(--muted);
  line-height: 1.6;
  margin: 6px 0;
}
.document .notice {
  margin: 0 22px 12px;
}
.summary {
  margin: 12px 22px 16px;
  flex-wrap: wrap;
}
.saved {
  color: #0d8061;
  gap: 4px;
}
.dirty {
  color: #995508;
}
footer {
  border-top: 1px solid var(--line);
  padding: 16px 22px;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@container workspace (max-width: 820px) {
  .workspace {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
  .requirements.scoring {
    display: none;
  }
  .document {
    min-height: 520px;
  }
}
@media (max-width: 540px) {
  .heading {
    gap: 6px;
    margin-bottom: 16px;
  }
  .heading small {
    display: none;
  }
  h1 {
    font-size: 19px;
  }
  .requirements {
    padding: 16px;
  }
  .tools {
    padding: 0 14px;
    flex-wrap: wrap;
  }
  .actions,
  nav {
    gap: 12px;
  }
  nav button {
    font-size: 14px;
  }
  nav button svg,
  footer button svg {
    display: none;
  }
  .summary {
    margin: 12px 14px;
  }
  footer {
    padding: 14px;
  }
  footer .btn {
    font-size: 13px;
    padding: 8px 10px;
  }
}
</style>
