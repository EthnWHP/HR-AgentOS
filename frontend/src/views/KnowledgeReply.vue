<script setup lang="ts">
import { computed, ref } from 'vue'
import { BookOpenText, ChevronDown, RotateCcw, Sparkles } from 'lucide-vue-next'
import type { KnowledgeMessage } from '../api'

const props = defineProps<{
  content: string
  context: KnowledgeMessage['context']
  agent?: boolean
  unsaved?: boolean
  retryable: boolean
}>()
const emit = defineEmits<{ retry: [] }>()
const details = ref<HTMLDetailsElement>()
const sources = computed(() => props.context.sources ?? [])
const status = computed(() => {
  if (props.unsaved) return '保存失败'
  return {
    processing: props.context.sources ? '正在生成' : '正在检索',
    complete: props.agent ? '已回答' : '已保存',
    empty: '未收到正文',
    interrupted: '连接中断',
    partial: '仅收到部分正文',
    failed: '回答失败',
  }[props.context.status]
})
const failed = computed(
  () => props.unsaved || !['complete', 'processing'].includes(props.context.status),
)
const ranking = computed(() => {
  if (props.context.rerank_enabled) {
    const model = props.context.rerank_model
    if (model === 'local') return '本地模拟重排得分'
    return model ? model + ' · 重排得分' : '重排得分'
  }
  return props.context.rerank_status === 'fallback' ? '融合得分（重排失败）' : '融合得分'
})

// 只把指向真实来源序号的 [n] 渲染为按钮。模型文本和文档正文始终使用纯文本插值。
const fragments = computed(() =>
  props.content.split(/(\[\d{1,2}\])/g).map((text) => {
    const number = Number(/^\[(\d+)\]$/.exec(text)?.[1])
    return { text, number: sources.value[number - 1] ? number : 0 }
  }),
)
function reveal(number: number) {
  if (!details.value) return
  details.value.open = true
  details.value.querySelectorAll<HTMLElement>('.source')[number - 1]?.focus()
}
</script>

<template>
  <article class="answer">
    <header>
      <Sparkles :size="16" />
      <b>制度助手</b>
      <span class="status" :class="{ failed, pending: context.status === 'processing' }">{{
        status
      }}</span>
    </header>
    <div class="content" :class="{ general: context.used_kb === false }">
      <template v-for="(part, index) in fragments" :key="index"
        ><button
          v-if="part.number"
          class="cite"
          :aria-label="'查看来源 ' + part.number"
          @click="reveal(part.number)"
        >
          {{ part.text }}</button
        ><template v-else>{{ part.text }}</template></template
      >
    </div>
    <div v-if="failed" class="warning" role="alert">
      <span>{{ context.error || (unsaved ? '回答未写入历史，请先复制需要保留的内容。' : status) }}</span>
      <button v-if="retryable" type="button" @click="emit('retry')"><RotateCcw :size="13" />重试</button>
    </div>
    <details ref="details" v-if="sources.length">
      <summary>
        <BookOpenText :size="16" />参考来源（{{ sources.length }}）<span>{{ ranking }}</span
        ><ChevronDown :size="16" />
      </summary>
      <div
        class="source"
        v-for="(source, i) in sources"
        :key="source.document_id + ':' + source.chunk_index"
        tabindex="-1"
      >
        <div>
          <b>[{{ i + 1 }}] {{ source.file_name }}</b>
          <span>第 {{ source.chunk_index + 1 }} 块</span>
          <strong>{{ source.score.toFixed(4) }}</strong>
        </div>
        <p v-if="source.text" class="excerpt">{{ source.text }}</p>
        <p v-else class="shared">公开库来源，仅显示出处。</p>
        <small>文档 ID　{{ source.document_id }}</small>
      </div>
    </details>
    <small v-else-if="context.used_kb === false && content"
      >参考来源 0 条 · 通用模型回答，请核对制度原文。</small
    >
  </article>
</template>

<style scoped>
.answer {
  overflow-wrap: anywhere;
}
header,
summary,
.source div,
.warning,
.warning button {
  display: flex;
  align-items: center;
  gap: 8px;
}
header svg,
summary,
.cite,
strong {
  color: var(--primary);
}
header .status,
small,
.source span,
summary span {
  font-size: 12px;
  font-weight: 400;
  color: var(--muted);
}
header .status.failed {
  color: #ad2642;
}
header .status.pending {
  color: var(--primary);
}
.content,
.excerpt {
  line-height: 1.85;
  white-space: pre-wrap;
}
.content:not(:empty) {
  margin-top: 8px;
  font-size: 15px;
}
.general:not(:empty) {
  padding: 10px 14px;
  border-left: 3px solid #d88e1d;
  background: #fff9ed;
}
.cite {
  font-weight: 600;
  padding: 0 2px;
}
.cite:hover {
  text-decoration: underline;
}
details {
  margin-top: 10px;
  border-radius: 9px;
  background: var(--bg);
  padding: 0 14px;
}
summary {
  padding: 10px 0;
  font-size: 13px;
  font-weight: 550;
  cursor: pointer;
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
summary span {
  margin-left: auto;
}
details[open] summary svg:last-child {
  transform: rotate(180deg);
}
.source {
  padding: 12px 0;
  border-top: 1px solid var(--line);
  font-size: 13px;
}
.source:focus {
  outline: 2px solid #9e9beb;
  outline-offset: 4px;
  border-radius: 6px;
}
.source div {
  flex-wrap: wrap;
}
strong {
  margin-left: auto;
  font-weight: 550;
}
.excerpt,
.shared {
  margin: 6px 0;
  color: #42526a;
}
small {
  display: block;
  margin-top: 6px;
}
.warning {
  color: #a6293b;
  font-size: 13px;
  margin-top: 8px;
}
.warning button {
  border: 1px solid #f3cbd2;
  border-radius: 6px;
  padding: 4px 10px;
  white-space: nowrap;
}
</style>
