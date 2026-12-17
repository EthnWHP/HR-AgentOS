<script setup lang="ts">
import { isShowcase, shareUrl } from '../platform'
import { computed, ref } from 'vue'
import { Check, Link2 } from 'lucide-vue-next'
const props = defineProps<{ token: string }>()
const url = computed(() => shareUrl(props.token))
const copied = ref(false)

async function copy() {
  try {
    await navigator.clipboard.writeText(url.value)
    copied.value = true
  } catch {
    copied.value = false
    window.prompt('请手动复制答题链接', url.value)
  }
}
</script>

<template>
  <div class="share">
    <button
      type="button"
      aria-label="复制链接"
      :title="
        isShowcase ? '仅限本机同一浏览器体验，链接可能包含本地文件路径，请勿外发' : '复制公开答题链接'
      "
      @click="copy"
    >
      <Check v-if="copied" :size="15" /><Link2 v-else :size="15" />{{ copied ? '已复制' : '复制链接' }}
    </button>
  </div>
</template>

<style scoped>
.share {
  position: relative;
}
button {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--primary);
  white-space: nowrap;
}
button:hover {
  text-decoration: underline;
}
</style>
