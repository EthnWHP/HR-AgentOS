<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { Bell, ChevronRight } from 'lucide-vue-next'
import { ApiError } from '../api'
import { activityApi, activityTarget, notificationRevision, type Notifications } from '../api/activity'

const route = useRoute()
const container = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const open = ref(false)
const data = ref<Notifications>()
const error = ref('')
const items = computed(() => data.value?.items.map((item) => ({ ...item, to: activityTarget(item) })))
const summary = computed(() => {
  if (error.value) return '暂不可用'
  if (!data.value) return '正在更新'
  if (data.value.unavailable.length) return '部分来源不可用'
  return data.value.total + ' 项'
})

let sequence = 0
async function refresh() {
  const current = ++sequence
  data.value = undefined
  error.value = ''
  try {
    const result = await activityApi.notifications()
    if (current === sequence) data.value = result
  } catch (e) {
    if (current === sequence) error.value = e instanceof ApiError ? e.message : '待办暂不可用'
  }
}

function toggle() {
  open.value = !open.value
  if (open.value) void refresh()
}
function outside(event: Event) {
  if (!container.value?.contains(event.target as Node)) open.value = false
}
function escape(event: KeyboardEvent) {
  if (open.value && event.key === 'Escape') {
    open.value = false
    trigger.value?.focus()
  }
}
watch(notificationRevision, refresh)
watch(
  () => route.fullPath,
  () => {
    open.value = false
    void refresh()
  },
  { immediate: true },
)
onMounted(() => {
  document.addEventListener('click', outside)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', outside)
  document.removeEventListener('focusin', outside)
  document.removeEventListener('keydown', escape)
})
</script>

<template>
  <div ref="container" class="notifications">
    <button
      id="bell"
      ref="trigger"
      class="trigger"
      :aria-expanded="open"
      :aria-label="'待办通知，' + summary"
      :title="'待办通知，' + summary"
      @click="toggle"
    >
      <Bell :size="19" />
      <span v-if="data?.total" class="badge" :class="{ warning: data.unavailable.length }">{{
        data.total
      }}</span>
      <span v-else-if="error || data?.unavailable.length" class="badge warning">!</span>
    </button>
    <section v-if="open" class="panel" aria-label="待办事项">
      <h2>
        待办事项
        <small v-if="data && (!data.unavailable.length || data.total)"
          >{{ data.unavailable.length ? '已获取' : '共' }} {{ data.total }} 项</small
        >
      </h2>
      <p v-if="error" class="error" role="alert">{{ error }} <button @click="refresh">重试</button></p>
      <p v-else-if="!data" role="status">正在更新…</p>
      <template v-else>
        <p v-if="data.unavailable.length" class="partial" role="status">
          {{ data.unavailable.join('、') }}暂不可用 <button @click="refresh">重试</button>
        </p>
        <p v-else-if="!data.total">暂无待办</p>
        <component
          :is="item.to ? RouterLink : 'div'"
          v-for="item in items"
          :key="item.kind"
          :to="item.to"
          class="entry"
          @click="item.to && (open = false)"
        >
          {{ item.title }} <strong>{{ item.count }}</strong><ChevronRight v-if="item.to" :size="16" />
        </component>
      </template>
    </section>
  </div>
</template>

<style scoped>
.notifications {
  position: relative;
}
.trigger {
  position: relative;
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  color: var(--muted);
}
.trigger[aria-expanded='true'],
.trigger:hover,
a.entry:hover {
  color: var(--primary);
  background: #f3f4ff;
}
.badge {
  position: absolute;
  top: -4px;
  left: 18px;
  padding: 0 4px;
  min-width: 18px;
  text-align: center;
  background: #d93556;
  color: white;
  font-size: 11px;
  line-height: 16px;
  border: 1px solid white;
  border-radius: 12px;
  font-weight: 600;
}
.warning {
  background: #b4640b;
}
.panel {
  position: absolute;
  right: -36px;
  top: calc(100% + 10px);
  z-index: 20;
  width: min(310px, calc(100vw - 48px));
  max-height: 70vh;
  overflow-y: auto;
  padding: 12px;
  background: white;
  border-radius: 14px;
  border: 1px solid var(--line);
  box-shadow: 0 12px 36px #17244920;
}
h2,
.entry {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 9px 10px;
}
h2 {
  justify-content: space-between;
  font-size: 16px;
  padding-top: 4px;
}
small,
p {
  font-weight: 400;
  font-size: 13px;
  color: var(--muted);
}
p {
  padding: 12px 10px;
  text-align: center;
}
.partial {
  color: #92560b;
  background: #fff7e7;
  border-radius: 8px;
}
p button {
  color: var(--primary);
}
.entry {
  border-radius: 8px;
  color: var(--text);
  text-decoration: none;
}
strong {
  margin-left: auto;
  color: var(--primary);
}
@media (max-width: 760px) {
  .panel {
    position: fixed;
    top: calc(var(--header-height) - 4px);
    right: 14px;
    width: min(310px, calc(100vw - 28px));
  }
}
</style>
