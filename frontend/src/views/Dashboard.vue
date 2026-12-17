<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  BriefcaseBusiness,
  CalendarClock,
  CalendarPlus,
  ClipboardPenLine,
  Download,
  FileText,
  MessagesSquare,
  Plus,
  RefreshCw,
  ScanSearch,
  Sparkles,
} from 'lucide-vue-next'
import { ApiError } from '../api'
import { statsApi, type Dashboard, type Period } from '../api/stats'
import { openIntent } from '../utils/intent'
import Activities from './Activities.vue'
import RecruitmentTrend from './RecruitmentTrend.vue'
import ScoreDistribution from './ScoreDistribution.vue'
import TrendLine from './TrendLine.vue'

const router = useRouter()
const periods = [7, 30, 90] as const
const indicators = [
  { key: 'jobs', icon: BriefcaseBusiness, title: '新增岗位' },
  { key: 'resumes', icon: FileText, title: '简历评价' },
  { key: 'interviews', icon: CalendarClock, title: '安排面试' },
  { key: 'conversations', icon: MessagesSquare, title: '新增会话' },
] as const
const shortcuts = [
  { title: '新建岗位', path: '/recruitment/new', icon: Plus },
  { title: '筛选简历', path: '/recruitment/resumes', icon: ScanSearch },
  { title: '安排面试', path: '/recruitment/interviews', icon: CalendarPlus },
  { title: '创建试卷', path: '/exams/new', icon: ClipboardPenLine },
]
const report = ref<Dashboard>()
const cards = computed(() =>
  indicators.map((s) => ({
    ...s,
    metric: report.value?.metrics[s.key],
    recent: report.value?.trend.slice(-7).map((day) => day[s.key]) ?? [],
  })),
)
const activities = ref<InstanceType<typeof Activities>>()
const days = ref<Period>(7)
const loading = ref(false)
const exporting = ref(false)
const error = ref('')
const downloadError = ref('')
const query = ref('')
const routing = ref(false)
const fallback = ref('')
let version = 0
let disposed = false

async function load(period: Period) {
  const current = ++version
  days.value = period
  loading.value = true
  error.value = downloadError.value = ''
  try {
    const data = await statsApi.dashboard(period)
    if (current === version) report.value = data
  } catch (e) {
    if (current === version) {
      report.value = undefined
      error.value = e instanceof ApiError ? e.message : '运营数据暂不可用'
    }
  } finally {
    if (current === version) loading.value = false
  }
}
function refresh() {
  void activities.value?.refresh()
  void load(days.value)
}
async function download() {
  exporting.value = true
  downloadError.value = ''
  try {
    await statsApi.download(days.value)
  } catch (e) {
    downloadError.value = e instanceof ApiError ? e.message : '导出失败，请重试'
  } finally {
    exporting.value = false
  }
}
async function navigate(assistant = false) {
  const text = query.value.trim()
  if (!text || routing.value) return
  routing.value = true
  fallback.value = ''
  try {
    const result = assistant
      ? { intent: 'agent', route: '/agent', params: { q: text }, method: 'rule' as const }
      : await statsApi.intent(text)
    if (!disposed && !(await openIntent(router, result)))
      fallback.value = '暂时无法匹配入口，请换个说法或从菜单进入。'
  } catch (e) {
    fallback.value = e instanceof ApiError ? e.message : '暂时无法识别，请稍后重试。'
  } finally {
    routing.value = false
  }
}
onMounted(() => load(days.value))
onBeforeUnmount(() => {
  disposed = true
  version++
})
</script>

<template>
  <div class="dashboard">
    <header class="heading">
      <div>
        <h1>运营概览 <span>个人数据</span></h1>
        <p v-if="report && !loading">
          {{ report.start_date.replaceAll('-', '/') }} 至 {{ report.end_date.replaceAll('-', '/') }}　·　
          {{ report.as_of.slice(11, 16) }} 更新
        </p>
        <p v-else>最近 {{ days }} 天 · 含今天</p>
      </div>
      <div class="tools">
        <div class="range" role="group" aria-label="统计周期">
          <button
            v-for="n in periods"
            :key="n"
            :aria-pressed="days === n"
            :disabled="exporting"
            :data-testid="'days-' + n"
            @click="load(n)"
          >
            {{ n }} 天
          </button>
        </div>
        <button
          class="btn"
          data-testid="stats-refresh"
          title="刷新统计和活动"
          aria-label="刷新统计和活动"
          :disabled="loading"
          @click="refresh"
        >
          <RefreshCw :size="16" />
        </button>
        <button class="btn" :disabled="loading || !report || exporting" @click="download">
          <Download :size="16" />{{ exporting ? '导出中…' : '导出 CSV' }}
        </button>
      </div>
    </header>
    <p v-if="downloadError" class="error" role="alert">{{ downloadError }}</p>

    <section class="launch card" aria-label="快捷入口">
      <form @submit.prevent="navigate()">
        <Sparkles :size="19" />
        <input
          v-model="query"
          data-testid="intent-input"
          aria-label="想做什么"
          maxlength="2000"
          autocomplete="off"
          placeholder="想做什么？例如，生成数据分析师 JD"
          :disabled="routing"
          @input="fallback = ''"
        />
        <button
          class="btn primary"
          :aria-label="routing ? '识别中…' : '前往'"
          :disabled="!query.trim() || routing"
        >
          <span>{{ routing ? '识别中…' : '前往' }}</span><ArrowRight :size="16" />
        </button>
      </form>
      <div class="shortcuts">
        <RouterLink v-for="item in shortcuts" :key="item.path" :to="item.path"
          ><component :is="item.icon" :size="17" />{{ item.title }}</RouterLink
        >
      </div>
      <p v-if="fallback" data-testid="intent-fallback" role="status">
        {{ fallback }}
        <button @click="navigate(true)">到智能助手继续</button>
      </p>
      <p v-else-if="query" class="hint">
        只跳转并预填，不会自动提交。在线模式下，未匹配规则的输入会交给百炼分类，请勿填写敏感信息。
      </p>
    </section>

    <div v-if="loading" role="status" class="card loading">正在统计最近 {{ days }} 天的记录…</div>
    <p v-else-if="error" class="error" role="alert">
      {{ error }} <button @click="refresh">重试</button>
    </p>
    <template v-else-if="report">
      <p v-if="report.unavailable.length" role="alert" class="partial">
        {{ report.unavailable.join('、') }}暂不可用。 <button @click="refresh">重试</button>
      </p>
      <section class="cards" aria-label="本期新增">
        <div
          v-for="{ key, title, icon, metric, recent } in cards"
          :key="key"
          class="card stat"
          :class="key"
          :title="
            metric
              ? `${metric.definition}。上期 ${metric.previous}，累计 ${metric.total}。小图为最近 7 天。`
              : undefined
          "
        >
          <header>
            <span><component :is="icon" :size="18" /></span>
            <h2>{{ title }}</h2>
          </header>
          <template v-if="metric">
            <div class="value">
              <strong :data-testid="'stat-' + key">{{ metric.current }}</strong>
              <TrendLine class="spark" :values="recent" />
            </div>
            <div class="compare">
              <span v-if="metric.change_pct != null">较上期</span>
              <span v-if="metric.change_pct == null" title="上期为零，无法计算环比">环比 —</span>
              <b v-else :class="{ up: metric.change_pct > 0, down: metric.change_pct < 0 }">
                <ArrowUpRight v-if="metric.change_pct > 0" :size="14" /><ArrowDownRight
                  v-if="metric.change_pct < 0"
                  :size="14"
                />
                {{ metric.change_pct > 0 ? '+' : '' }}{{ metric.change_pct }}%
              </b>
            </div>
          </template>
          <p v-else>暂不可用</p>
        </div>
      </section>
      <div class="pair">
        <RecruitmentTrend :points="report.trend" />
        <ScoreDistribution :distribution="report.distribution" />
      </div>
    </template>
    <div class="pair" :class="{ wide: !report || loading }">
      <section v-if="report && !loading" class="card funnel">
        <header>
          <h2>招聘漏斗</h2>
          <span>按本期简历评价去重</span>
        </header>
        <p v-if="!report.funnel">招聘漏斗暂不可用</p>
        <p v-else-if="!report.funnel[0]?.denominator">本期暂无简历评价，尚无转化样本</p>
        <template v-else>
          <div v-for="stage in report.funnel" :key="stage.key" class="stage" :title="stage.definition">
            <span>{{ stage.label }}</span>
            <div>
              <i :style="{ width: stage.percent + '%' }" />
              <b :class="{ solid: (stage.percent ?? 0) >= 60 }"
                >{{ stage.numerator }} / {{ stage.denominator }}</b
              >
            </div>
            <strong>{{ stage.percent }}%</strong>
          </div>
          <footer>各阶段占本期全部评价的比例，同一份评价的多轮面试只计一次。</footer>
        </template>
      </section>
      <Activities ref="activities" compact />
    </div>
    <section v-if="report && !loading" class="card ratios">
      <header>
        <h2>业务比率</h2>
        <span>分子 / 分母</span>
      </header>
      <div class="rates">
        <div v-for="item in report.ratios" :key="item.key">
          <h3>{{ item.label }}</h3>
          <p v-if="item.denominator == null">暂不可用</p>
          <p v-else-if="!item.denominator">暂无样本</p>
          <p v-else>
            <strong>{{ item.percent }}%</strong> {{ item.numerator }} / {{ item.denominator }}
          </p>
        </div>
      </div>
      <details>
        <summary>查看统计口径与对比周期</summary>
        <p>只统计当前保留的记录。删除、取消或复核可能改变历史统计。导出时按所选周期重新读取。</p>
        <p>
          统计时间按上海时区计算，卡片小图展示最近 7 天。本期从
          {{ report.start_date }} 零点至数据更新时间，上期为 {{ report.previous_start }} 至
          {{ report.previous_end }}。环比 =（本期 − 上期）÷
          上期，分母为零时不计算。累计为截至统计时间的全部存量。
        </p>
        <p v-for="{ metric, key } in cards" :key="key">
          <template v-if="metric"
            >{{ metric.label }} · {{ metric.definition }}。上期 {{ metric.previous }}，累计
            {{ metric.total }}</template
          >
        </p>
        <p v-for="stage in report.funnel" :key="stage.key">{{ stage.label }} · {{ stage.definition }}</p>
        <p v-for="item in report.ratios" :key="item.key">{{ item.label }} · {{ item.definition }}</p>
      </details>
    </section>
  </div>
</template>

<style scoped>
.dashboard {
  container-type: inline-size;
  display: grid;
  gap: 18px;
  grid-template-columns: minmax(0, 1fr);
  font-variant-numeric: tabular-nums;
}
h1,
header,
.tools,
.range,
.launch,
form,
.shortcuts,
.shortcuts a,
.compare,
.compare b,
.stat header span,
.value {
  display: flex;
  align-items: center;
}
header {
  justify-content: space-between;
  gap: 12px;
}
h1 {
  gap: 12px;
  font-size: 25px;
  letter-spacing: -0.65px;
  line-height: 1.35;
  font-weight: 680;
}
h1 span {
  font-size: 12px;
  letter-spacing: 0;
  font-weight: 500;
  background: #f0f0ff;
  color: #5550cb;
  border-radius: 7px;
  padding: 4px 9px;
}
.heading p {
  margin-top: 5px;
  font-size: 13px;
  color: var(--muted);
}
.tools {
  gap: 10px;
  flex-wrap: wrap;
}
.btn {
  border-radius: 9px;
  font-size: 13px;
}
.tools .btn {
  padding: 0 14px;
  min-height: 37px;
}
.tools [data-testid='stats-refresh'] {
  padding: 0 10px;
}
.range {
  padding: 3px;
  background: #e9edf5;
  border-radius: 10px;
  gap: 2px;
}
.range button {
  font-size: 13px;
  white-space: nowrap;
  min-height: 31px;
  padding: 0 14px;
  color: #5e6b82;
  border-radius: 7px;
}
.range button:hover {
  color: var(--primary);
}
.range [aria-pressed='true'] {
  background: white;
  box-shadow:
    0 1px 4px #18335d10,
    0 1px 2px #18335d0a;
  color: var(--primary);
  font-weight: 600;
}
.launch {
  padding: 14px 17px;
  gap: 8px 24px;
  flex-wrap: wrap;
}
form {
  position: relative;
  min-width: 0;
  flex: 1;
}
form > svg {
  position: absolute;
  left: 15px;
  color: var(--primary);
  pointer-events: none;
}
input {
  height: 46px;
  background: #f8f9ff;
  border-color: #dbdefa;
  border-radius: 10px;
  padding-left: 45px;
  padding-right: 100px;
  font-size: 13px;
}
form .btn {
  min-height: 35px;
  position: absolute;
  right: 6px;
  border-radius: 8px;
  padding: 0 13px;
}
.shortcuts {
  gap: clamp(12px, 1.5vw, 26px);
}
.shortcuts a {
  gap: 7px;
  white-space: nowrap;
  font-weight: 550;
  color: #3c4a63;
  font-size: 13px;
}
.shortcuts svg,
.shortcuts a:hover {
  color: var(--primary);
}
.launch p {
  width: 100%;
  font-size: 13px;
  color: #86510b;
}
.launch .hint {
  font-size: 12px;
  color: var(--muted);
}
p button {
  color: var(--primary);
  font-weight: 600;
}
.partial {
  padding: 10px 14px;
  background: #fff6e4;
  color: #814707;
  border-radius: 8px;
}
.loading {
  padding: 44px;
  text-align: center;
  color: var(--muted);
}
.cards,
.pair,
.rates {
  display: grid;
  gap: 18px;
}
.cards {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.stat {
  position: relative;
  padding: 18px 20px 16px;
  --ink: #5c59ed;
  --tint: #efefff;
  min-width: 0;
}
.stat header {
  justify-content: flex-start;
  gap: 10px;
}
.jobs {
  --ink: #0eaa98;
  --tint: #def8f0;
}
.interviews {
  --ink: #ec8c1f;
  --tint: #fff2dd;
}
.conversations {
  --ink: #4887ec;
  --tint: #e8f2ff;
}
h2 {
  font-size: 16px;
  font-weight: 650;
}
.stat h2 {
  font-size: 14px;
  color: #4e5c73;
  font-weight: 550;
}
.stat header span {
  justify-content: center;
  height: 32px;
  width: 32px;
  color: var(--ink);
  background: var(--tint);
  border-radius: 9px;
}
.value {
  justify-content: space-between;
  margin: 10px 0 7px;
  gap: 8px;
}
.stat strong {
  font-size: 31px;
  letter-spacing: -1px;
  line-height: 1.2;
  font-weight: 680;
  overflow-wrap: anywhere;
}
.spark {
  width: 40%;
  max-width: 112px;
  min-width: 0;
  height: 32px;
  stroke-width: 2;
  color: var(--ink);
}
.compare,
footer,
header > span,
.stat p,
.funnel p,
details {
  color: var(--muted);
  font-size: 12px;
}
.compare {
  gap: 4px 7px;
  flex-wrap: wrap;
}
.compare b.up {
  color: #04806d;
}
.compare b.down {
  color: #c44749;
}
.stat p {
  margin-top: 12px;
}
.pair {
  grid-template-columns: minmax(0, 1.54fr) minmax(0, 1fr);
}
.pair.wide {
  grid-template-columns: minmax(0, 1fr);
}
.pair:empty {
  display: none;
}
.funnel,
.ratios {
  padding: 20px 22px;
}
.funnel {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 10px;
}
.funnel header {
  margin-bottom: 13px;
}
.funnel p {
  margin: auto;
  line-height: 8;
}
.funnel footer {
  margin-top: 7px;
}
.stage {
  display: grid;
  grid-template-columns: 82px minmax(0, 1fr) 48px;
  gap: 16px;
  align-items: center;
  font-size: 13px;
  color: #516078;
}
.stage div {
  display: grid;
  place-items: center;
  position: relative;
  height: 36px;
  background: #f6f7ff;
  border-radius: 7px;
}
.stage i {
  position: absolute;
  inset-block: 0;
  background: #5955eb;
  border-radius: 7px;
}
.stage:nth-of-type(2) i {
  background: #6663e8;
}
.stage:nth-of-type(3) i {
  background: #746fe4;
}
.stage:nth-of-type(4) i {
  background: #827de1;
}
.stage b {
  position: relative;
  font-weight: 600;
  white-space: nowrap;
  color: #343b73;
  background: #f6f7ffde;
  padding: 0 3px;
  border-radius: 4px;
}
.stage b.solid {
  color: white;
  background: none;
}
.stage strong {
  font-weight: 550;
  text-align: right;
}
.rates {
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 16px;
  margin: 18px 0;
}
.rates > div + div {
  border-left: 1px solid var(--line);
  padding-left: 20px;
}
h3 {
  font-size: 13px;
  font-weight: 500;
}
.rates p,
h3 {
  color: var(--muted);
  font-size: 13px;
}
.rates p {
  margin-top: 5px;
  line-height: 1.5;
}
.rates strong {
  display: block;
  color: var(--text);
  font-size: 22px;
  letter-spacing: -0.4px;
}
details {
  padding-top: 13px;
  border-top: 1px solid var(--line);
}
summary {
  cursor: pointer;
}
details p {
  margin-top: 6px;
}

@container (max-width:970px) {
  .pair,
  .cards {
    gap: 15px;
  }
  .pair {
    grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr);
  }
  .stat,
  .funnel,
  .ratios {
    padding: 17px;
  }
  .shortcuts {
    gap: 13px;
  }
  .launch {
    gap: 8px 18px;
  }
}
@container (max-width:850px) {
  .pair {
    grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  }
  form {
    min-width: 100%;
  }
  .launch {
    gap: 14px;
  }
  .shortcuts {
    justify-content: space-around;
    width: 100%;
  }
  .stat {
    padding: 15px;
  }
  .stat h2 {
    font-size: 13px;
  }
  .spark {
    width: 38%;
    height: 26px;
  }
  .stage {
    gap: 7px;
    grid-template-columns: 70px minmax(0, 1fr) 46px;
  }
  .rates > div + div {
    padding-left: 10px;
  }
  .rates {
    gap: 9px;
  }
}
@container (max-width:702px) {
  .pair,
  .cards {
    gap: 13px;
  }
  .pair {
    grid-template-columns: minmax(0, 1fr);
  }
  .cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .heading {
    align-items: flex-start;
    flex-direction: column;
    gap: 15px;
  }
  .tools {
    width: 100%;
    gap: 7px;
  }
  .range {
    margin-right: auto;
  }
  h1 {
    font-size: 22px;
  }
  .heading p {
    font-size: 12px;
  }
  .range button {
    font-size: 12px;
    padding: 0 10px;
  }
  .tools .btn {
    font-size: 12px;
    padding: 0 10px;
  }
  .launch {
    padding: 13px;
  }
  .stat {
    padding: 14px;
  }
  .stat strong {
    font-size: 26px;
  }
  .stat header span {
    width: 28px;
    height: 28px;
  }
  .compare {
    font-size: 11px;
  }
  .funnel,
  .ratios {
    padding: 17px 16px;
  }
  .shortcuts {
    gap: 5px;
    justify-content: space-between;
    padding: 0 4px;
  }
  .shortcuts a {
    font-size: 12px;
    gap: 5px;
  }
  input {
    padding-right: 55px;
    padding-left: 33px;
  }
  form > svg {
    left: 9px;
  }
  form .btn {
    padding: 0 11px;
  }
  form button span {
    display: none;
  }
  .rates {
    grid-template-columns: repeat(2, 1fr);
    gap: 16px;
  }
  .rates > div + div {
    border-left: 0;
    padding-left: 0;
  }
}
@container (max-width:460px) {
  .shortcuts a {
    flex-direction: column;
  }
  .stage {
    font-size: 12px;
    grid-template-columns: 65px minmax(0, 1fr) 42px;
  }
  .funnel header {
    gap: 4px;
    flex-wrap: wrap;
  }
  .compare {
    gap: 3px 4px;
  }
  .stat header {
    gap: 7px;
  }
}
@container (max-width:335px) {
  .range button {
    padding: 0 7px;
  }
  .tools .btn {
    padding: 0 8px;
  }
  .stat {
    padding: 12px 10px;
  }
}
</style>
