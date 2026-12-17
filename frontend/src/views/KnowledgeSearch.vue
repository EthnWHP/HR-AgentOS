<script setup lang="ts">
import { ref } from 'vue'
import { Search } from 'lucide-vue-next'
import { api, ApiError, type SearchHit } from '../api'

const props = defineProps<{ baseId: string; owner: boolean; searchable: boolean; model: string }>()
const question = ref('')
const results = ref<SearchHit[]>()
const error = ref('')
const busy = ref(false)

function clearResults() {
  results.value = undefined
  error.value = ''
}

async function search() {
  if (!props.searchable || busy.value || !question.value.trim()) return
  busy.value = true
  clearResults()
  try {
    const { items } = await api.searchKnowledgeBase(props.baseId, question.value.trim())
    results.value = items
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '检索失败，请重试'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card">
    <h3><Search :size="17" />检索测试</h3>
    <p v-if="!searchable">此库已关闭检索。编辑知识库并开启「允许检索」后可使用。</p>
    <template v-else>
      <p>
        仅返回匹配的来源，不生成回答。{{
          model === 'demo' ? '离线演示使用本地模拟向量。' : '检索问题将发送至阿里云百炼生成向量。'
        }}
      </p>
      <form @submit.prevent="search">
        <input
          v-model="question"
          aria-label="检索问题"
          placeholder="例如，试用期满前需要提交哪些材料？"
          :disabled="busy"
          maxlength="500"
          @input="clearResults"
        />
        <button class="btn primary" :disabled="busy || !question.trim()">
          {{ busy ? '检索中…' : '开始检索' }}
        </button>
      </form>
      <div v-if="error" class="error" role="alert">{{ error }}</div>
      <div v-if="results" class="search-results" aria-live="polite">
        <p v-if="!results.length">未检索到匹配的分块，请检查文档处理状态或换个问题。</p>
        <article v-for="item of results" :key="item.document_id + ':' + item.chunk_index">
          <div>
            <b>{{ item.file_name }}</b><span>第 {{ item.chunk_index + 1 }} 块</span>
            <strong>相似度 {{ item.score.toFixed(4) }}</strong>
          </div>
          <p v-if="owner && item.content">{{ item.content }}</p>
          <small v-else>文档 ID　{{ item.document_id }}</small>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.card {
  padding: 20px 24px;
  overflow-wrap: anywhere;
}
h3,
form,
article div {
  display: flex;
  align-items: center;
  gap: 8px;
}
h3 {
  font-size: 16px;
}
h3 svg,
strong {
  color: var(--primary);
}
p,
small,
span {
  font-size: 13px;
  color: var(--muted);
  margin-top: 6px;
}
form,
.error,
.search-results {
  margin-top: 14px;
}
form input {
  min-width: 0;
}
article {
  padding: 14px 0;
  border-top: 1px solid var(--line);
}
article:last-child {
  padding-bottom: 0;
}
article div {
  flex-wrap: wrap;
}
article p {
  white-space: pre-wrap;
  color: var(--text);
  max-height: 13em;
  overflow: auto;
}
span {
  margin: 0;
}
strong {
  margin-left: auto;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
@media (max-width: 820px) {
  .card {
    padding: 16px;
  }
}
@media (max-width: 540px) {
  form {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>
