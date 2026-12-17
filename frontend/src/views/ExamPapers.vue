<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ChartNoAxesColumn, FilePenLine, Files, Plus, Search, Trash2 } from 'lucide-vue-next'
import { ApiError, type Page } from '../api'
import { examApi, type ExamPaper } from '../api/exams'
import ExamShareLink from './ExamShareLink.vue'
import KnowledgePager from './KnowledgePager.vue'

const list = ref<Page<ExamPaper>>()
const draft = ref('')
const search = ref('')
const busy = ref(false)
const error = ref('')
const removed = ref(false)
const size = 10

async function load(page = 1) {
  busy.value = true
  error.value = ''
  try {
    const result = await examApi.papers(page, size, search.value)
    const last = Math.max(Math.ceil(result.total / size), 1)
    if (page > last) await load(last)
    else list.value = result
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '试卷读取失败，请重试'
  } finally {
    busy.value = false
  }
}
onMounted(() => load())

function filter() {
  if (busy.value) return
  search.value = draft.value.trim()
  removed.value = false
  void load()
}

function clearSearch() {
  draft.value = ''
  filter()
}

async function remove(row: ExamPaper) {
  if (
    busy.value ||
    !confirm('删除「' + row.title + '」后，分享链接立即失效。已提交的成绩保留。确定删除试卷？')
  )
    return
  busy.value = true
  error.value = ''
  removed.value = false
  try {
    await examApi.remove(row.id)
    removed.value = true
    await load(list.value?.page)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '删除失败，请重试'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <header class="top">
    <div>
      <h1>培训考试</h1>
      <p>从知识库出题，分享试卷并查看成绩。</p>
    </div>
    <div class="tools">
      <RouterLink class="btn" to="/exams/results"><ChartNoAxesColumn :size="17" />成绩管理</RouterLink>
      <RouterLink class="btn primary" to="/exams/new"><Plus :size="17" />新建试卷</RouterLink>
    </div>
  </header>
  <div v-if="error" class="error" role="alert">
    {{ error }} <button type="button" @click="load(list?.page)">重新加载</button>
  </div>
  <div v-else-if="removed" class="success" role="status">
    已删除试卷，已提交的成绩可在成绩管理中查看。
  </div>
  <section class="card">
    <header>
      <h2>
        我的试卷 <small v-if="list">{{ list.total }} 份</small>
      </h2>
      <form @submit.prevent="filter">
        <input
          type="search"
          maxlength="100"
          placeholder="搜索试卷"
          aria-label="搜索试卷"
          v-model="draft"
          :disabled="busy"
          @input="!draft && search && filter()"
        />
        <button aria-label="搜索" :disabled="busy"><Search :size="16" /></button>
      </form>
    </header>
    <div class="empty" v-if="busy" role="status">正在读取试卷…</div>
    <template v-else-if="list?.items.length">
      <div class="row head">
        <span>试卷名称 / 科目</span><span>卷面</span><span>更新日期</span><span>操作</span>
      </div>
      <article v-for="paper of list.items" :key="paper.id" class="row">
        <RouterLink class="title" :to="'/exams/' + paper.id + '/edit'">
          <i><FilePenLine :size="19" /></i>
          <div>
            <b>{{ paper.title }}</b><small>{{ paper.subject }}</small>
          </div>
        </RouterLink>
        <div class="meta">{{ paper.question_count }} 题 · {{ paper.total_score }} 分 · 60 分钟</div>
        <time :datetime="paper.updated_at">{{
          new Date(paper.updated_at).toLocaleDateString('zh-CN')
        }}</time>
        <div class="actions">
          <RouterLink :to="'/exams/' + paper.id + '/edit'">编辑</RouterLink>
          <ExamShareLink :token="paper.share_token" />
          <RouterLink :to="{ path: '/exams/results', query: { exam_id: paper.id } }">成绩</RouterLink>
          <button
            type="button"
            class="delete"
            aria-label="删除试卷"
            title="删除试卷"
            @click="remove(paper)"
          >
            <Trash2 :size="16" />
          </button>
        </div>
      </article>
      <KnowledgePager label="试卷" :page="list.page" :total="list.total" :size="size" @change="load" />
    </template>
    <div class="empty" v-else-if="!error">
      <i><Files :size="30" /></i>
      <template v-if="search">
        <h2>未找到符合条件的试卷</h2>
        <button type="button" class="btn" @click="clearSearch">清除筛选</button>
      </template>
      <template v-else>
        <h2>还没有试卷</h2>
        <p>选择制度文档生成题目，核对答案和分值后再保存。</p>
        <RouterLink class="btn" to="/exams/new">创建第一份试卷</RouterLink>
      </template>
    </div>
  </section>
</template>

<style scoped>
header,
.tools,
.actions,
.title {
  display: flex;
  align-items: center;
  gap: 10px;
}
header {
  justify-content: space-between;
  flex-wrap: wrap;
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
p,
time,
small,
.meta {
  color: var(--muted);
}
p {
  margin-top: 5px;
}
small {
  font-weight: 400;
  font-size: 13px;
}
.card header {
  padding: 18px 22px;
}
form {
  position: relative;
  width: min(280px, 100%);
}
form input {
  padding: 8px 12px 8px 35px;
}
form button {
  position: absolute;
  inset: 0 auto 0 0;
  display: grid;
  place-items: center;
  width: 36px;
  color: var(--muted);
}
.error,
.success {
  margin-bottom: 16px;
}
.error button {
  text-decoration: underline;
}
.success {
  color: #05745a;
  background: #e9f8f1;
  padding: 10px 14px;
  border-radius: 8px;
}
.row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(175px, 1fr) 110px 230px;
  align-items: center;
  gap: 18px;
  border-top: 1px solid var(--line);
  padding: 18px 22px;
  overflow-wrap: anywhere;
}
.head {
  background: #f9fafd;
  color: var(--muted);
  font-size: 13px;
  padding-block: 10px;
}
.head span:last-child {
  text-align: right;
}
article:hover {
  background: #fbfbff;
}
.title {
  color: var(--text);
  font-size: 15px;
}
.title:hover {
  color: var(--primary);
  text-decoration: none;
}
.title small {
  display: block;
  margin-top: 2px;
}
i {
  display: grid;
  place-items: center;
  background: #eff0ff;
  color: var(--primary);
  flex: none;
  width: 40px;
  height: 40px;
  border-radius: 10px;
}
time,
.meta {
  font-size: 13px;
}
.actions {
  justify-content: flex-end;
  gap: 17px;
}
.delete {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  color: var(--muted);
  border-radius: 5px;
}
.delete:hover {
  color: #bc2d44;
  background: #fff2f3;
}
.empty {
  text-align: center;
  border-top: 1px solid var(--line);
  padding: 66px 18px;
}
.empty i {
  width: 68px;
  height: 68px;
  border-radius: 16px;
  margin: 0 auto 16px;
}
.empty .btn {
  margin-top: 20px;
  color: var(--primary);
}
@container workspace (max-width: 860px) {
  .row {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 6px 12px;
  }
  .head {
    display: none;
  }
  .meta {
    grid-column: 1;
    grid-row: 2;
  }
  time {
    grid-column: 2;
    grid-row: 2;
    text-align: right;
  }
}
@container workspace (max-width: 590px) {
  h1 {
    font-size: 22px;
  }
  .top,
  .tools {
    width: 100%;
  }
  .tools .btn {
    flex: 1;
  }
  .row,
  .card header {
    padding: 15px;
  }
  .title,
  .actions {
    grid-column: 1/-1;
  }
  .actions {
    justify-content: space-between;
    margin-top: 8px;
  }
  form {
    width: 100%;
  }
}
</style>
