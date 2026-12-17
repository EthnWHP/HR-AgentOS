<script setup lang="ts">
import { computed, onMounted, ref, type Component } from 'vue'
import { RouterLink } from 'vue-router'
import {
  Activity,
  ArrowRight,
  BookOpen,
  BriefcaseBusiness,
  CalendarClock,
  ChevronRight,
  ClipboardCheck,
  FileText,
  ListChecks,
  Mail,
  MessageSquare,
  RefreshCw,
  UserRound,
} from 'lucide-vue-next'
import { ApiError } from '../api'
import { activityApi, activityTarget, type ActivityPage } from '../api/activity'
import KnowledgePager from './KnowledgePager.vue'

const props = defineProps<{ compact?: boolean }>()
const heading = computed(() => (props.compact ? '最近活动' : '活动记录'))
const types: Record<string, { label: string; icon: Component; tone: string }> = {
  jd: { label: '岗位', icon: BriefcaseBusiness, tone: 'indigo' },
  resume: { label: '简历', icon: UserRound, tone: 'green' },
  plan: { label: '面试方案', icon: ListChecks, tone: 'blue' },
  interview: { label: '面试', icon: CalendarClock, tone: 'blue' },
  conversation: { label: '会话', icon: MessageSquare, tone: 'indigo' },
  document: { label: '文档', icon: FileText, tone: 'green' },
  exam: { label: '试卷', icon: BookOpen, tone: 'amber' },
  result: { label: '成绩', icon: ClipboardCheck, tone: 'amber' },
  email: { label: '邮件', icon: Mail, tone: 'blue' },
}
const time = new Intl.DateTimeFormat('zh-CN', {
  year: props.compact ? undefined : 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
  timeZone: 'Asia/Shanghai',
})
const panel = ref<HTMLElement>()
const kind = ref('')
const result = ref<ActivityPage>()
const loading = ref(false)
const error = ref('')
const rows = computed(() =>
  result.value?.items.map((item) => ({
    ...item,
    to: activityTarget(item),
    type: types[item.kind],
    time: Number.isNaN(Date.parse(item.created_at))
      ? '时间未知'
      : time.format(new Date(item.created_at)),
  })),
)
let sequence = 0
let requestedPage = 1
async function load(page: number) {
  const current = ++sequence
  requestedPage = page
  loading.value = true
  error.value = ''
  try {
    const data = await activityApi.recent({
      page,
      size: props.compact ? 4 : 20,
      kind: kind.value || undefined,
    })
    if (current !== sequence) return
    // 翻页后发生删除或某一来源失效时，移回仍有内容的最后一页。
    const last = Math.max(1, Math.ceil(data.total / data.size))
    if (page > last) return await load(last)
    result.value = data
  } catch (e) {
    if (current === sequence) {
      result.value = undefined
      error.value = e instanceof ApiError ? e.message : '活动暂不可用，请重试'
    }
  } finally {
    if (current === sequence) loading.value = false
  }
}
function changePage(page: number) {
  panel.value?.scrollIntoView?.({ block: 'start' })
  void load(page)
}
function refresh() {
  return load(requestedPage)
}
onMounted(refresh)
defineExpose({ refresh })
</script>

<template>
  <section
    ref="panel"
    class="card activities"
    :class="{ compact }"
    :aria-label="heading"
    :aria-busy="loading"
  >
    <header>
      <h2 v-if="compact">{{ heading }}</h2>
      <h1 v-else>{{ heading }}</h1>
      <RouterLink v-if="compact" class="more" to="/activities"
        >查看全部 <ArrowRight :size="15"
      /></RouterLink>
      <template v-else>
        <small v-if="result && !loading && (!result.unavailable.length || result.total)"
          >{{ result.unavailable.length ? '已获取' : '共' }} {{ result.total }} 条</small
        >
        <select v-model="kind" aria-label="活动类型" @change="load(1)">
          <option value="">全部类型</option>
          <option v-for="(type, key) in types" :key="key" :value="key">{{ type.label }}</option>
        </select>
        <button class="btn" :disabled="loading" @click="refresh"><RefreshCw :size="15" />刷新</button>
      </template>
    </header>
    <p v-if="loading" class="empty" role="status">正在加载活动…</p>
    <p v-else-if="error" class="error" role="alert">
      {{ error }} <button @click="refresh">重试</button>
    </p>
    <template v-else-if="result">
      <p v-if="result.unavailable.length" role="status" class="partial">
        {{ result.unavailable.join('、') }}暂不可用，仅展示已获取的活动。
        <button @click="refresh">重试</button>
      </p>
      <p v-else-if="!result.total" class="empty">
        <Activity :size="26" />{{ kind ? '该类型暂无活动' : '暂无活动记录' }}
      </p>
      <ol v-if="result.items.length">
        <li v-for="row in rows" :key="row.id">
          <component :is="row.to ? RouterLink : 'div'" class="row" :to="row.to">
            <span class="icon" :class="row.type?.tone" :title="row.type?.label">
              <component :is="row.type?.icon ?? Activity" :size="18" />
            </span>
            <span class="body">
              <strong :title="row.title">{{ row.title }}</strong>
              <span v-if="row.description" :title="row.description">{{ row.description }}</span>
            </span>
            <time :datetime="row.created_at" :title="row.created_at">{{ row.time }}</time>
            <ChevronRight v-if="row.to && !compact" :size="16" class="arrow" />
          </component>
        </li>
      </ol>
      <KnowledgePager
        v-if="!compact"
        label="活动"
        :page="result.page"
        :size="result.size"
        :total="result.total"
        @change="changePage"
      />
    </template>
  </section>
</template>

<style scoped>
.activities {
  padding: 18px 22px 10px;
  min-width: 0;
  border-radius: 16px;
  scroll-margin-top: calc(var(--header-height) + 16px);
}
header,
.row,
.more {
  display: flex;
  align-items: center;
  gap: 12px;
}
header {
  margin-bottom: 10px;
  flex-wrap: wrap;
}
h1 {
  font-size: 21px;
}
h2 {
  font-size: 16px;
  font-weight: 650;
}
select,
.more {
  width: auto;
  margin-left: auto;
  gap: 4px;
}
select {
  min-width: 124px;
  padding: 9px 12px;
}
small,
.more,
.body span {
  font-size: 13px;
}
small,
.body span,
.empty,
.arrow,
time {
  color: var(--muted);
}
ol {
  list-style: none;
  margin: 0;
  padding: 0;
}
li + li {
  border-top: 1px solid #edf0f6;
}
.row {
  padding: 13px 8px;
  margin-inline: -8px;
  color: var(--text);
  border-radius: 10px;
}
a.row:hover {
  background: var(--bg);
  color: var(--primary);
  text-decoration: none;
}
.body {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.body span,
.body strong {
  display: block;
}
.body strong {
  font-weight: 600;
}
.compact .row {
  padding-block: 11px;
}
.compact .body > * {
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
}
time {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.icon {
  display: grid;
  place-items: center;
  width: 35px;
  height: 35px;
  border-radius: 10px;
}
.indigo {
  color: var(--primary);
  background: #efefff;
}
.blue {
  color: #286bd6;
  background: #e8f2ff;
}
.green {
  color: #007b70;
  background: #def8f0;
}
.amber {
  color: #b2610e;
  background: #fff2dd;
}
.empty {
  min-height: 170px;
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 10px;
}
.error,
.partial {
  margin: 14px 0;
}
.partial {
  padding: 9px 12px;
  font-size: 13px;
  color: #92560b;
  background: #fff7e7;
  border-radius: 8px;
}
p button {
  color: var(--primary);
}
@media (max-width: 540px) {
  .activities {
    padding: 16px 16px 6px;
  }
  header,
  .row {
    gap: 9px;
  }
  .activities:not(.compact) header {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
  }
  select {
    grid-column: 1;
    width: 100%;
  }
  small {
    justify-self: end;
  }
  .row {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    row-gap: 1px;
  }
  .icon {
    grid-row: 1 / 3;
    align-self: start;
  }
  time {
    grid-column: 2;
  }
  .arrow {
    display: none;
  }
}
</style>
