<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { navigationFor } from '../router/navigation'
import AppHeader from '../components/AppHeader.vue'
import Sidebar from '../components/Sidebar.vue'

const route = useRoute()
const current = computed(() => navigationFor(route.path))
const narrow = window.matchMedia?.('(max-width: 900px)')
const mobile = ref(narrow?.matches ?? false)
const drawer = ref(false)
const key = 'hr-agent.sidebar.collapsed'
const collapsed = ref(false)
try {
  collapsed.value = window.localStorage.getItem(key) === '1'
} catch {
  /* 禁用浏览器存储时使用本次页面状态 */
}
function fold(value: boolean) {
  collapsed.value = value
  try {
    window.localStorage.setItem(key, value ? '1' : '0')
  } catch {
    /* 折叠操作不依赖存储权限 */
  }
}
async function close() {
  if (!drawer.value) return
  drawer.value = false
  await nextTick()
  document.getElementById('toggleSide')?.focus({ preventScroll: true })
}
function toggle() {
  if (mobile.value) drawer.value = !drawer.value
  else fold(!collapsed.value)
}
function resize(event: MediaQueryListEvent) {
  mobile.value = event.matches
  void close()
}
onMounted(() => narrow?.addEventListener('change', resize))
onBeforeUnmount(() => narrow?.removeEventListener('change', resize))
watch(() => route.fullPath, close)
</script>
<template>
  <div class="workbench" :class="{ folded: collapsed && !mobile, 'drawer-open': drawer }">
    <div v-if="drawer" class="shade" @click="close"></div>
    <Sidebar
      :current="current"
      :mobile="mobile"
      :collapsed="collapsed && !mobile"
      :open="drawer"
      @expand="fold(false)"
      @close="close"
    />
    <div class="content" :inert="drawer">
      <AppHeader
        :current="current"
        :mobile="mobile"
        :expanded="mobile ? drawer : !collapsed"
        @toggle="toggle"
      />
      <main class="workspace"><slot /></main>
    </div>
  </div>
</template>
<style scoped>
.workbench {
  --sidebar-width: 240px;
  --header-height: 66px;
  --gutter: clamp(20px, 2.4vw, 38px);
  --bg: #f5f7fb;
  --line: #e4e9f2;
  --primary: #5654ed;
  min-height: 100vh;
  background: var(--bg);
}
.folded {
  --sidebar-width: 64px;
}
.content {
  margin-left: var(--sidebar-width);
  transition: margin-left 0.24s;
}
.workspace {
  container: workspace / inline-size;
  max-width: 1580px;
  margin: 0 auto;
  padding: 26px var(--gutter) 36px;
}
.shade {
  background: #0d193c66;
  position: fixed;
  inset: 0;
  z-index: 45;
}
:global(body:has(.drawer-open)) {
  overflow: hidden;
}
@media (max-width: 900px) {
  .workbench {
    --header-height: 60px;
  }
  .content {
    margin-left: 0;
    transition: none;
  }
}
@media (max-width: 760px) {
  .workbench {
    --gutter: 15px;
  }
  .workspace {
    padding-top: 20px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .content {
    transition: none;
  }
}
</style>
