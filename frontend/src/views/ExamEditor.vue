<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import {
  ChevronLeft,
  ClipboardList,
  Clock3,
  Eye,
  FilePenLine,
  Save,
  Sparkles,
  Square,
} from 'lucide-vue-next'
import { ApiError } from '../api'
import {
  examApi,
  labels,
  type ExamConfig,
  type ExamQuestion,
  type PaperInput,
  type QuestionType,
} from '../api/exams'
import { onIntentPrefill } from '../utils/intent'
import ExamMaterials from './ExamMaterials.vue'
import ExamQuestions from './ExamQuestions.vue'
import ExamShareLink from './ExamShareLink.vue'

const route = useRoute()
const router = useRouter()
const kinds = Object.keys(labels) as QuestionType[]
type Action = 'load' | 'parse' | 'generate' | 'save'

function blank() {
  return {
    title: '',
    subject: '',
    shareToken: '',
    requirement: '',
    extra: '',
    documents: [] as string[],
    types: ['single_choice', 'multiple_choice', 'true_false', 'short_answer'] as QuestionType[],
    count: 4 as number | '',
    total: 100 as number | '',
    custom: false,
    counts: {} as Partial<Record<QuestionType, number>>,
    questions: [] as ExamQuestion[],
    editing: false,
    parsed: false,
    summary: '',
    stream: '',
    action: null as Action | null,
    failure: null as { action: Action; message: string } | null,
    original: '',
    attempt: { key: '', body: '' },
  }
}
const page = ref(blank())
const id = computed(() => String(route.params.id ?? ''))
const busy = computed(() => !!page.value.action)
const totalPoints = computed(() =>
  Number(page.value.questions.reduce((sum, q) => sum + Number(q.score), 0).toFixed(8)),
)
const countsTotal = computed(() =>
  page.value.types.reduce((sum, t) => sum + (page.value.counts[t] || 0), 0),
)
const num = computed(() => (page.value.custom ? countsTotal.value : Number(page.value.count)))
const validCount = computed(
  () =>
    Number.isInteger(num.value) && num.value >= Math.max(1, page.value.types.length) && num.value <= 100,
)
const validTotal = computed(() => {
  const total = Number(page.value.total)
  return Number.isInteger(total) && total >= Math.max(1, num.value) && total <= 10000
})
const configIssue = computed(() => {
  const p = page.value
  if (!p.types.length) return '请至少选择一种题型'
  if (p.custom && p.types.some((t) => !Number.isInteger(p.counts[t]) || Number(p.counts[t]) < 1))
    return '各题型数量须为正整数'
  if (!validCount.value) return '总题数须为 1 到 100 的整数，每种题型至少 1 题'
  if (!validTotal.value) return '目标总分须为整数，每题至少 1 分，总分最多 10000 分'
  return ''
})
const config = computed<ExamConfig>(() => {
  const p = page.value
  return {
    question_types: [...p.types],
    question_count: num.value,
    total_score: Number(p.total),
    ...(p.custom ? { question_counts: Object.fromEntries(p.types.map((t) => [t, p.counts[t]])) } : {}),
    document_ids: [...p.documents],
    extra: p.extra.trim(),
  }
})
// 只提交可编辑字段，忽略回读时的题目标识、分数合计等服务端数据。
const body = computed<PaperInput>(() => ({
  title: page.value.title.trim(),
  subject: page.value.subject.trim(),
  config: config.value,
  questions: page.value.questions.map(
    ({ question_type, question_text, options, correct_answer, score, explanation }) => ({
      question_type,
      question_text: question_text.trim(),
      options: options.map((s) => s.trim()),
      correct_answer: correct_answer.trim(),
      score: Number(score),
      explanation: explanation.trim(),
    }),
  ),
}))
const changed = computed(
  () => !!page.value.original && page.value.original !== JSON.stringify(body.value),
)
let controller: AbortController | undefined

function resetCounts() {
  const p = page.value
  if (!p.custom) {
    p.count = countsTotal.value || ''
    return
  }
  const total = Math.max(p.types.length, Number(p.count))
  p.counts = Object.fromEntries(
    p.types.map((t, i) => [t, Math.floor(total / p.types.length) + Number(i < total % p.types.length)]),
  )
}

function fail(action: Action, e: unknown) {
  const msg = e instanceof ApiError ? e.message : '请求失败，请稍后重试'
  page.value.failure = {
    action,
    message:
      (action === 'parse' || action === 'generate') && !msg.includes('生成失败')
        ? '生成失败。' + msg
        : msg,
  }
}

async function load() {
  controller?.abort()
  page.value = blank()
  const p = page.value
  if (id.value) {
    p.action = 'load'
    try {
      const paper = await examApi.paper(id.value)
      if (page.value !== p) return
      const c = paper.config
      p.title = paper.title
      p.subject = paper.subject
      p.shareToken = paper.share_token
      p.documents = [...c.document_ids]
      p.types = [...c.question_types]
      p.count = c.question_count
      p.total = c.total_score
      p.extra = c.extra
      p.custom = !!c.question_counts
      p.counts = { ...c.question_counts }
      p.questions = paper.questions.map((q) => ({ ...q, options: [...q.options] }))
    } catch (e) {
      if (page.value === p) fail('load', e)
    } finally {
      p.action = null
    }
  }
  if (page.value === p) p.original = JSON.stringify(body.value)
}
watch(id, load, { immediate: true })
if (!id.value) onIntentPrefill(router, ({ q }) => (page.value.requirement = q))

function canLeave() {
  if (page.value.action === 'save') return false
  return !(changed.value || busy.value) || confirm('离开会丢弃未保存的内容，确定离开？')
}
onBeforeRouteLeave((to) => to.path === '/login' || canLeave())
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || canLeave())
function warn(event: BeforeUnloadEvent) {
  if (changed.value || busy.value) event.preventDefault()
}
onMounted(() => window.addEventListener('beforeunload', warn))
onBeforeUnmount(() => {
  controller?.abort()
  window.removeEventListener('beforeunload', warn)
})

async function parse() {
  const p = page.value
  if (busy.value || !p.requirement.trim()) return
  p.action = 'parse'
  p.failure = null
  try {
    const data = await examApi.parse(p.requirement.trim())
    p.types = [...data.question_types]
    p.total = data.total_score ?? ''
    p.count = data.question_count ?? ''
    p.custom = false
    p.counts = {}
    p.parsed = true
  } catch (e) {
    if (page.value === p) fail('parse', e)
  } finally {
    p.action = null
  }
}

function stop() {
  controller?.abort()
}

async function generate() {
  const p = page.value
  if (busy.value || configIssue.value) return
  if (p.questions.length && !confirm('成功生成后会替换当前预览中的题目。继续生成？')) return
  p.action = 'generate'
  p.failure = null
  p.stream = ''
  controller = new AbortController()
  const { signal } = controller
  try {
    const data = await examApi.generate(
      config.value,
      (chunk) => {
        p.stream += chunk
      },
      signal,
    )
    if (signal.aborted) return
    p.questions = data.questions
    p.summary =
      '解析成功 ' +
      data.parsed_count +
      ' 题，失败 ' +
      data.failed_blocks +
      ' 块' +
      (data.material_missing ? ' · 未使用文档材料' : '')
    p.editing = false
  } catch (e) {
    if (page.value === p) {
      if (signal.aborted) p.summary = '已停止生成，原有题目未变。'
      else fail('generate', e)
    }
  } finally {
    p.stream = ''
    p.action = null
  }
}

function check() {
  if (!body.value.title || !body.value.subject) return '请填写试卷名称和考试科目'
  if (configIssue.value) return configIssue.value
  if (!body.value.questions.length || body.value.questions.length > 100)
    return '试卷须包含 1 到 100 道题'
  for (const [i, q] of body.value.questions.entries()) {
    const prefix = '第 ' + (i + 1) + ' 题'
    if (!q.question_text || !q.correct_answer) return prefix + '缺少题干或参考答案'
    if (!(q.score > 0 && q.score <= 10000)) return prefix + '分值须大于 0 且不超过 10000'
    if (q.options.some((o) => !o) || new Set(q.options).size !== q.options.length)
      return prefix + '选项不能为空或重复'
  }
}

async function save() {
  const p = page.value
  if (busy.value || !changed.value) return
  const message = check()
  if (message) {
    p.failure = { action: 'save', message }
    p.editing = true
    return
  }
  if (
    id.value &&
    !confirm(
      '保存修改将更新分享页的题目。正在答题的考生需要重新打开试卷，已提交成绩不受影响。继续保存？',
    )
  )
    return
  p.failure = null
  p.action = 'save'
  try {
    const serialized = JSON.stringify(body.value)
    if (p.attempt.body !== serialized) p.attempt = { body: serialized, key: crypto.randomUUID() }
    const result = id.value
      ? await examApi.update(id.value, body.value)
      : await examApi.create(body.value, p.attempt.key)
    if (page.value !== p) return
    p.original = serialized
    p.editing = false
    p.action = null
    if (id.value) await load()
    else await router.replace('/exams/' + result.id + '/edit')
  } catch (e) {
    if (page.value === p) fail('save', e)
  } finally {
    p.action = null
  }
}

const actions = { load, parse, generate, save }
</script>

<template>
  <header class="top">
    <div class="path">
      <RouterLink to="/exams"><ChevronLeft :size="16" />培训考试</RouterLink>
      <h1>{{ id ? '编辑试卷' : '新建试卷' }}</h1>
      <span v-if="page.shareToken" class="state">{{ changed ? '有未保存的修改' : '已保存' }}</span>
    </div>
    <div class="tools">
      <template v-if="page.shareToken">
        <RouterLink :to="{ path: '/exams/results', query: { exam_id: id } }">查看成绩</RouterLink>
        <ExamShareLink :key="page.shareToken" :token="page.shareToken" />
      </template>
      <button
        type="button"
        class="btn primary"
        @click="save"
        :disabled="busy || !page.questions.length || !changed"
      >
        <Save :size="16" />{{ page.action === 'save' ? '保存中…' : '保存试卷' }}
      </button>
    </div>
  </header>
  <div v-if="page.failure" class="error" role="alert">
    <span>{{ page.failure.message }}</span>
    <button :disabled="busy" @click="actions[page.failure.action]()">
      {{ page.failure.action === 'load' ? '重新加载' : '重试' }}
    </button>
  </div>
  <p v-if="page.action === 'load'" role="status">正在加载试卷…</p>
  <div class="layout" v-else-if="page.failure?.action !== 'load'">
    <aside class="card">
      <fieldset :disabled="busy">
        <div class="row">
          <h2>出题配置</h2>
          <button type="button" @click="parse" :disabled="!page.requirement.trim()" class="link">
            <Sparkles :size="15" />{{ page.action === 'parse' ? '正在解析…' : '解析需求' }}
          </button>
        </div>
        <textarea
          aria-label="出题需求"
          v-model="page.requirement"
          rows="2"
          maxlength="2000"
          placeholder="例如，生成 4 道题，单选、多选、判断和简答各一题，总分 100 分"
        ></textarea>
        <p v-if="page.parsed" role="status">
          {{ configIssue ? '请修正下方高亮项' : '已回填题型、总题数和目标总分' }}
        </p>
        <p v-else>可直接配置，也可输入需求后解析。</p>
        <div class="types" :class="{ invalid: !page.types.length }">
          <label v-for="kind of kinds" :key="kind" :class="{ selected: page.types.includes(kind) }">
            <input type="checkbox" :value="kind" v-model="page.types" />{{ labels[kind] }}
          </label>
        </div>
        <div class="pair">
          <label
            >总题数
            <input v-if="page.custom" type="number" :value="countsTotal" readonly aria-label="总题数" />
            <input
              v-else
              type="number"
              min="1"
              max="100"
              v-model.number="page.count"
              aria-label="总题数"
              :aria-invalid="!validCount"
            />
          </label>
          <label
            >目标总分<input
              type="number"
              min="1"
              max="10000"
              v-model.number="page.total"
              aria-label="目标总分"
              :aria-invalid="!validTotal"
          /></label>
        </div>
        <label class="manual"
          ><input type="checkbox" v-model="page.custom" @change="resetCounts" />按题型指定数量</label
        >
        <div v-if="page.custom" class="pair counts">
          <label v-for="kind in page.types" :key="kind"
            >{{ labels[kind] }}
            <input
              type="number"
              min="1"
              max="100"
              :aria-label="labels[kind] + '数量'"
              :aria-invalid="!(Number(page.counts[kind]) > 0)"
              v-model.number="page.counts[kind]"
            />
          </label>
        </div>
        <p v-if="configIssue" class="error">{{ configIssue }}</p>
        <ExamMaterials v-model="page.documents" />
        <label class="extra"
          >出题要求（选填）<textarea
            v-model="page.extra"
            maxlength="2000"
            aria-label="出题要求"
            rows="2"
            placeholder="例如，重点考核转正流程和办理期限"
          ></textarea>
        </label>
      </fieldset>
      <button v-if="page.action === 'generate'" type="button" class="btn" @click="stop">
        <Square :size="15" />停止生成
      </button>
      <button
        v-else
        type="button"
        class="btn primary"
        :disabled="busy || !!configIssue"
        @click="generate"
      >
        <Sparkles :size="16" />生成试卷
      </button>
      <p class="hint">真实模式会将需求、所选材料和出题要求发送至 Dify。生成后请核对并手动保存。</p>
    </aside>
    <section class="card">
      <fieldset :disabled="busy">
        <div class="row">
          <h2>试卷预览</h2>
          <span class="duration"><Clock3 :size="14" />60 分钟</span>
          <button type="button" class="link" @click="page.editing = !page.editing">
            <Eye v-if="page.editing" :size="15" /><FilePenLine v-else :size="15" />{{
              page.editing ? '预览题目' : '编辑题目'
            }}
          </button>
        </div>
        <div class="pair details">
          <label
            >试卷名称<input
              v-model="page.title"
              aria-label="试卷名称"
              placeholder="例如，新员工入职测验"
              maxlength="200"
          /></label>
          <label
            >考试科目<input
              v-model="page.subject"
              aria-label="考试科目"
              placeholder="例如，员工制度"
              maxlength="100"
          /></label>
        </div>
        <div v-if="page.action === 'generate'" class="stream">
          <p role="status">正在生成试卷…</p>
          <pre>{{ page.stream }}</pre>
        </div>
        <template v-else>
          <div class="summary" v-if="page.summary || page.questions.length">
            <span v-if="page.summary" role="status">{{ page.summary }}</span>
            <b>卷面 {{ page.questions.length }} 题 · {{ totalPoints }} 分</b>
          </div>
          <p v-if="page.questions.length && changed" class="hint">
            保存以当前题目和卷面分为准，修改配置不会自动更改题目。
          </p>
          <ExamQuestions
            v-if="page.questions.length || page.editing"
            :editing="page.editing"
            v-model="page.questions"
          />
          <div class="empty" v-else>
            <i><ClipboardList :size="34" /></i>
            <h3>在这里核对试题</h3>
            <p>完成配置后生成试卷，或点击「编辑题目」自行添加。</p>
          </div>
        </template>
      </fieldset>
    </section>
  </div>
</template>

<style scoped>
.top,
.path,
.tools,
.path a,
.row,
.link,
.duration,
.types label,
.manual,
.summary,
.error {
  display: flex;
  align-items: center;
  gap: 8px;
}
.top,
.row,
.summary,
div.error {
  justify-content: space-between;
}
.top,
.tools,
.path,
.summary {
  flex-wrap: wrap;
}
.top {
  margin-bottom: 18px;
}
.path a,
.duration,
p:not(.error),
.hint {
  color: var(--muted);
}
.path a {
  padding-right: 14px;
  margin-right: 6px;
  border-right: 1px solid var(--line);
  gap: 3px;
}
h1 {
  font-size: 24px;
  font-weight: 680;
}
h2 {
  font-size: 17px;
}
h3 {
  font-size: 16px;
}
.tools {
  gap: 18px;
}
.state {
  background: #e8f7f1;
  color: #05745a;
  border-radius: 6px;
  font-size: 12px;
  padding: 3px 7px;
}
div.error {
  position: sticky;
  z-index: 2;
  top: calc(var(--header-height) + 10px);
  margin-bottom: 16px;
}
.error button {
  white-space: nowrap;
  text-decoration: underline;
}
.layout {
  display: grid;
  align-items: start;
  grid-template-columns: 350px minmax(0, 1fr);
  gap: 20px;
}
.card {
  padding: 20px 22px;
  min-width: 0;
}
fieldset {
  border: none;
  margin: 0;
  padding: 0;
  min-width: 0;
}
.link {
  color: var(--primary);
  font-weight: 550;
  font-size: 13px;
  gap: 5px;
}
.row {
  margin-bottom: 12px;
}
.duration {
  margin-right: auto;
  font-size: 13px;
  gap: 5px;
}
label {
  font-size: 13px;
  font-weight: 550;
  display: block;
}
input,
textarea {
  font-size: 14px;
  padding: 8px 10px;
  font-weight: 400;
  display: block;
}
textarea {
  resize: vertical;
}
label input,
label textarea {
  margin-top: 6px;
}
input[type='checkbox'] {
  margin: 0;
  width: 14px;
  height: 14px;
  flex: none;
  accent-color: var(--primary);
}
input[readonly] {
  background: var(--bg);
}
input[aria-invalid='true'],
.types.invalid label {
  border-color: #d58439;
  background: #fff9ec;
}
p {
  font-size: 13px;
  margin-top: 7px;
}
.types,
.pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 12px;
  margin-top: 14px;
}
.types label {
  font-weight: 500;
  cursor: pointer;
  padding: 7px 10px;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--muted);
}
.types .selected {
  color: #443acb;
  background: #f6f6ff;
  border-color: #c1bfff;
}
.manual {
  margin-top: 12px;
  cursor: pointer;
  color: #475975;
  font-weight: 500;
}
.counts {
  margin-top: 7px;
}
aside section {
  border-top: 1px solid var(--line);
  margin: 16px 0;
  padding-top: 15px;
}
aside > .btn {
  margin-top: 14px;
  width: 100%;
}
.details {
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  gap: 16px;
  margin: 18px 0;
}
.summary {
  font-size: 13px;
  color: #4a42bb;
  background: #f2f2ff;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.summary b {
  margin-left: auto;
}
.hint {
  font-size: 12px;
}
section .hint {
  margin-bottom: 12px;
}
.empty {
  text-align: center;
  padding: 70px 0;
}
.empty i {
  display: inline-grid;
  place-items: center;
  color: var(--primary);
  background: #eff0ff;
  width: 68px;
  height: 68px;
  border-radius: 18px;
  margin-bottom: 16px;
}
.stream {
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
pre {
  white-space: pre-wrap;
  font: inherit;
  overflow-wrap: anywhere;
  color: var(--muted);
}
@container workspace (max-width: 860px) {
  .layout {
    grid-template-columns: 300px minmax(0, 1fr);
    gap: 14px;
  }
  .card {
    padding: 16px;
  }
  .details {
    grid-template-columns: minmax(0, 1fr);
  }
}
@container workspace (max-width: 720px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
  }
  h1 {
    font-size: 21px;
  }
  .tools {
    gap: 14px;
  }
}
</style>
