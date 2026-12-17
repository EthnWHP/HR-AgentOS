<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Distribution } from '../api/stats'

const props = defineProps<{ distribution: Distribution | null }>()
const palette = { high: '#5c59ed', middle: '#12b49f', low: '#f6a338' }
const highlighted = ref<keyof typeof palette>()
const arcs = computed(() => {
  const data = props.distribution
  if (!data?.total) return []
  const nonempty = data.bands.filter((b) => b.count > 0)
  // 按原始份数分配弧长。只给非空档分隔，留白不超过最小一档的五分之一。
  const smallest = Math.min(...nonempty.map((b) => b.count))
  const gap = nonempty.length > 1 ? Math.min(0.64, (20 * smallest) / data.total) : 0
  let offset = 0
  return nonempty.map(({ key, count }) => {
    const length = (100 * count) / data.total
    const arc = { key, start: offset + gap / 2, length: length - gap }
    offset += length
    return arc
  })
})
</script>

<template>
  <section class="card scores" data-testid="stat-distribution" aria-label="简历评分分布">
    <header>
      <h2>简历评分分布</h2>
      <span title="各档占比 = 该档评价数 ÷ 本期评价总数">按最终得分</span>
    </header>
    <div v-if="distribution" class="visual">
      <div class="ring">
        <svg viewBox="0 0 184 184" aria-hidden="true" fill="none" stroke-width="23">
          <circle v-if="!distribution.total" cx="92" cy="92" r="75" stroke="#edf0f7" />
          <circle
            v-for="arc in arcs"
            :key="arc.key"
            cx="92"
            cy="92"
            r="75"
            pathLength="100"
            :stroke="palette[arc.key]"
            :stroke-dasharray="arc.length + ' ' + (100 - arc.length)"
            :stroke-dashoffset="-arc.start"
            :opacity="highlighted && highlighted !== arc.key ? 0.25 : 1"
          />
        </svg>
        <div class="center">
          <strong>{{ distribution.total.toLocaleString('zh-CN') }}</strong>
          {{ distribution.total ? '评价总数' : '暂无样本' }}
        </div>
      </div>
      <ul aria-label="各档评价份数和占本期总数的比例">
        <li
          v-for="band in distribution.bands"
          :key="band.key"
          :tabindex="band.count && arcs.length > 1 ? 0 : undefined"
          :aria-label="
            band.label +
            '，' +
            band.count +
            ' 份，' +
            (band.percent == null ? '暂无样本' : '占比 ' + band.percent + '%')
          "
          @pointerenter="highlighted = band.count ? band.key : undefined"
          @pointerleave="highlighted = undefined"
          @focus="highlighted = band.key"
          @blur="highlighted = undefined"
        >
          <i :style="{ background: palette[band.key] }" />
          <span
            >{{ band.label.split(' · ')[0] }}
            <small>{{ band.label.split(' · ')[1] }}</small>
          </span>
          <b>{{ band.count.toLocaleString('zh-CN') }}</b>
          <span class="percent">{{ band.percent == null ? '—' : band.percent + '%' }}</span>
        </li>
      </ul>
    </div>
    <p v-else>评分分布暂不可用</p>
  </section>
</template>

<style scoped>
.scores {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 20px 22px;
  font-size: 12px;
  color: var(--muted);
}
header,
.visual,
.center {
  display: flex;
  align-items: center;
}
header {
  justify-content: space-between;
  margin-bottom: 18px;
}
h2 {
  font-size: 16px;
  color: var(--text);
}
.visual,
p {
  flex: 1;
  min-height: 220px;
}
.visual {
  container-type: inline-size;
  justify-content: space-evenly;
  gap: clamp(12px, 1.5vw, 27px);
  flex-wrap: wrap;
}
p {
  display: grid;
  place-content: center;
}
.ring {
  position: relative;
  width: 45%;
  max-width: 198px;
}
svg {
  display: block;
  width: 100%;
  transform: rotate(-90deg);
}
circle {
  transition: opacity 0.2s;
}
.center {
  position: absolute;
  inset: 0;
  flex-direction: column;
  justify-content: center;
}
strong {
  color: var(--text);
  font-size: clamp(20px, 7cqi, 28px);
  letter-spacing: -0.7px;
  line-height: 1.3;
  max-width: 70%;
  overflow-wrap: anywhere;
}
ul {
  display: grid;
  gap: 20px;
  padding: 0;
  margin: 0;
  flex: 1;
  max-width: 250px;
}
li {
  display: grid;
  grid-template-columns: 8px minmax(40px, 1fr) auto auto;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text);
  outline-offset: 3px;
}
li i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
li b {
  font-weight: 600;
}
small {
  display: block;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.35;
}
.percent {
  min-width: 43px;
  text-align: right;
  font-size: 12px;
  color: var(--muted);
}
@container (max-width: 970px) {
  .scores {
    padding: 17px;
  }
}
@container (max-width: 806px) {
  .visual,
  p {
    min-height: 244px;
  }
}
@container (max-width: 702px) {
  .scores {
    padding: 17px 16px;
  }
  h2 {
    font-size: 15px;
  }
  header {
    margin-bottom: 15px;
  }
  .visual,
  p {
    min-height: 165px;
  }
}
@container (max-width: 365px) {
  ul {
    gap: 14px;
  }
  li {
    gap: 5px;
    font-size: 12px;
  }
  .percent {
    min-width: 36px;
    font-size: 11px;
  }
}
@container (max-width: 294px) {
  .ring {
    width: 134px;
  }
  ul {
    flex-basis: 93%;
    gap: 8px;
  }
  small {
    display: inline;
  }
}
</style>
