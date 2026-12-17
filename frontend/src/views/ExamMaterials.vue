<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RefreshCw, X } from 'lucide-vue-next'
import { api, ApiError, type KnowledgeBase, type KnowledgeDocument, type Page } from '../api'
import KnowledgePager from './KnowledgePager.vue'

const selected = defineModel<string[]>({ required: true })
const bases = ref<KnowledgeBase[]>([])
const library = ref('')
const files = ref<Page<KnowledgeDocument>>()
const names = ref<Record<string, string>>({})
const error = ref('')
const loading = ref(false)

async function load(page = 1, refresh = false) {
  if (loading.value) return
  loading.value = true
  error.value = ''
  files.value = undefined
  try {
    if (refresh) {
      const mine: KnowledgeBase[] = []
      for (let p = 1; ; p++) {
        const data = await api.listKnowledgeBases(p, 100)
        mine.push(...data.items.filter((k) => k.is_owner))
        if (p * data.size >= data.total) break
      }
      bases.value = mine
      if (!mine.some((row) => row.id === library.value)) library.value = mine[0]?.id ?? ''
    }
    if (!library.value) return
    files.value = await api.listDocuments(library.value, page, 10)
    for (const doc of files.value.items) names.value[doc.id] = doc.file_name
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '材料读取失败，请刷新'
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await load(1, true)
  // 改卷时可能有其他库的材料。仅补读已选文件的名称，不加载正文。
  for (const id of selected.value) {
    if (names.value[id]) continue
    try {
      names.value[id] = (await api.getDocument(id)).file_name
    } catch {
      names.value[id] = '材料不可用 · ' + id.slice(0, 8)
    }
  }
})
</script>

<template>
  <section>
    <div class="head">
      <h3>
        出题材料 <small>已选 {{ selected.length }} / 10 份</small>
      </h3>
      <button type="button" aria-label="刷新出题材料" :disabled="loading" @click="load(1, true)">
        <RefreshCw :size="15" />刷新
      </button>
    </div>
    <select
      v-if="bases.length"
      v-model="library"
      aria-label="选择知识库"
      :disabled="loading"
      @change="load()"
    >
      <option v-for="base in bases" :key="base.id" :value="base.id">{{ base.name }}</option>
    </select>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="loading">正在加载材料…</p>
    <div v-else-if="files?.items.length" class="options">
      <label v-for="doc in files.items" :key="doc.id">
        <input
          type="checkbox"
          v-model="selected"
          :value="doc.id"
          :disabled="
            doc.processing_status !== 'completed' ||
            (selected.length >= 10 && !selected.includes(doc.id))
          "
        />
        <span>{{ doc.file_name }}</span>
        <small v-if="doc.processing_status !== 'completed'">{{
          doc.processing_status === 'processing' ? '处理中' : '处理失败'
        }}</small>
      </label>
    </div>
    <p v-else>
      {{ bases.length ? '这个知识库还没有文档。' : '还没有自己的知识库。'
      }}<RouterLink to="/knowledge" target="_blank">去上传文档</RouterLink>
    </p>
    <KnowledgePager
      v-if="files"
      label="出题材料"
      v-bind="{ page: files.page, total: files.total, size: files.size }"
      @change="load"
    />
    <div v-if="selected.length" class="chosen">
      <button
        type="button"
        v-for="id in selected"
        :key="id"
        :aria-label="'移除 ' + (names[id] ?? id)"
        @click="selected = selected.filter((item) => item !== id)"
      >
        <span>{{ names[id] ?? id.slice(0, 8) }}</span><X :size="14" />
      </button>
    </div>
    <p v-else class="caution">未选择材料，将仅依据出题要求生成。</p>
  </section>
</template>

<style scoped>
.head,
h3,
button,
label,
.chosen {
  display: flex;
  align-items: center;
  gap: 6px;
}
.head {
  justify-content: space-between;
}
h3 {
  font-size: 14px;
  font-weight: 600;
}
small,
p:not(.error),
.head button {
  color: var(--muted);
  font-size: 12px;
  font-weight: 400;
}
small,
.head button {
  white-space: nowrap;
}
p {
  margin-top: 8px;
}
small,
svg {
  flex: none;
}
select {
  margin-top: 8px;
  padding: 7px 10px;
}
.options {
  margin-top: 6px;
  max-height: 140px;
  overflow: auto;
}
label {
  padding: 6px 2px;
  cursor: pointer;
  font-size: 13px;
  overflow-wrap: anywhere;
}
label:has(:disabled) {
  color: var(--muted);
  cursor: not-allowed;
}
input {
  flex: none;
  margin: 0 3px 0 0;
  width: 15px;
  height: 15px;
  accent-color: var(--primary);
}
.chosen {
  flex-wrap: wrap;
  margin-top: 8px;
}
.chosen button {
  background: #eff0ff;
  color: var(--primary);
  font-size: 12px;
  padding: 5px 9px;
  border-radius: 6px;
  max-width: 100%;
}
.chosen span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
p.caution:not(.error) {
  color: #926319;
}
</style>
