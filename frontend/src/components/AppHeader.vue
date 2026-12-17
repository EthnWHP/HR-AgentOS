<script setup lang="ts">
import { isShowcase, resetPreview } from '../platform'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ChevronDown,
  ChevronRight,
  FlaskConical,
  LogOut,
  RotateCcw,
  BookOpen,
  Home,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Sparkles,
} from 'lucide-vue-next'
import { useSession } from '../stores/session'
import type { navigationFor } from '../router/navigation'
import NotificationBell from '../views/NotificationBell.vue'

defineProps<{ current: ReturnType<typeof navigationFor>; expanded: boolean; mobile: boolean }>()
defineEmits<{ toggle: [] }>()
const session = useSession()
const router = useRouter()
const route = useRoute()
const showing = ref(false)
const profile = ref<HTMLElement>()
const account = ref<HTMLButtonElement>()
const signingOut = ref(false)
const hasProductGuide = import.meta.env.PROD

function reset() {
  if (window.confirm('重置演示将清除本机本次体验的修改，恢复合成样本。继续吗？')) resetPreview()
}
function close() {
  showing.value = false
  account.value?.focus()
}
function outside(event: Event) {
  if (!profile.value?.contains(event.target as Node)) showing.value = false
}
watch(
  () => route.fullPath,
  () => {
    showing.value = false
  },
)
onMounted(() => {
  document.addEventListener('click', outside)
  document.addEventListener('focusin', outside)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', outside)
  document.removeEventListener('focusin', outside)
})
async function signOut() {
  if (signingOut.value || !window.confirm('确定退出登录？未保存的编辑将会丢失。')) return
  signingOut.value = true
  await session.logout()
  await router.replace('/login')
}
</script>
<template>
  <header class="head">
    <div class="bread">
      <button
        id="toggleSide"
        aria-controls="sidebar"
        :aria-expanded="expanded"
        :title="expanded ? '收起导航' : '展开导航'"
        :aria-label="expanded ? '收起导航' : '展开导航'"
        @click="$emit('toggle')"
      >
        <Menu v-if="mobile" :size="20" /><PanelLeftClose v-else-if="expanded" :size="20" /><PanelLeftOpen
          v-else
          :size="20"
        />
      </button>
      <span class="divider"></span>
      <div id="crumb" aria-label="面包屑">
        <button @click="router.push(current.parentPath)">{{ current.parent }}</button>
        <ChevronRight :size="14" /><b>{{ current.title }}</b>
      </div>
    </div>
    <div class="actions">
      <span
        v-if="isShowcase"
        class="mode preview"
        title="仅使用模拟数据。操作保存在本机，请勿填写真实信息或凭据。"
      >
        <FlaskConical :size="15" />演示模式
      </span>
      <span
        v-else-if="!route.path.startsWith('/knowledge')"
        class="mode"
        :title="session.mode === 'demo' ? '使用本地规则和模板，不调用模型' : '使用后端配置的 Dify 服务'"
      >
        <FlaskConical v-if="session.mode === 'demo'" :size="15" /><Sparkles v-else :size="15" />
        {{ session.mode === 'demo' ? '离线模板' : 'Dify 生成' }}
      </span>
      <NotificationBell :key="session.username" />
      <span class="divider"></span>
      <div class="account" ref="profile" @keydown.esc="close">
        <button
          id="account"
          aria-label="账号菜单"
          :aria-expanded="showing"
          :title="session.username"
          @click="showing = !showing"
        >
          <span class="avatar">{{ Array.from(session.username)[0]?.toUpperCase() }}</span>
          <span class="name">{{ session.username }}</span>
          <ChevronDown :size="14" />
        </button>
        <div v-if="showing" class="popover">
          <strong>{{ session.username }}</strong>
          <template v-if="isShowcase">
            <small>仅使用模拟数据，请勿输入真实资料。</small>
            <button @click="reset"><RotateCcw :size="16" />重置演示</button>
            <template v-if="hasProductGuide">
              <a href="../guide/index.html"><BookOpen :size="16" />产品导览</a>
              <a href="../index.html"><Home :size="16" />返回产品首页</a>
            </template>
          </template>
          <button v-else aria-label="退出登录" :disabled="signingOut" @click="signOut">
            <LogOut :size="16" />退出登录
          </button>
        </div>
      </div>
    </div>
  </header>
</template>
<style scoped>
.head,
.bread,
#crumb,
.actions,
.mode,
#account,
.popover button {
  display: flex;
  align-items: center;
}
.head {
  position: sticky;
  z-index: 30;
  top: 0;
  background: white;
  border-bottom: 1px solid var(--line);
  height: var(--header-height);
  padding: 0 var(--gutter);
  justify-content: space-between;
  gap: 10px;
}
.bread {
  gap: 12px;
}
#toggleSide,
.avatar {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
}
#toggleSide {
  color: #506079;
  border-radius: 8px;
  margin-left: -6px;
}
.divider {
  height: 18px;
  width: 1px;
  background: var(--line);
  margin: 0 4px;
}
#crumb {
  font-size: 13px;
  gap: 11px;
  white-space: nowrap;
}
#crumb button {
  color: var(--muted);
}
#crumb button:hover {
  color: var(--primary);
}
#crumb svg {
  color: #a3aec1;
}
#crumb b {
  font-weight: 550;
}
.actions {
  gap: 16px;
}
.mode {
  padding: 4px 9px;
  font-size: 12px;
  border-radius: 7px;
  gap: 5px;
  background: #f0f0ff;
  color: #5550cb;
  white-space: nowrap;
  font-weight: 500;
}
.account {
  position: relative;
}
#account {
  gap: 9px;
  color: #34415b;
  font-size: 13px;
  font-weight: 550;
}
.avatar {
  font-size: 14px;
  background: #e4e5ff;
  color: #5349d5;
  border-radius: 50%;
  font-weight: 600;
}
.name {
  max-width: 12ch;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.popover {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  width: min(224px, 85vw);
  background: white;
  border: 1px solid var(--line);
  border-radius: 13px;
  padding: 10px;
  box-shadow: 0 12px 38px #132a5b21;
}
.popover strong {
  display: block;
  padding: 9px 10px;
  overflow-wrap: anywhere;
}
.popover a {
  display: flex;
  align-items: center;
  color: inherit;
  text-decoration: none;
}
.popover small {
  display: block;
  color: #677389;
  padding: 0 10px 5px;
}
.popover a,
.popover button {
  gap: 10px;
  width: 100%;
  padding: 12px 10px;
  border-radius: 8px;
}
.popover a:hover,
.popover button:hover,
#toggleSide:hover {
  background: #f4f5ff;
  color: var(--primary);
}
@media (max-width: 760px) {
  .actions {
    gap: 7px;
  }
  .divider,
  .name,
  #account svg,
  .mode {
    display: none;
  }
  .mode.preview {
    display: flex;
    padding: 4px;
    font-size: 11px;
  }
  .mode.preview svg {
    display: none;
  }
  #crumb,
  .bread {
    gap: 6px;
  }
}
@media (max-width: 440px) {
  #crumb button,
  #crumb svg {
    display: none;
  }
}
</style>
