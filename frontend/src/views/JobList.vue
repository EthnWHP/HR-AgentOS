<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowRight,
  Archive,
  BriefcaseBusiness,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  FileText,
  FolderOpen,
  MapPin,
  MoreHorizontal,
  Plus,
  Search,
  Trash2,
  Upload,
  Users,
} from 'lucide-vue-next'
import { api, ApiError, type Job } from '../api'

const router = useRouter()
const items = ref<Job[]>([])
const labels = { draft: '草稿', published: '已发布', archived: '已归档' }
const status = ref<Job['status'] | ''>('')
const total = ref(0)
const page = ref(1)
const size = 10
const pages = computed(() => Math.max(1, Math.ceil(total.value / size)))
const keyword = ref('')
const search = ref('')
const loading = ref(true)
const error = ref('')
const result = ref('')
const failed = ref(false)
const selected = ref<Job>()
const dialog = ref<HTMLDialogElement>()
const busy = ref(false)
const dates = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit',
  day: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
let request = 0
let copyKey = ''

async function load(to = 1) {
  const turn = ++request
  loading.value = true
  error.value = ''
  failed.value = false
  page.value = to
  try {
    const data = await api.listJobs(to, size, status.value, search.value)
    if (turn !== request) return
    items.value = data.items
    total.value = data.total
    if (to > pages.value) await load(pages.value)
  } catch (e) {
    if (turn !== request) return
    error.value = e instanceof ApiError ? e.message : '读取岗位列表失败'
    failed.value = true
  } finally {
    if (turn === request) loading.value = false
  }
}
onMounted(() => load())

function filter(value: typeof status.value) {
  status.value = value
  result.value = ''
  search.value = keyword.value.trim()
  void load()
}
function clearFilters() {
  keyword.value = ''
  filter('')
}
function options(job: Job) {
  error.value = ''
  result.value = ''
  selected.value = job
  copyKey = crypto.randomUUID()
  dialog.value?.showModal()
}
function download(job: Job) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([job.content], { type: 'text/plain;charset=utf-8' }))
  a.download = job.title + '.txt'
  a.click()
  URL.revokeObjectURL(a.href)
  dialog.value?.close()
}
async function act(action: Job['status'] | 'delete' | 'copy') {
  const job = selected.value
  if (!job || busy.value) return
  if (
    action === 'delete' &&
    !confirm(
      '确定删除「' +
        job.title +
        '」及全部版本的评分标准？已有简历评价仍保留当时的岗位和标准快照。此操作无法撤销。',
    )
  )
    return
  if (action === 'archived' && !confirm('归档后无法重新发布该岗位，是否继续？')) return
  busy.value = true
  error.value = ''
  try {
    if (action === 'delete') {
      const report = await api.deleteJob(job.id)
      if (report.failed.length) throw new ApiError('DELETE_FAILED', '部分记录删除失败', report)
      result.value = '岗位已删除，同时删除 ' + (report.deleted.length - 1) + ' 版评分标准。'
    } else {
      const current = await api.getJob(job.id)
      if (action === 'copy') {
        const copy = await api.saveJob(
          { ...current, title: current.title.slice(0, 195) + '（副本）' },
          copyKey,
        )
        dialog.value?.close()
        await router.push('/recruitment/jd/' + copy.id)
        return
      }
      await api.saveJob({ ...current, status: action }, '', job.id)
      result.value = '岗位状态已更新为「' + labels[action] + '」。'
    }
    dialog.value?.close()
    await load(page.value)
  } catch (e) {
    const info = e instanceof ApiError ? e : undefined
    const list = info?.details.failed
      ?.map(
        (r) =>
          (r.kind === 'job_description' ? '岗位' : '标准') + ' ' + r.id.slice(0, 8) + ' ' + r.reason,
      )
      .join('，')
    error.value = [info?.message || '操作失败，请重试', list].filter(Boolean).join('。')
    dialog.value?.close()
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="top">
    <div>
      <h1>岗位列表</h1>
      <p>管理职位描述与简历评分标准</p>
    </div>
    <RouterLink class="btn primary" to="/recruitment/new"><Plus :size="18" />新建岗位</RouterLink>
  </div>
  <div v-if="result" class="result" role="status">{{ result }}</div>
  <div v-if="error" class="error" role="alert">
    {{ error }} <button v-if="failed" @click="load(page)">重新加载</button>
  </div>
  <section class="card">
    <div class="filters">
      <div class="tabs">
        <button :aria-pressed="status === ''" @click="filter('')">全部岗位</button>
        <button
          v-for="(label, key) in labels"
          :key="key"
          :aria-pressed="status === key"
          @click="filter(key)"
        >
          {{ label }}
        </button>
      </div>
      <form @submit.prevent="filter(status)">
        <input
          v-model="keyword"
          type="search"
          placeholder="搜索岗位名称或地点"
          aria-label="搜索岗位名称或地点"
          maxlength="200"
          @input="!keyword && search && filter(status)"
        />
        <button aria-label="搜索" type="submit"><Search :size="17" /></button>
      </form>
    </div>
    <div v-if="loading" class="empty" role="status">正在读取岗位…</div>
    <div v-else-if="!failed && !items.length" class="empty">
      <span><FolderOpen :size="34" /></span>
      <template v-if="search || status">
        <h2>没有符合条件的岗位</h2>
        <button class="btn" @click="clearFilters">清除筛选</button>
      </template>
      <template v-else>
        <h2>还没有岗位</h2>
        <p>新建岗位，输入招聘需求或粘贴已有的 JD。</p>
        <RouterLink class="btn" to="/recruitment/new"
          >创建第一个岗位 <ArrowRight :size="16"
        /></RouterLink>
      </template>
    </div>
    <template v-else-if="!failed">
      <div class="job head">
        <span>岗位名称</span><span>工作地点</span><span>状态</span><span>评分标准</span
        ><span>最近更新</span><span>操作</span>
      </div>
      <div v-for="job of items" :key="job.id" class="job entry">
        <RouterLink class="jobTitle" :to="'/recruitment/jd/' + job.id">
          <span class="tile"><BriefcaseBusiness :size="19" /></span>
          <div>
            <b>{{ job.title }}</b><small>{{
              [job.salary, job.experience, job.education].filter(Boolean).join(' · ') || '未填写岗位条件'
            }}</small>
          </div>
        </RouterLink>
        <span class="place"><MapPin :size="14" />{{ job.location || '未填写' }}</span>
        <span class="status" :class="job.status">{{ labels[job.status] }}</span>
        <span class="state" :class="{ active: job.has_criteria }"
          ><CheckCircle2 v-if="job.has_criteria" :size="15" />{{
            job.has_criteria ? '已启用' : '待制定'
          }}</span
        >
        <time :datetime="job.updated_at">{{ dates.format(new Date(job.updated_at)) }}</time>
        <div class="tools">
          <RouterLink :to="'/recruitment/jd/' + job.id">编辑</RouterLink>
          <button :aria-label="job.title + ' 更多操作'" @click="options(job)">
            <MoreHorizontal :size="19" />
          </button>
        </div>
      </div>
      <footer>
        <span>共 {{ total }} 个岗位</span>
        <button aria-label="上一页" :disabled="page <= 1" @click="load(page - 1)">
          <ChevronLeft :size="17" />
        </button>
        {{ page }} / {{ pages }}
        <button aria-label="下一页" :disabled="page >= pages" @click="load(page + 1)">
          <ChevronRight :size="17" />
        </button>
      </footer>
    </template>
  </section>
  <dialog ref="dialog" aria-label="岗位操作" @cancel="busy && $event.preventDefault()">
    <div v-if="selected">
      <h2>{{ selected.title }}</h2>
      <fieldset :disabled="busy">
        <button @click="router.push({ path: '/recruitment/resumes', query: { job: selected.id } })">
          <Users />筛选此岗位的简历
        </button>
        <button v-if="selected.status === 'draft'" @click="act('published')">
          <Upload />标记为已发布
        </button>
        <button v-if="selected.status === 'published'" @click="act('draft')">
          <FileText />转为草稿
        </button>
        <button v-if="selected.status !== 'archived'" @click="act('archived')">
          <Archive />归档岗位
        </button>
        <button @click="act('copy')"><Copy />复制为新岗位（仅 JD）</button>
        <button @click="download(selected)"><Download />下载 JD 文本</button>
        <button class="remove" @click="act('delete')"><Trash2 />删除岗位及评分标准</button>
        <button class="btn" @click="dialog?.close()">取消</button>
      </fieldset>
    </div>
  </dialog>
</template>

<style scoped>
.top,
.filters,
.tabs,
form,
.jobTitle,
.state,
.place,
.tools,
footer,
fieldset button {
  display: flex;
  align-items: center;
  gap: 8px;
}
.top,
.filters {
  justify-content: space-between;
}
.top {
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
p {
  color: var(--muted);
  margin-top: 5px;
}
.card {
  overflow: hidden;
}
.filters {
  padding: 18px 22px;
  flex-wrap: wrap;
}
.tabs {
  gap: 4px;
}
.tabs button {
  padding: 7px 14px;
  border-radius: 7px;
  color: var(--muted);
}
.tabs [aria-pressed='true'] {
  background: #eeefff;
  color: var(--primary);
  font-weight: 600;
}
form {
  position: relative;
}
form input {
  padding: 8px 12px 8px 37px;
  width: 263px;
  font-size: 13px;
}
form button {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  width: 38px;
  display: grid;
  place-items: center;
  color: var(--muted);
}
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 360px;
  text-align: center;
  border-top: 1px solid var(--line);
  padding: 30px;
}
.empty span,
.tile {
  display: grid;
  place-items: center;
  background: #eef0ff;
  color: var(--primary);
}
.empty span {
  width: 76px;
  height: 76px;
  border-radius: 24px;
  margin-bottom: 18px;
}
.empty .btn {
  margin-top: 22px;
  color: var(--primary);
}
.job {
  border-top: 1px solid var(--line);
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 2fr) 1fr 0.66fr 0.76fr 1fr 76px;
  padding: 16px 26px;
  gap: 12px;
  overflow-wrap: anywhere;
}
.head {
  color: var(--muted);
  background: #f9fafd;
  font-size: 13px;
  padding-block: 12px;
}
.head span:last-child {
  text-align: right;
}
.entry:hover {
  background: #fbfbff;
}
.jobTitle {
  gap: 12px;
  color: var(--text);
}
.jobTitle:hover {
  color: var(--primary);
  text-decoration: none;
}
.tile {
  min-width: 40px;
  height: 40px;
  border-radius: 10px;
}
.jobTitle b {
  font-size: 15px;
  font-weight: 600;
}
small {
  display: block;
  font-size: 12px;
  margin-top: 3px;
}
small,
.place,
.state,
time,
footer {
  color: var(--muted);
  font-size: 13px;
}
.place svg {
  flex-shrink: 0;
}
.status {
  padding: 4px 9px;
  width: max-content;
  border-radius: 6px;
  font-size: 12px;
  background: #f0f2f7;
  color: #657083;
}
.draft {
  color: #8c6213;
  background: #fff5df;
}
.published {
  background: #e8f7f1;
  color: #0a785d;
}
.active {
  color: #16826d;
}
.tools,
footer {
  justify-content: flex-end;
}
.tools button,
footer button {
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  color: var(--muted);
  border-radius: 6px;
}
.tools button:hover,
footer button:hover:not(:disabled),
fieldset button:hover {
  background: var(--bg);
  color: var(--primary);
}
footer {
  padding: 16px 24px;
  border-top: 1px solid var(--line);
  gap: 15px;
}
footer span {
  margin-right: auto;
}
footer button {
  border: 1px solid var(--line);
}
.error,
.result {
  margin-bottom: 16px;
}
.error button {
  text-decoration: underline;
}
.result {
  color: #05745a;
  background: #e9f8f1;
  padding: 12px 14px;
  border-radius: 8px;
}
dialog {
  border: 0;
  border-radius: 16px;
  padding: 24px;
  width: min(375px, 90vw);
  color: var(--text);
  overflow-wrap: anywhere;
}
dialog::backdrop {
  background: #18234155;
}
fieldset {
  margin: 14px 0 0;
  padding: 0;
  border: 0;
}
fieldset button {
  padding: 12px;
  width: 100%;
  gap: 12px;
  border-radius: 7px;
}
fieldset svg {
  width: 17px;
  height: 17px;
}
fieldset .btn {
  margin-top: 15px;
}
.remove {
  color: #bc2d44;
}
@container workspace (max-width: 860px) {
  .job {
    grid-template-columns: 1fr auto auto auto;
    gap: 12px 24px;
    padding: 16px;
  }
  time,
  .head {
    display: none;
  }
  .jobTitle {
    grid-column: 1/-2;
  }
  .tools {
    grid-area: 1/4;
  }
  .place {
    grid-column: 1;
  }
  .state {
    grid-column: 3/-1;
  }
}
@container workspace (max-width: 680px) {
  .filters {
    gap: 15px;
    padding: 16px;
  }
  .tabs {
    width: 100%;
    justify-content: space-between;
  }
  .tabs button {
    padding: 6px 9px;
    font-size: 13px;
  }
  form,
  form input {
    width: 100%;
  }
  h1 {
    font-size: 22px;
  }
  .top p {
    font-size: 12px;
  }
  .job {
    gap: 10px;
  }
}
</style>
