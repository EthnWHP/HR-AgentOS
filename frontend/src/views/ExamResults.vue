<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft, Download, FileCheck2, RefreshCw, Search, Trash2 } from 'lucide-vue-next'
import { ApiError, type Page } from '../api'
import { examApi, labels, type ExamResult, type ResultDetail, type ResultFilter } from '../api/exams'
import KnowledgePager from './KnowledgePager.vue'

const size = 10
const route = useRoute()
// 活动直达具体答卷。普通试卷列表仍可只传 exam_id，手动筛选和翻页沿用原来的首条选择。
let requested = typeof route.query.result_id === 'string' ? route.query.result_id : ''
const name = ref('')
const examId = ref(String(route.query.exam_id ?? ''))
const department = ref('')
const filter = computed<ResultFilter>(() => ({
  exam_id: examId.value,
  search: name.value.trim(),
  department: department.value.trim(),
}))
const applied = ref<ResultFilter>(filter.value)
const changed = computed(
  () =>
    filter.value.exam_id !== applied.value.exam_id ||
    filter.value.department !== applied.value.department ||
    filter.value.search !== applied.value.search,
)
const papers = ref(new Map<string, string>())
const list = ref<Page<ExamResult>>()
const active = ref('')
const detail = ref<ResultDetail>()
const detailCard = ref<HTMLElement>()
const catalogError = ref('')
const listError = ref('')
const detailError = ref('')
const actionError = ref('')
const message = ref('')
const loading = ref(false)
const exporting = ref(false)
const deleting = ref(false)
const busy = computed(() => loading.value || deleting.value || exporting.value)
const time = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
let sequence = 0

async function catalog() {
  catalogError.value = ''
  try {
    for (let page = 1; ; page++) {
      const result = await examApi.papers(page, 100, '')
      for (const paper of result.items) papers.value.set(paper.id, paper.title)
      if (!result.items.length || page * result.size >= result.total) break
    }
  } catch (e) {
    catalogError.value = e instanceof ApiError ? e.message : '试卷列表加载失败'
  }
}

async function select(id: string, focus = false) {
  const current = ++sequence
  active.value = id
  detail.value = undefined
  detailError.value = ''
  if (focus) detailCard.value?.focus()
  try {
    const result = await examApi.result(id)
    if (current !== sequence) return
    if (result.id !== id || (id === route.query.result_id && result.exam_id !== route.query.exam_id)) {
      detailError.value = '答卷与指定考试不匹配，请重新选择成绩'
      return
    }
    detail.value = result
  } catch (e) {
    if (current === sequence) detailError.value = e instanceof ApiError ? e.message : '成绩明细读取失败'
  }
}

async function load(page = 1) {
  loading.value = true
  listError.value = actionError.value = ''
  sequence++
  active.value = ''
  detail.value = undefined
  try {
    const result = await examApi.results(page, size, applied.value)
    const last = Math.max(1, Math.ceil(result.total / size))
    if (page > last) {
      await load(last)
      return
    }
    list.value = result
    // 已删除的试卷也可能留有历史成绩，仍可按对应的考试筛选。
    for (const row of result.items) {
      if (!papers.value.has(row.exam_id)) papers.value.set(row.exam_id, row.exam_name)
    }
    // 即使已排到后面的列表页，仍由原有作者鉴权接口读取，不默认打开其他考生的答卷。
    if (result.items.length) void select(requested || result.items[0].id)
    requested = ''
  } catch (e) {
    list.value = undefined
    listError.value = e instanceof ApiError ? e.message : '成绩加载失败'
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  void catalog()
  void load()
})

function search(reset = false) {
  if (busy.value) return
  requested = ''
  if (reset) name.value = examId.value = department.value = ''
  message.value = ''
  applied.value = filter.value
  void load()
}

async function remove(result: ResultDetail) {
  if (
    busy.value ||
    !confirm(
      '确定删除' +
        result.student_name +
        '在「' +
        result.exam_name +
        '」的成绩及答题记录？删除后无法恢复。若试卷仍有效，该考生可以重新交卷。',
    )
  )
    return
  deleting.value = true
  message.value = actionError.value = ''
  try {
    await examApi.removeResult(result.id)
    message.value = '成绩已删除'
    await load(list.value?.page)
  } catch (e) {
    actionError.value = e instanceof ApiError ? e.message : '删除失败，请稍后重试'
  } finally {
    deleting.value = false
  }
}

async function download() {
  if (busy.value || changed.value) return
  exporting.value = true
  actionError.value = message.value = ''
  try {
    const file = await examApi.exportResults(applied.value)
    const url = URL.createObjectURL(file)
    try {
      const a = document.createElement('a')
      a.href = url
      a.download = '培训考试成绩.csv'
      a.click()
    } finally {
      URL.revokeObjectURL(url)
    }
  } catch (e) {
    actionError.value = e instanceof ApiError ? e.message : '导出失败，请稍后重试'
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <header class="top">
    <div>
      <RouterLink to="/exams"><ArrowLeft :size="15" />试卷管理</RouterLink>
      <h1>成绩管理</h1>
    </div>
    <button
      class="btn primary"
      :disabled="busy || changed || !list?.total"
      :title="changed ? '请先查询后导出' : '导出符合条件的全部成绩'"
      @click="download"
    >
      <Download :size="17" />{{ exporting ? '正在导出…' : '导出 CSV' }}
    </button>
  </header>
  <form class="card filters" @submit.prevent="search()">
    <label
      >考试
      <select v-model="examId" :disabled="busy" aria-label="考试">
        <option value="">全部考试</option>
        <option v-if="examId && !papers.has(examId)" :value="examId">当前考试</option>
        <option v-for="[id, title] in papers" :key="id" :value="id">{{ title }}</option>
      </select>
    </label>
    <label
      >考生姓名<input
        type="search"
        v-model="name"
        aria-label="考生姓名"
        placeholder="搜索姓名或试卷名称"
        maxlength="100"
        :disabled="busy"
    /></label>
    <label
      >部门<input
        type="search"
        v-model="department"
        aria-label="部门"
        placeholder="输入完整部门名称"
        maxlength="100"
        :disabled="busy"
    /></label>
    <div class="actions">
      <button class="btn primary" :disabled="busy"><Search :size="16" />查询</button>
      <button class="btn" type="button" :disabled="busy" @click="search(true)">重置</button>
    </div>
  </form>
  <p v-if="catalogError" class="error" role="alert">
    {{ catalogError }} <button @click="catalog">重新读取试卷</button>
  </p>
  <p v-if="actionError" class="error" role="alert">{{ actionError }}</p>
  <p v-else-if="message" class="success" role="status">{{ message }}</p>
  <p v-if="listError" class="error" role="alert">
    {{ listError }} <button @click="load()">重新加载</button>
  </p>
  <p v-else-if="loading" class="card empty" role="status">正在读取成绩…</p>
  <div class="layout" v-else-if="list?.items.length">
    <aside class="card">
      <header>
        <h2>
          考试成绩 <small>共 {{ list.total }} 条</small>
        </h2>
        <button
          class="refresh"
          aria-label="刷新成绩"
          title="刷新成绩"
          :disabled="busy"
          @click="load(list.page)"
        >
          <RefreshCw :size="16" />
        </button>
      </header>
      <button
        class="record"
        v-for="row of list.items"
        :key="row.id"
        :aria-pressed="active === row.id"
        :disabled="busy"
        @click="select(row.id, true)"
      >
        <span
          ><b>{{ row.student_name }}</b
          ><strong>{{ row.score }} / {{ row.full_score }} 分</strong></span
        >
        <small>{{ row.exam_name }}</small>
        <small>{{ row.department }} · {{ time(row.submit_time) }}</small>
      </button>
      <KnowledgePager
        label="成绩"
        :page="list.page"
        :total="list.total"
        :size="size"
        :disabled="busy"
        @change="load"
      />
    </aside>
    <section class="detail card" ref="detailCard" tabindex="-1" aria-label="成绩明细">
      <p v-if="detailError" class="error" role="alert">
        {{ detailError }} <button @click="select(active)">重试</button>
      </p>
      <p v-else-if="!detail" role="status">正在读取成绩明细…</p>
      <template v-else>
        <small v-if="!list.items.some((row) => row.id === detail?.id)"
          >活动指定的答卷不在当前列表页</small
        >
        <header>
          <h2>{{ detail.exam_name }}</h2>
          <button class="delete" :disabled="busy" @click="remove(detail)">
            <Trash2 :size="15" />删除成绩
          </button>
        </header>
        <div class="summary">
          <div>
            <b>{{ detail.student_name }}</b> · {{ detail.department }}
            <small>交卷时间 {{ time(detail.submit_time) }}</small>
          </div>
          <div class="score">
            <strong>{{ detail.score }}</strong> / {{ detail.full_score }} 分
          </div>
        </div>
        <h3>
          答题明细 <small>共 {{ detail.questions.length }} 题，按交卷时的试卷展示</small>
        </h3>
        <article v-for="(q, index) of detail.questions" :key="q.id">
          <header>
            <b>第 {{ index + 1 }} 题 · {{ labels[q.question_type] }}</b>
            <strong>{{ q.score }} / {{ q.full_score }} 分</strong>
          </header>
          <p>{{ q.question_text }}</p>
          <ul v-if="q.options.length">
            <li v-for="(option, i) of q.options" :key="i">
              {{ String.fromCharCode(65 + i) }}. {{ option }}
            </li>
          </ul>
          <dl>
            <dt>考生作答</dt>
            <dd>
              {{
                (Array.isArray(q.student_answer) ? q.student_answer.join('、') : q.student_answer) ||
                '未作答'
              }}
            </dd>
            <dt>参考答案</dt>
            <dd>{{ q.correct_answer || '—' }}</dd>
          </dl>
        </article>
      </template>
    </section>
  </div>
  <div v-else class="card empty">
    <FileCheck2 :size="30" />
    <template v-if="applied.search || applied.department || applied.exam_id">
      <h2>未找到符合条件的成绩</h2>
      <button class="btn" @click="search(true)">清除筛选</button>
    </template>
    <template v-else
      ><h2>暂无成绩</h2>
      <p>考生交卷后，成绩将显示在这里。</p></template
    >
  </div>
</template>

<style scoped>
header,
.record span,
.summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.top {
  margin-bottom: 20px;
}
.top a,
.actions,
.refresh,
.delete {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
h1 {
  font-size: 26px;
  font-weight: 680;
  margin-top: 6px;
}
h2 {
  font-size: 17px;
  font-weight: 600;
}
h3 {
  font-size: 15px;
  margin: 22px 0 14px;
}
small,
dt,
ul,
.empty p {
  color: var(--muted);
}
small {
  font-size: 13px;
  font-weight: 400;
}
h2 small,
h3 small {
  margin-left: 6px;
}
.filters,
.layout {
  display: grid;
  gap: 18px;
}
.filters {
  padding: 18px 22px;
  grid-template-columns: 1.4fr 1fr 1fr auto;
  align-items: end;
  margin-bottom: 18px;
}
label {
  font-weight: 550;
  min-width: 0;
}
input,
select {
  display: block;
  height: 42px;
  margin-top: 6px;
  font-weight: 400;
}
.actions .btn {
  min-height: 42px;
}
.layout {
  grid-template-columns: minmax(270px, 32%) minmax(0, 1fr);
  align-items: start;
  overflow-wrap: anywhere;
}
aside {
  overflow: hidden;
}
aside header {
  padding: 14px 18px;
}
.refresh,
.delete {
  color: var(--muted);
  padding: 6px;
  flex: none;
}
.refresh:hover,
strong,
.empty svg {
  color: var(--primary);
}
.delete {
  font-size: 13px;
}
.delete:hover {
  color: #aa2038;
}
.record {
  display: block;
  text-align: left;
  width: 100%;
  padding: 14px 20px;
  border-top: 1px solid var(--line);
}
.record:hover {
  background: #fafbff;
}
.record[aria-pressed='true'] {
  background: #f3f4ff;
  box-shadow: inset 3px 0 var(--primary);
}
.record:focus-visible {
  outline-offset: -3px;
}
.record small,
.summary small {
  display: block;
  margin-top: 4px;
}
.record strong,
.score,
article strong {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.detail {
  padding: 22px 26px;
  scroll-margin-top: calc(var(--header-height) + 12px);
  outline: none;
}
.summary {
  border-radius: 9px;
  background: var(--bg);
  padding: 14px 16px;
  margin-top: 14px;
  flex-wrap: wrap;
}
.score strong {
  font-size: 24px;
}
article {
  border-top: 1px solid var(--line);
  padding-top: 18px;
}
article + article {
  margin-top: 20px;
}
article header {
  font-size: 13px;
}
article p {
  margin-top: 8px;
  white-space: pre-wrap;
  font-size: 15px;
}
ul {
  list-style: none;
  padding: 0;
  margin: 10px 0;
}
li + li {
  margin-top: 4px;
}
dl {
  margin: 12px 0 0;
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 6px 14px;
  font-size: 13px;
}
dd {
  margin: 0;
  white-space: pre-wrap;
}
.error,
.success {
  margin-bottom: 14px;
}
.error button {
  text-decoration: underline;
}
.success {
  background: #e8f8f1;
  color: #067052;
  padding: 10px 14px;
  border-radius: 8px;
}
.empty {
  text-align: center;
  padding: 60px 15px;
}
.empty h2 {
  margin: 10px 0;
}
@container workspace (max-width: 860px) {
  .filters {
    grid-template-columns: 1fr 1fr;
  }
  .actions .btn {
    flex: 1;
  }
  .layout {
    grid-template-columns: minmax(240px, 34%) minmax(0, 1fr);
  }
}
@container workspace (max-width: 670px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
  }
  aside {
    max-height: 360px;
    overflow-y: auto;
  }
  .detail,
  .filters {
    padding: 16px;
  }
  .filters {
    gap: 12px;
  }
  .top .btn {
    font-size: 13px;
  }
  h1 {
    font-size: 22px;
  }
  .actions .btn {
    padding: 8px;
  }
}
@media (max-width: 440px) {
  .filters {
    grid-template-columns: 1fr;
  }
  .summary {
    gap: 4px;
  }
}
</style>
