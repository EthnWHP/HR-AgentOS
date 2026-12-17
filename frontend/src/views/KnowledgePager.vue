<script setup lang="ts">
import { computed } from 'vue'
import { ChevronLeft, ChevronRight } from 'lucide-vue-next'

const props = defineProps<{
  label: string
  page: number
  size: number
  total: number
  disabled?: boolean
}>()
const emit = defineEmits<{ change: [page: number] }>()
const pages = computed(() => Math.ceil(props.total / props.size))
</script>

<template>
  <div v-if="pages > 1" class="pager">
    <button
      :aria-label="label + '上一页'"
      :disabled="disabled || page <= 1"
      @click="emit('change', page - 1)"
    >
      <ChevronLeft :size="17" />
    </button>
    {{ page }} / {{ pages }}
    <button
      :aria-label="label + '下一页'"
      :disabled="disabled || page >= pages"
      @click="emit('change', page + 1)"
    >
      <ChevronRight :size="17" />
    </button>
  </div>
</template>

<style scoped>
.pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 12px 0;
  color: var(--muted);
  font-size: 13px;
}
button {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 7px;
  border: 1px solid var(--line);
  background: white;
}
button:hover:enabled {
  color: var(--primary);
  border-color: currentColor;
}
</style>
