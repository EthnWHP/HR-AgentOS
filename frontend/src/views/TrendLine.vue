<script setup lang="ts">
import { computed, useId } from 'vue'

// 大图传入共同的纵轴上限，卡片使用自己的数据范围。零值画在基线上，缺失不补零。
const props = defineProps<{ values: (number | null | undefined)[]; ceiling?: number }>()
const gradient = useId()
const curve = computed(() => {
  const numbers = props.values.filter((value) => value != null)
  if (numbers.length !== props.values.length || numbers.length < 2) return ''
  const top = props.ceiling ?? Math.max(1, ...numbers)
  const dx = 100 / (numbers.length - 1)
  const y = numbers.map((n) => 100 - (n / top) * 100)
  let path = 'M0,' + y[0]
  // 控制点与相邻采样点等高，曲线不会过冲至负数或超出实际峰值。
  for (let i = 1; i < y.length; i++) {
    const x = i * dx
    path += ` C${x - dx * 0.58},${y[i - 1]} ${x - dx * 0.42},${y[i]} ${x},${y[i]}`
  }
  return path
})
</script>

<template>
  <svg v-if="curve" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
    <defs>
      <linearGradient :id="gradient" x2="0" y2="1">
        <stop stop-color="currentColor" stop-opacity=".18" />
        <stop offset="1" stop-color="currentColor" stop-opacity=".01" />
      </linearGradient>
    </defs>
    <path :d="curve + 'V100H0Z'" :fill="'url(#' + gradient + ')'" />
    <path
      :d="curve"
      stroke="currentColor"
      stroke-linecap="round"
      fill="none"
      vector-effect="non-scaling-stroke"
    />
  </svg>
</template>

<style scoped>
svg {
  display: block;
  overflow: visible;
  pointer-events: none;
}
</style>
