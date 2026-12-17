<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { History, Trash2 } from 'lucide-vue-next'
import { api, ApiError, type KnowledgeBase, type KnowledgeConversation, type Page } from '../api'
import KnowledgePager from './KnowledgePager.vue'

type Conversation = Pick<KnowledgeConversation, 'id' | 'title' | 'updated_at' | 'message_count'>
const props = defineProps<{
  current: string
  locked: boolean
  bases?: KnowledgeBase[]
  list?: (page: number, size: number) => Promise<Page<Conversation>>
}>()
const emit = defineEmits<{ open: [id: string]; removed: [id: string]; deleting: [value: boolean] }>()
const filter = ref('')
const history = ref<Conversation[]>([])
const busy = ref(false)
const error = ref('')
const total = ref(0)
const page = ref(1)
const size = 10
const date = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
let revision = 0

async function load(target = 1) {
  const version = ++revision
  error.value = ''
  busy.value = true
  try {
    const data = props.list
      ? await props.list(target, size)
      : await api.listKnowledgeConversations(target, size, filter.value || undefined)
    if (version !== revision) return
    history.value = data.items
    page.value = target
    total.value = data.total
  } catch (e) {
    if (version === revision) error.value = e instanceof ApiError ? e.message : '会话列表读取失败'
  } finally {
    if (version === revision) busy.value = false
  }
}

async function remove(id: string) {
  if (busy.value || props.locked) return
  busy.value = true
  emit('deleting', true)
  error.value = ''
  try {
    await api.deleteConversation(id)
    emit('removed', id)
    history.value = history.value.filter((item) => item.id !== id)
    await load(history.value.length ? page.value : Math.max(1, page.value - 1))
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '删除会话失败，请重试'
    busy.value = false
  } finally {
    emit('deleting', false)
  }
}

onMounted(() => load())
defineExpose({ load })
</script>

<template>
  <aside class="card">
    <h2><History :size="17" />历史会话</h2>
    <slot />
    <select
      v-if="bases"
      aria-label="筛选会话知识库"
      v-model="filter"
      :disabled="locked || busy"
      @change="load()"
    >
      <option value="">全部知识库</option>
      <option v-for="base in bases" :key="base.id" :value="base.id">
        {{ base.name }}{{ base.is_owner ? '' : ' · 公开库 ' + base.id.slice(0, 6) }}
      </option>
    </select>
    <p v-if="error" class="error" role="alert">{{ error }} <button @click="load()">重新加载</button></p>
    <p v-else-if="!history.length">{{ busy ? '正在加载…' : '暂无会话' }}</p>
    <div v-else class="history">
      <div v-for="item in history" :key="item.id" :class="{ active: item.id === current }">
        <button
          class="open"
          :title="item.title"
          :aria-pressed="item.id === current"
          :disabled="locked || busy"
          @click="emit('open', item.id)"
        >
          <b>{{ item.title }}</b>
          <small>{{ date.format(new Date(item.updated_at)) }} · {{ item.message_count }} 条消息</small>
        </button>
        <button
          class="delete"
          aria-label="删除会话"
          :title="'立即删除「' + item.title + '」，不可恢复'"
          :disabled="locked || busy"
          @click="remove(item.id)"
        >
          <Trash2 :size="15" />
        </button>
      </div>
    </div>
    <KnowledgePager
      label="会话"
      :page="page"
      :size="size"
      :total="total"
      :disabled="busy || locked"
      @change="load"
    />
  </aside>
</template>

<style scoped>
aside {
  min-width: 0;
  padding: 18px 14px;
}
h2 {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
}
select {
  margin: 14px 0;
  font-size: 13px;
}
.history {
  max-height: clamp(290px, 58dvh, 680px);
  overflow: auto;
}
.history div {
  display: flex;
  align-items: center;
  border-radius: 8px;
}
.history div:hover {
  background: var(--bg);
}
.history div.active {
  background: #efefff;
  color: var(--primary);
}
.open {
  min-width: 0;
  text-align: left;
  flex: 1;
  padding: 10px 0 10px 11px;
}
.open b {
  display: block;
  font-weight: 550;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.open small {
  display: block;
  color: var(--muted);
  font-size: 12px;
  margin-top: 4px;
}
.delete {
  padding: 10px;
  display: grid;
  place-items: center;
  color: var(--muted);
}
.delete:hover {
  color: #aa2038;
}
p {
  text-align: center;
  color: var(--muted);
  font-size: 13px;
  padding: 16px 0;
}
p.error {
  color: #a6293b;
}
.error button {
  text-decoration: underline;
}
@container workspace (max-width: 780px) {
  .history {
    max-height: 220px;
  }
}
</style>
