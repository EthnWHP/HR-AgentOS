<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { X } from 'lucide-vue-next'
import { api, ApiError, type DocumentChunk, type KnowledgeDocument } from '../api'
import KnowledgePager from './KnowledgePager.vue'

const props = defineProps<{ doc: KnowledgeDocument }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
const body = ref<HTMLElement>()
const size = 10
const page = ref(1)
const total = ref(props.doc.chunk_count)
const chunks = ref<DocumentChunk[]>([])
const busy = ref(false)
const error = ref('')

async function load(to: number) {
  page.value = to
  busy.value = true
  error.value = ''
  try {
    const data = await api.listChunks(props.doc.id, to, size)
    chunks.value = data.items
    total.value = data.total
    if (body.value) body.value.scrollTop = 0
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '读取分块失败'
  } finally {
    busy.value = false
  }
}
onMounted(() => {
  dialog.value?.showModal()
  void load(1)
})
</script>

<template>
  <dialog ref="dialog" aria-labelledby="preview-title" @close="emit('close')">
    <header>
      <div>
        <h2 id="preview-title">分块预览</h2>
        <p>
          {{ doc.file_name }} · 共 {{ total }} 块 ·
          {{ doc.embedding_model === 'demo' ? '离线演示' : doc.embedding_model }}
        </p>
      </div>
      <button aria-label="关闭预览" @click="dialog?.close()"><X :size="20" /></button>
    </header>
    <section ref="body">
      <p v-if="busy" role="status">正在读取分块…</p>
      <div v-else-if="error" class="error" role="alert">
        {{ error }} <button @click="load(page)">重试</button>
      </div>
      <p v-else-if="!chunks.length">暂无可预览的分块</p>
      <article v-else v-for="item in chunks" :key="item.chunk_index">
        <h3>
          第 {{ item.chunk_index + 1 }} 块 <span>{{ item.content.length }} 字符</span>
        </h3>
        <div>{{ item.content }}</div>
      </article>
    </section>
    <KnowledgePager label="分块" v-bind="{ page, size, total }" :disabled="busy" @change="load" />
  </dialog>
</template>

<style scoped>
dialog {
  width: min(780px, 95%);
  border: none;
  border-radius: 14px;
  color: var(--text);
  padding: 0;
  overflow-wrap: anywhere;
}
dialog[open] {
  display: flex;
  flex-direction: column;
  max-height: 88dvh;
}
dialog::backdrop {
  background: #1b264a55;
}
header,
h3 {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
header {
  padding: 18px 22px;
  align-items: flex-start;
  border-bottom: 1px solid var(--line);
}
h2 {
  font-size: 18px;
}
h3 {
  font-size: 14px;
  color: var(--primary);
  margin-bottom: 8px;
}
p,
span {
  font-size: 13px;
  color: var(--muted);
  font-weight: 400;
}
section {
  overflow: auto;
  background: var(--bg);
  padding: 16px;
}
article {
  background: white;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 16px;
}
article + article {
  margin-top: 14px;
}
article div {
  white-space: pre-wrap;
  line-height: 1.8;
}
</style>
