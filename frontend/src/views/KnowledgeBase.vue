<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  BookOpen,
  Folder,
  FolderOpen,
  Globe2,
  LockKeyhole,
  MessagesSquare,
  Pencil,
  Plus,
  Search,
  Trash2,
  X,
} from 'lucide-vue-next'
import { api, ApiError, type KnowledgeBase, type KnowledgeInput, type KnowledgePage } from '../api'
import { notificationRevision } from '../api/activity'
import KnowledgePager from './KnowledgePager.vue'
import KnowledgeDocuments from './KnowledgeDocuments.vue'
import KnowledgeSearch from './KnowledgeSearch.vue'

const size = 10
const route = useRoute()
const target = computed(() => (typeof route.query.kb_id === 'string' ? route.query.kb_id : ''))
let appliedId: string | undefined
const catalog = ref<KnowledgePage>()
const selected = ref<KnowledgeBase>()
const canManage = computed(() => selected.value?.is_owner && selected.value.can_manage)
const keyword = ref('')
const search = ref('')
const loading = ref(false)
const saving = ref(false)
const uploading = ref(false)
const locked = computed(() => loading.value || saving.value || uploading.value)
const message = ref('')
const error = ref('')
const editor = ref<HTMLDialogElement>()
const editing = ref<KnowledgeBase>()
const input = ref<KnowledgeInput>({ name: '', is_public: false, is_searchable: true })
const formError = ref('')
let key = ''

async function load(page = 1, preferredId?: string, locate = false) {
  loading.value = true
  error.value = ''
  try {
    const first = await api.listKnowledgeBases(page, size, search.value)
    let data = first
    const lastPage = Math.max(1, Math.ceil(data.total / size))
    // 只在活动或通知指定目标时跨页查找，不提前加载其他库的文档。
    if (locate && preferredId) {
      while (!data.items.some((item) => item.id === preferredId)) {
        if (target.value !== preferredId) return
        if (page >= lastPage) {
          catalog.value = first
          error.value = '该知识库已删除或无权访问'
          return
        }
        data = await api.listKnowledgeBases(++page, size, '')
      }
    }
    if (appliedId !== target.value) return
    if (page > lastPage) {
      await load(lastPage)
      return
    }
    catalog.value = data
    selected.value = data.items.find((item) => item.id === preferredId) ?? data.items[0]
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '读取知识库失败'
  } finally {
    loading.value = false
  }
}
// 先完成正在进行的上传、保存，再处理最新一次跳转。
watch(
  [target, locked],
  ([id, busy]) => {
    if (busy || id === appliedId) return
    appliedId = id
    selected.value = undefined
    keyword.value = search.value = message.value = ''
    void load(1, id, true)
  },
  { immediate: true },
)

function retry() {
  if (!selected.value && target.value && !search.value) return load(1, target.value, true)
  return load(catalog.value?.page, selected.value?.id)
}

function filter() {
  if (locked.value) return
  search.value = keyword.value.trim()
  message.value = ''
  void load()
}

function clearSearch() {
  keyword.value = ''
  filter()
}
function select(item: KnowledgeBase) {
  selected.value = item
  message.value = error.value = ''
}

function documentBusy(state: boolean) {
  uploading.value = state
  message.value = ''
}

function open(item?: KnowledgeBase) {
  editing.value = item
  key = crypto.randomUUID()
  input.value = {
    name: item?.name ?? '',
    is_public: item?.is_public ?? false,
    is_searchable: item?.is_searchable ?? true,
  }
  formError.value = ''
  message.value = ''
  editor.value?.showModal()
}

async function save() {
  if (locked.value || !input.value.name.trim()) return
  saving.value = true
  formError.value = ''
  try {
    const saved = await api.saveKnowledgeBase(
      { ...input.value, name: input.value.name.trim() },
      key,
      editing.value?.id,
    )
    editor.value?.close()
    message.value = editing.value ? '知识库设置已保存' : '知识库已创建'
    if (!editing.value) keyword.value = search.value = ''
    await load(editing.value ? catalog.value?.page : 1, saved.id)
  } catch (e) {
    formError.value = e instanceof ApiError ? e.message : '保存失败，请重试'
  } finally {
    saving.value = false
  }
}

async function remove(item: KnowledgeBase) {
  if (
    locked.value ||
    !confirm('确定删除知识库「' + item.name + '」及其中的全部文档、原件、分块和向量？此操作无法撤销。')
  )
    return
  saving.value = true
  message.value = error.value = ''
  try {
    await api.deleteKnowledgeBase(item.id)
    if (item.is_owner && item.document_count) notificationRevision.value++
    message.value = '知识库已删除'
    selected.value = undefined
    if (catalog.value) {
      catalog.value = {
        ...catalog.value,
        items: catalog.value.items.filter((entry) => entry.id !== item.id),
        total: catalog.value.total - 1,
      }
    }
    await load(catalog.value?.page)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '删除失败，请重试'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <header class="top">
    <div>
      <h1>文档与知识库</h1>
      <p>按主题整理制度文档，预览分块并测试检索效果。</p>
    </div>
    <button v-if="catalog" class="btn primary" :disabled="locked" @click="open()">
      <Plus :size="18" />新建知识库
    </button>
  </header>
  <div v-if="error" class="error" role="alert">
    {{ error }}
    <button :disabled="locked" @click="retry">重新加载</button>
  </div>
  <div v-else-if="message" class="note" role="status">{{ message }}</div>

  <div class="layout">
    <aside class="card">
      <h2>
        知识库 <small>{{ catalog?.total ?? 0 }}</small>
      </h2>
      <form class="filter" @submit.prevent="filter">
        <input
          type="search"
          v-model="keyword"
          aria-label="搜索知识库"
          placeholder="搜索知识库"
          maxlength="100"
          :disabled="locked"
          @input="!keyword && search && filter()"
        />
        <button aria-label="按名称搜索" :disabled="locked"><Search :size="16" /></button>
      </form>
      <p v-if="loading" role="status">正在加载…</p>
      <p v-else-if="!catalog?.items.length">{{ search ? '未找到匹配的知识库' : '暂无知识库' }}</p>
      <div v-else class="catalog">
        <button
          v-for="item of catalog.items"
          :key="item.id"
          :aria-pressed="selected?.id === item.id"
          :disabled="locked"
          @click="select(item)"
        >
          <FolderOpen v-if="selected?.id === item.id" :size="19" /><Folder v-else :size="19" />
          <span
            ><b>{{ item.name }}</b>
            <small
              >{{ item.document_count }} 份文档 · {{ item.is_public ? '公开' : '私有'
              }}{{ !item.is_searchable ? ' · 已停用检索' : !item.is_owner ? ' · 仅检索' : '' }}</small
            >
          </span>
        </button>
      </div>
      <KnowledgePager
        v-if="catalog"
        label="知识库"
        v-bind="{ page: catalog.page, size, total: catalog.total }"
        :disabled="locked"
        @change="load"
      />
    </aside>

    <section v-if="selected && catalog" :key="selected.id" class="workspace">
      <div class="card">
        <div class="head">
          <div>
            <h2>{{ selected.name }}</h2>
            <div class="tags">
              <component :is="selected.is_public ? Globe2 : LockKeyhole" :size="14" />{{
                selected.is_public ? '公开' : '私有'
              }}
              <i />{{ selected.is_searchable ? '允许检索' : '已停用检索' }}
              <template v-if="selected.is_owner"><i />{{ selected.document_count }} 份文档</template>
            </div>
          </div>
          <div v-if="canManage || selected.is_searchable" class="tools">
            <RouterLink
              v-if="selected.is_searchable"
              :to="{ path: '/knowledge/ask', query: { kb_id: selected.id } }"
            >
              <MessagesSquare :size="16" />在此库提问
            </RouterLink>
            <button v-if="canManage" :disabled="locked" aria-label="编辑知识库" @click="open(selected)">
              <Pencil :size="15" />编辑
            </button>
            <button
              v-if="canManage"
              :disabled="locked"
              aria-label="删除知识库"
              @click="remove(selected)"
            >
              <Trash2 :size="15" />删除
            </button>
          </div>
        </div>
        <KnowledgeDocuments
          v-if="selected.is_owner"
          :base-id="selected.id"
          :model="catalog.embedding_model"
          :disabled="loading || saving"
          @count="selected.document_count = $event"
          @busy="documentBusy"
        />
        <p v-else class="info">
          这是其他用户的公开知识库。检索仅显示来源与分数，无法查看原文或管理文件。
        </p>
      </div>
      <KnowledgeSearch
        :key="selected.document_count + ':' + selected.is_searchable"
        :base-id="selected.id"
        :owner="selected.is_owner"
        :searchable="selected.is_searchable"
        :model="catalog.embedding_model"
      />
    </section>
    <section v-else-if="!loading && catalog" class="card empty">
      <span><BookOpen :size="30" /></span>
      <h2 v-if="catalog.items.length">请从目录中选择知识库</h2>
      <h2 v-else>{{ search ? '没有符合条件的知识库' : '还没有知识库' }}</h2>
      <button v-if="search" class="btn" @click="clearSearch">清除筛选</button>
      <p v-else-if="!catalog.items.length">从新建知识库开始，上传制度文档后即可预览内容。</p>
    </section>
  </div>

  <dialog ref="editor" aria-labelledby="editor-title" @cancel="saving && $event.preventDefault()">
    <form @submit.prevent="save">
      <div class="title">
        <h2 id="editor-title">{{ editing ? '编辑知识库' : '新建知识库' }}</h2>
        <button type="button" aria-label="关闭" :disabled="saving" @click="editor?.close()">
          <X :size="18" />
        </button>
      </div>
      <label for="base-name">知识库名称</label>
      <input
        id="base-name"
        v-model="input.name"
        placeholder="例如，新员工入职制度"
        maxlength="100"
        required
        autofocus
        :disabled="saving"
      />
      <label><input type="checkbox" v-model="input.is_public" :disabled="saving" />公开知识库</label>
      <p>公开后，其他登录用户可通过检索使用文档内容，但无法预览分块。</p>
      <label><input type="checkbox" v-model="input.is_searchable" :disabled="saving" />允许检索</label>
      <p>关闭后，包括所有者在内的所有人都无法检索此库。</p>
      <div v-if="formError" class="error" role="alert">{{ formError }}</div>
      <div class="actions">
        <button type="button" class="btn" :disabled="saving" @click="editor?.close()">取消</button>
        <button class="btn primary" :disabled="saving || !input.name.trim()">
          {{ saving ? '保存中…' : editing ? '保存修改' : '创建知识库' }}
        </button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.top,
.head,
.tags,
.tools,
.tools button,
.title,
.actions,
label,
aside h2 {
  display: flex;
  align-items: center;
  gap: 8px;
}
.top,
.head,
.title {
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
  font-size: 18px;
  overflow-wrap: anywhere;
}
p,
small,
.tags {
  color: var(--muted);
}
p {
  margin-top: 5px;
}
.error,
.note {
  margin: 0 0 14px;
}
.error button {
  text-decoration: underline;
  margin-left: 8px;
}
.note {
  background: #e7f7f1;
  color: #157256;
  padding: 10px 14px;
  border-radius: 8px;
}
.layout {
  display: grid;
  grid-template-columns: 270px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
aside {
  padding: 18px 12px 12px;
}
aside h2,
aside p {
  padding: 0 8px;
  font-size: 16px;
}
aside p {
  font-size: 14px;
  text-align: center;
  padding-bottom: 18px;
}
aside h2 small {
  font-weight: 500;
  font-size: 12px;
  background: var(--bg);
  border-radius: 5px;
  padding: 1px 7px;
}
.filter {
  position: relative;
  margin: 14px 6px 16px;
}
.filter input {
  padding: 8px 38px 8px 12px;
}
.filter button {
  position: absolute;
  right: 0;
  top: 0;
  height: 100%;
  display: grid;
  place-items: center;
  width: 40px;
  color: var(--muted);
}
.catalog {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 4px;
}
.catalog button {
  display: flex;
  gap: 12px;
  text-align: left;
  padding: 12px;
  border-radius: 8px;
}
.catalog button:hover {
  background: var(--bg);
}
.catalog button[aria-pressed='true'] {
  color: var(--primary);
  background: #f0efff;
}
.catalog svg {
  flex: none;
  margin-top: 2px;
}
.catalog span {
  min-width: 0;
}
.catalog b {
  font-size: 15px;
  display: block;
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
}
.catalog small {
  font-size: 12px;
  display: block;
  margin-top: 3px;
}
.workspace {
  display: grid;
  gap: 16px;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
}
.head {
  padding: 20px 24px;
  border-bottom: 1px solid var(--line);
  gap: 18px;
}
.tags {
  font-size: 13px;
  margin-top: 6px;
  gap: 6px;
  flex-wrap: wrap;
}
.tags i {
  background: var(--line);
  width: 4px;
  height: 4px;
  border-radius: 50%;
  margin: 0 3px;
}
.tools {
  gap: 16px;
  flex-wrap: wrap;
}
.tools a {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-weight: 550;
  white-space: nowrap;
}
.tools button {
  white-space: nowrap;
  gap: 5px;
  color: var(--muted);
  padding: 6px 0;
}
.tools button:hover {
  color: var(--primary);
}
.tools button:last-child:hover {
  color: #aa2038;
}
.info {
  padding: 24px;
  margin: 0;
  overflow-wrap: anywhere;
}
.empty {
  text-align: center;
  padding: 80px 20px;
}
.empty span {
  display: inline-grid;
  place-items: center;
  width: 64px;
  height: 64px;
  background: #f0efff;
  color: var(--primary);
  border-radius: 18px;
  margin-bottom: 18px;
}
.empty button {
  margin-top: 18px;
}
dialog {
  border: none;
  width: min(440px, 94%);
  border-radius: 14px;
  padding: 24px;
  color: var(--text);
}
dialog::backdrop {
  background: #1b264a55;
}
label {
  font-weight: 550;
  margin: 20px 0 6px;
}
input[type='checkbox'] {
  width: 16px;
  height: 16px;
  accent-color: var(--primary);
  margin: 0;
}
dialog p {
  font-size: 13px;
  margin-left: 24px;
}
dialog .error {
  margin-top: 16px;
}
.actions {
  justify-content: flex-end;
  margin-top: 24px;
}
@media (max-width: 820px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 14px;
  }
  .catalog {
    max-height: 178px;
    overflow: auto;
  }
  .head {
    padding: 16px;
    flex-wrap: wrap;
    gap: 8px;
  }
  .top {
    flex-wrap: wrap;
  }
}
@media (max-width: 520px) {
  h1 {
    font-size: 22px;
  }
  .top p {
    display: none;
  }
}
</style>
