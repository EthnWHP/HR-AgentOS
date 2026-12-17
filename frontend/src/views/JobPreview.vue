<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'

const props = defineProps<{ value: string; streaming: boolean }>()
const output = ref<HTMLElement>()
// 模型输出与人工编辑内容均视为不可信文本。预览只允许文字排版，不加载外部资源。
const markdown = new MarkdownIt({ html: false, breaks: true }).disable(['image', 'link', 'autolink'])
const rendered = computed(() => markdown.render(props.value))
watch(
  () => props.value,
  () => {
    if (props.streaming && output.value) output.value.scrollTop = output.value.scrollHeight
    else if (output.value) output.value.scrollTop = 0
  },
  { flush: 'post' },
)
</script>

<template>
  <pre v-if="streaming" ref="output" class="preview stream">{{ value }}</pre>
  <article v-else ref="output" class="preview" v-html="rendered" />
</template>

<style scoped>
.preview {
  position: absolute;
  inset: 0;
  overflow: auto;
  padding: 22px 26px;
  overflow-wrap: anywhere;
  font-size: 15px;
  line-height: 1.85;
}
.stream {
  margin: 0;
  white-space: pre-wrap;
  font-family: inherit;
}
.stream::after {
  content: '▍';
  color: var(--primary);
}
.preview :deep(:is(h1, h2, h3, h4)) {
  margin: 1.2em 0 0.35em;
  line-height: 1.5;
  font-size: 17px;
}
.preview :deep(h1) {
  font-size: 21px;
}
.preview :deep(:is(p, ul, ol)) {
  margin: 0.6em 0;
}
.preview :deep(:is(ul, ol)) {
  padding-left: 1.6em;
}
.preview :deep(:first-child) {
  margin-top: 0;
}
.preview :deep(pre) {
  white-space: pre-wrap;
}
.preview :deep(table) {
  border-collapse: collapse;
}
.preview :deep(:is(td, th)) {
  border: 1px solid var(--line);
  padding: 0.3em 0.65em;
}
.preview :deep(th) {
  background: var(--bg);
}
</style>
