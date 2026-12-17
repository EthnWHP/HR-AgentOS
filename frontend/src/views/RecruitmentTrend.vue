<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChartNoAxesColumn } from 'lucide-vue-next'
import type { Day } from '../api/stats'
import TrendLine from './TrendLine.vue'

const props = defineProps<{ points: Day[] }>()
const series = [
  { key: 'jobs', label: '新增岗位' },
  { key: 'resumes', label: '简历评价' },
] as const
const active = ref<number>()
const current = computed(() => (active.value == null ? undefined : props.points[active.value]))
const maximum = computed(() =>
  Math.max(0, ...props.points.flatMap((p) => [p.jobs ?? 0, p.resumes ?? 0])),
)
// 坐标刻度必须是整数。小样本的 1 条不应显示为 0.25、0.5 等分数刻度。
const step = computed(() => Math.max(1, Math.ceil(maximum.value / 4)))
const ticks = computed(() => Math.max(1, Math.ceil(maximum.value / step.value)))
const ceiling = computed(() => ticks.value * step.value)
const missing = computed(() => series.filter((s) => props.points.some((p) => p[s.key] == null)))
const curves = computed(() => series.map((s) => ({ ...s, values: props.points.map((p) => p[s.key]) })))
const coincident = computed(() => props.points.every((p) => p.jobs === p.resumes))
// 三个周期都包含首尾日。手机上收起隔列的日期标签，仍可选中任意一天。
const labels = computed(() =>
  Array.from({ length: 7 }, (_, i) => Math.round(((props.points.length - 1) * i) / 6)),
)
function move(event: KeyboardEvent, offset: number) {
  const el = event.currentTarget as HTMLElement
  const target = offset > 0 ? el.nextElementSibling : el.previousElementSibling
  if (target instanceof HTMLElement) target.focus()
}
</script>

<template>
  <section class="card trend" data-testid="stat-trend" aria-label="招聘趋势">
    <header>
      <h2>招聘趋势</h2>
      <div class="legend">
        <span v-for="s in series" :key="s.key"
          ><i :class="s.key" />{{ s.label }}{{ missing.includes(s) ? '不可用' : '' }}</span
        >
      </div>
    </header>
    <div v-if="!maximum" class="empty">
      <ChartNoAxesColumn :size="30" />
      {{
        missing.length === 2
          ? '招聘趋势暂不可用'
          : missing.length
            ? '可用指标本期暂无新增'
            : '本期暂无新增岗位或简历评价'
      }}
    </div>
    <div v-else class="plot">
      <div class="scale" aria-hidden="true">
        <span v-for="n in ticks + 1" :key="n">{{ ceiling - (n - 1) * step }}</span>
      </div>
      <div class="grid" :class="{ coincident, dense: points.length > 7 }">
        <div class="lines"><i v-for="n in ticks + 1" :key="n" /></div>
        <TrendLine
          v-for="s in curves"
          :key="s.key"
          :class="s.key"
          :values="s.values"
          :ceiling="ceiling"
        />
        <div class="targets" role="group" aria-label="按左右方向键查看每日数据">
          <div
            v-for="(p, i) in points"
            :key="p.date"
            class="group"
            role="img"
            :class="{ selected: i === active }"
            :aria-label="
              p.date + '，岗位 ' + (p.jobs ?? '不可用') + '，简历评价 ' + (p.resumes ?? '不可用')
            "
            :tabindex="i === (active ?? points.length - 1) ? 0 : -1"
            @pointerenter="active = i"
            @pointerleave="active = undefined"
            @focus="active = i"
            @blur="active = undefined"
            @keydown.left.prevent="move($event, -1)"
            @keydown.right.prevent="move($event, 1)"
          >
            <template v-for="s in series" :key="s.key">
              <i
                v-if="p[s.key] != null && (points.length === 7 || i === active)"
                :class="s.key"
                :style="{ bottom: (p[s.key]! / ceiling) * 100 + '%' }"
              />
            </template>
            <span v-if="labels.includes(i)" :class="{ secondary: labels.indexOf(i) % 2 === 1 }">{{
              p.date.slice(5).replace('-', '/')
            }}</span>
          </div>
        </div>
        <footer
          v-if="current && active != null"
          :class="{ flip: active >= (points.length - 1) / 2 }"
          :style="{ left: (active / (points.length - 1)) * 100 + '%' }"
        >
          {{ current.date }}
          <div v-for="s in series" :key="s.key">
            <i :class="s.key" />{{ s.label }} {{ current[s.key] ?? '不可用' }}
          </div>
        </footer>
      </div>
    </div>
  </section>
</template>

<style scoped>
.trend {
  min-width: 0;
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
}
header,
.legend,
.legend span,
.plot,
.targets,
.empty,
footer div {
  display: flex;
  align-items: center;
}
header {
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 18px;
}
h2 {
  font-size: 16px;
  font-weight: 650;
}
.legend,
footer {
  gap: 17px;
  font-size: 12px;
  color: var(--muted);
}
.legend i {
  width: 14px;
  height: 3px;
  border-radius: 5px;
  background: currentColor;
  margin-right: 7px;
}
.jobs {
  color: #12b49f;
}
.resumes {
  color: #5c59ed;
}
.empty {
  flex: 1;
  min-height: 175px;
  justify-content: center;
  flex-direction: column;
  gap: 10px;
  color: var(--muted);
  font-size: 13px;
}
.empty svg {
  color: #a2aec1;
}
.plot {
  height: 220px;
  padding: 12px 14px 28px 0;
  gap: 12px;
  font-size: 11.5px;
  color: var(--muted);
  align-items: stretch;
}
.scale,
.lines {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}
.scale {
  margin-block: -0.775em;
  min-width: 18px;
  text-align: right;
}
.grid {
  flex: 1;
  min-width: 0;
  position: relative;
}
.lines,
.grid svg,
.targets {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}
.grid svg {
  stroke-width: 2.6;
}
.dense svg {
  stroke-width: 1.8;
}
.coincident svg.resumes {
  stroke-dasharray: 6 8;
}
.lines i {
  border-top: 1px dashed #e7ebf3;
}
.lines i:last-child {
  border-top-style: solid;
}
.group {
  --at: 50%;
  position: relative;
  flex: 1;
  min-width: 0;
  height: 100%;
  outline-offset: -1px;
}
.group:first-child {
  --at: 0%;
  flex: 0.5;
}
.group:last-child {
  --at: 100%;
  flex: 0.5;
}
.selected::before {
  content: '';
  position: absolute;
  left: var(--at);
  height: 100%;
  border-left: 1px dashed #a9b4cf;
}
.group i,
.group span {
  position: absolute;
  left: var(--at);
  pointer-events: none;
}
.group i {
  width: 9px;
  height: 9px;
  border: 2px solid;
  border-radius: 50%;
  background: white;
  transform: translate(-50%, 50%);
}
.selected i {
  background: currentColor;
  border-color: white;
  width: 12px;
  height: 12px;
}
.group span {
  top: calc(100% + 9px);
  transform: translateX(-50%);
  white-space: nowrap;
}
.group:last-child span {
  transform: translateX(-65%);
}
footer {
  position: absolute;
  top: 4px;
  z-index: 1;
  padding: 9px 13px;
  border-radius: 9px;
  background: #1f2e48;
  color: white;
  box-shadow: 0 5px 16px #12213a1a;
  pointer-events: none;
  transform: translateX(10px);
  white-space: nowrap;
}
footer.flip {
  transform: translateX(calc(-100% - 10px));
}
footer div {
  margin-top: 4px;
  gap: 7px;
}
footer i {
  border-radius: 50%;
  width: 7px;
  height: 7px;
  background: currentColor;
}
@container (max-width: 970px) {
  .trend {
    padding: 17px;
  }
}
@container (max-width:806px) {
  .plot {
    height: 244px;
  }
}
@container (max-width:702px) {
  .trend {
    padding: 17px 16px;
  }
  h2 {
    font-size: 15px;
  }
  header {
    margin-bottom: 15px;
  }
  .legend {
    gap: 11px;
  }
  .plot {
    height: 183px;
  }
}
@container (max-width:430px) {
  .secondary {
    display: none;
  }
  .legend {
    font-size: 11px;
  }
  footer {
    font-size: 11px;
    padding: 7px;
  }
}
</style>
