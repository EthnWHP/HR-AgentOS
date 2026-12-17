<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { ChevronDown, X } from 'lucide-vue-next'
import { useRoute } from 'vue-router'
import { directLinks, groups, type navigationFor } from '../router/navigation'

const props = defineProps<{
  current: ReturnType<typeof navigationFor>
  collapsed: boolean
  mobile: boolean
  open: boolean
}>()
const emit = defineEmits<{ close: []; expand: [] }>()
const route = useRoute()
const closeButton = ref<HTMLButtonElement>()
const expanded = ref(new Set(groups.map((g) => g.title)))
const panel = ref<HTMLElement>()

async function toggle(group: string, index: number) {
  if (!props.collapsed && expanded.value.has(group)) {
    expanded.value.delete(group)
    return
  }
  expanded.value.add(group)
  if (props.collapsed) emit('expand')
  // 从图标模式点靠下的分组，在小高度窗口中也要能看见新展开的子项。
  await nextTick()
  const section = panel.value?.querySelector<HTMLElement>('#submenu-' + index)?.parentElement
  if (section) reveal(section)
}

function target(path: string) {
  // 在当前会话页再次点菜单时保留会话 ID，避免丢失 URL 中定位到的上下文。
  if (path === route.path && (path === '/agent' || path === '/knowledge/ask')) return route.fullPath
  return path
}

function reveal(current = panel.value?.querySelector<HTMLElement>('[aria-current="page"]')) {
  if (!current || !panel.value) return
  const box = current.getBoundingClientRect()
  const nav = panel.value.getBoundingClientRect()
  if (box.top < nav.top || box.height > nav.height) panel.value.scrollTop += box.top - nav.top - 8
  else if (box.bottom > nav.bottom) panel.value.scrollTop += box.bottom - nav.bottom + 8
}
watch(
  () => props.collapsed,
  (collapsed) => {
    if (!collapsed) reveal()
  },
  { flush: 'post' },
)
watch(
  () => props.current.active,
  async () => {
    if (props.current.group) expanded.value.add(props.current.group)
    await nextTick()
    reveal()
  },
  { immediate: true },
)
watch(
  () => props.open,
  async (open) => {
    if (open) {
      await nextTick()
      closeButton.value?.focus()
      reveal()
    }
  },
)
function trapTab(event: KeyboardEvent) {
  if (!props.open) return
  const links = Array.from(
    (event.currentTarget as HTMLElement).querySelectorAll<HTMLElement>('a,button'),
  ).filter((el) => el.getClientRects().length)
  const first = links[0]
  const last = links.at(-1)
  if (event.shiftKey && event.target === first) {
    event.preventDefault()
    last?.focus()
  } else if (!event.shiftKey && event.target === last) {
    event.preventDefault()
    first?.focus()
  }
}
</script>
<template>
  <aside
    id="sidebar"
    :class="{ collapsed, open }"
    :inert="mobile && !open"
    :role="open ? 'dialog' : undefined"
    :aria-modal="open || undefined"
    aria-label="侧边栏"
    @keydown.tab="trapTab"
    @keydown.esc="emit('close')"
  >
    <div class="identity">
      <RouterLink to="/dashboard" aria-label="HR Agent 首页" @click="emit('close')">
        <span class="logo">
          <svg width="26" height="26" viewBox="0 0 28 28" fill="none" aria-hidden="true">
            <path
              d="M4 19 9.5 13.5 14 18l9.5-11M16.5 7H23.5V14"
              stroke="white"
              stroke-width="2.8"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
            <circle cx="5" cy="8" r="2" fill="#a5f7eb" />
          </svg> </span
        ><span v-if="!collapsed">HR Agent</span>
      </RouterLink>
      <button v-if="mobile" ref="closeButton" aria-label="关闭菜单" @click="emit('close')">
        <X :size="19" />
      </button>
    </div>
    <nav ref="panel" aria-label="主菜单">
      <RouterLink
        v-for="link in directLinks"
        :key="link.path"
        :to="target(link.path)"
        class="menu"
        :aria-label="link.title"
        :title="link.title"
        :class="{ selected: current.active === link.path }"
        :aria-current="current.active === link.path ? 'page' : undefined"
        @click="emit('close')"
      >
        <component :is="link.icon" :size="19" /><span v-if="!collapsed">{{ link.title }}</span>
      </RouterLink>
      <hr />
      <div v-for="(group, i) in groups" :key="group.title">
        <button
          class="menu"
          :class="{ active: current.group === group.title }"
          :title="group.title"
          :aria-label="group.title"
          :aria-expanded="!collapsed && expanded.has(group.title)"
          :aria-controls="'submenu-' + i"
          @click="toggle(group.title, i)"
        >
          <component :is="group.icon" :size="19" />
          <template v-if="!collapsed">
            {{ group.title }}<ChevronDown class="chevron" :size="15" />
          </template>
        </button>
        <div v-show="!collapsed && expanded.has(group.title)" :id="'submenu-' + i" class="sub">
          <RouterLink
            v-for="link in group.links"
            :key="link.path"
            :to="target(link.path)"
            :class="{ selected: current.active === link.path }"
            :aria-current="current.active === link.path ? 'page' : undefined"
            @click="emit('close')"
            >{{ link.title }}</RouterLink
          >
        </div>
      </div>
    </nav>
  </aside>
</template>
<style scoped>
#sidebar {
  position: fixed;
  inset: 0 auto 0 0;
  width: var(--sidebar-width);
  z-index: 50;
  display: flex;
  flex-direction: column;
  background: linear-gradient(177deg, #202e4b 0%, #19283f 75%, #17263e 100%);
  color: #dce4f5;
  transition:
    width 0.24s,
    transform 0.24s;
  box-shadow: 3px 0 18px #10224306;
  overflow: hidden;
}
.identity,
.identity a,
.menu,
.sub a {
  display: flex;
  align-items: center;
  white-space: nowrap;
}
.identity {
  height: var(--header-height);
  flex: none;
  padding: 0 23px;
  border-bottom: 1px solid #ffffff10;
  justify-content: space-between;
}
.identity a {
  gap: 12px;
  color: #fff;
  font-size: 21px;
  font-weight: 680;
  letter-spacing: -0.6px;
}
.identity button {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
}
.logo {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: linear-gradient(140deg, #8f95ff 0%, #5f5af6 54%, #4743dc);
  box-shadow:
    inset 0 1px 1px #ffffff55,
    0 4px 11px #11173955;
}
nav {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: #485570 transparent;
  padding: 20px 14px;
}
a:hover {
  text-decoration: none;
}
.menu {
  gap: 13px;
  min-height: 44px;
  margin-bottom: 5px;
  width: 100%;
  border-radius: 9px;
  font-size: 14px;
  text-align: left;
  padding: 0 14px;
  font-weight: 520;
  color: #e0e8f8;
}
.menu svg {
  color: #aebed9;
  flex-shrink: 0;
}
.menu:hover,
.sub a:hover {
  background: #ffffff0d;
  color: white;
}
.menu.selected {
  background: linear-gradient(100deg, #625ef5, #514fe5);
  color: #fff;
  box-shadow: 0 3px 10px #111b4224;
}
.menu.active,
.menu.active svg,
.menu.selected svg,
.menu:hover svg {
  color: white;
}
.menu .chevron {
  margin-left: auto;
  color: #91a5c4;
  transition: transform 0.2s;
}
.menu[aria-expanded='true'] .chevron {
  transform: rotate(180deg);
}
hr {
  height: 1px;
  border: none;
  background: #ffffff12;
  margin: 16px 10px;
}
.sub {
  padding-left: 34px;
  position: relative;
  margin: 0 0 8px;
}
.sub:before {
  content: '';
  width: 1px;
  position: absolute;
  left: 23px;
  top: 3px;
  bottom: 5px;
  background: #ffffff1a;
}
.sub a {
  position: relative;
  min-height: 36px;
  margin: 2px 0;
  padding: 5px 12px;
  font-size: 13.5px;
  color: #b8c6df;
  border-radius: 7px;
}
.sub a.selected {
  background: #747aff38;
  color: white;
  font-weight: 550;
}
.sub a.selected:before {
  content: '';
  width: 3px;
  height: 18px;
  left: -12px;
  position: absolute;
  border-radius: 5px;
  background: #8b92ff;
}
.collapsed nav {
  padding: 18px 9px;
}
.collapsed .menu,
.collapsed .identity {
  padding: 0;
  justify-content: center;
}
.collapsed .menu.active {
  background: #6e70e943;
}
@media (max-width: 900px) {
  #sidebar {
    width: min(252px, 90vw);
    transform: translateX(-102%);
    visibility: hidden;
  }
  #sidebar.open {
    transform: translateX(0);
    visibility: visible;
  }
  .identity {
    padding: 0 14px 0 22px;
  }
}
@media (prefers-reduced-motion: reduce) {
  #sidebar,
  .menu .chevron {
    transition: none;
  }
}
</style>
