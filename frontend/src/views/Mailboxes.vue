<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { Inbox, Mail, Pencil, Plug, Plus, Search, Trash2 } from 'lucide-vue-next'
import { ApiError } from '../api'
import { mailApi, type LatestEmail, type Mailbox, type MailLog } from '../api/mailboxes'
import { notificationRevision } from '../api/activity'
import MailboxEditor from './MailboxEditor.vue'
import MailboxLogs from './MailboxLogs.vue'
import MailAttachments from './MailAttachments.vue'

const route = useRoute()
const target = computed(() => (typeof route.query.config_id === 'string' ? route.query.config_id : ''))
let appliedId: string | undefined
const accounts = ref<Mailbox[]>()
const current = ref<Mailbox>()
const missing = ref(false)
const editor = ref<Mailbox | null>()
const query = ref('')
const logs = ref<MailLog[]>([])
const latest = ref<LatestEmail | null>()
const operation = ref('')
const busy = ref(false)
const revision = ref(0)
const error = ref('')
const logError = ref('')
const notice = ref('')
const locked = computed(() => busy.value || !!operation.value)
const filtered = computed(() =>
  accounts.value?.filter((item) => item.email.toLowerCase().includes(query.value.trim().toLowerCase())),
)
const states = { connected: '连接正常', error: '连接失败', untested: '未测试' }

function timestamp(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '时间未知' : date.toLocaleString('zh-CN', { hour12: false })
}

function info(e: unknown, fallback: string) {
  return e instanceof ApiError ? e.message : fallback
}
function start(action: string) {
  operation.value = action
  missing.value = false
  error.value = notice.value = ''
  latest.value = undefined
}

// 更新只读数据，不重放抓取。抓取日志不可读时保留本次请求返回的真实状态。
async function refreshLogs() {
  if (!current.value) return
  logError.value = ''
  try {
    logs.value = await mailApi.logs(current.value.id)
  } catch (e) {
    logError.value = info(e, '日志读取失败，请稍后刷新')
  }
}

async function select(item?: Mailbox) {
  if (locked.value) return
  start('logs')
  current.value = item
  logs.value = []
  await refreshLogs()
  operation.value = ''
}

async function load() {
  if (locked.value) return
  start('list')
  query.value = ''
  accounts.value = current.value = undefined
  logs.value = []
  try {
    accounts.value = await mailApi.list()
    const id = target.value
    appliedId = id
    current.value = id ? accounts.value.find((item) => item.id === id) : accounts.value[0]
    if (id && !current.value) {
      missing.value = true
      error.value = '该邮箱配置已删除或无权访问'
      return
    }
    await refreshLogs()
  } catch (e) {
    error.value = info(e, '邮箱列表读取失败')
  } finally {
    operation.value = ''
  }
}
// 抓取和附件处理期间保留当前配置，操作结束后再响应最新的待办跳转。
watch(
  [target, locked],
  ([id, busy]) => {
    if (busy || id === appliedId) return
    appliedId = id
    void load()
  },
  { immediate: true },
)

function update(item: Mailbox) {
  const index = accounts.value!.findIndex((a) => a.id === item.id)
  if (index === -1) accounts.value!.unshift(item)
  else accounts.value![index] = item
  current.value = item
}

async function saved(item: Mailbox) {
  if (
    editor.value &&
    (editor.value.enabled !== item.enabled || editor.value.connection_status !== item.connection_status)
  )
    notificationRevision.value++
  editor.value = undefined
  query.value = ''
  update(item)
  await select(item)
  notice.value = '邮箱设置已保存'
}

async function remove(item: Mailbox) {
  if (
    locked.value ||
    !confirm('确定删除邮箱「' + item.email + '」的配置并停止抓取？已保存的简历附件和评价会保留。')
  )
    return
  start('remove')
  try {
    await mailApi.remove(item.id)
    if (item.enabled) notificationRevision.value++
    accounts.value = accounts.value!.filter((a) => a.id !== item.id)
    query.value = ''
    current.value = accounts.value[0]
    logs.value = []
    revision.value++
    await refreshLogs()
    notice.value = '已删除配置。历史附件和评价可在「本人全部邮箱」中查看。'
  } catch (e) {
    error.value = info(e, '删除失败，请重试')
  } finally {
    operation.value = ''
  }
}

async function run(item: Mailbox, action: 'test' | 'fetch' | 'latest' | 'logs') {
  if (locked.value) return
  if (
    action === 'fetch' &&
    !confirm(
      '确认抓取「' +
        item.email +
        '」最近 50 封邮件中的简历？将保存匹配附件并评分。真实模式会将简历、岗位名称和评分标准发送至模型服务，请确认已获授权。',
    )
  )
    return
  start(action)
  try {
    if (action === 'test') {
      const tested = await mailApi.test(item.id)
      if (tested.connection_status !== item.connection_status) notificationRevision.value++
      update(tested)
    } else if (action === 'latest') {
      latest.value = await mailApi.latest(item.id)
    } else {
      if (action === 'fetch') {
        const log = await mailApi.fetch(item.id)
        logs.value = [log, ...logs.value.filter((row) => row.id !== log.id)].slice(0, 50)
        if (log.status === 'failed' || log.status === 'partial')
          error.value =
            log.status === 'failed' ? '抓取失败，请查看日志。' : '部分处理失败，请核对日志和简历附件。'
        else
          notice.value =
            log.status === 'success' ? '抓取完成，请核对日志和简历附件。' : '正在抓取，请稍后刷新日志。'
      }
      revision.value++
      await refreshLogs()
    }
  } catch (e) {
    error.value = info(e, '请求失败，请稍后刷新核对。')
    if (action === 'fetch') {
      revision.value++
      await refreshLogs()
    }
  } finally {
    if (action === 'fetch') notificationRevision.value++
    operation.value = ''
  }
}
</script>

<template>
  <header class="heading">
    <div>
      <h1>招聘邮箱</h1>
      <p>管理收件账号，按邮件主题筛选简历并核对评分。</p>
    </div>
    <button class="btn primary" :disabled="locked || !accounts" @click="editor = null">
      <Plus :size="17" />新增邮箱
    </button>
  </header>
  <div v-if="error" class="error" role="alert">
    {{ error }} <button v-if="!accounts" :disabled="locked" @click="load">重新加载</button>
  </div>
  <p v-else-if="notice" role="status" class="note">{{ notice }}</p>
  <p v-if="operation === 'list'" role="status">正在加载邮箱…</p>
  <div class="layout" v-if="accounts">
    <aside class="card">
      <h2>
        邮箱配置 <small>{{ accounts.length }}</small>
      </h2>
      <div v-if="accounts.length" class="filter">
        <Search :size="16" />
        <input
          type="search"
          v-model="query"
          aria-label="搜索邮箱地址"
          placeholder="搜索邮箱地址"
          maxlength="254"
        />
      </div>
      <p v-if="!accounts.length">暂无邮箱配置</p>
      <p v-else-if="!filtered?.length">未找到匹配的地址</p>
      <div class="catalog">
        <button
          v-for="item of filtered"
          :key="item.id"
          :title="item.email"
          :aria-pressed="current?.id === item.id"
          :disabled="locked"
          @click="select(item)"
        >
          <Mail :size="18" />
          <span>
            <b>{{ item.email }}</b>
            <small
              >{{
                !item.enabled
                  ? '已停用'
                  : item.auto_fetch
                    ? '每 ' + item.interval_minutes + ' 分钟抓取'
                    : '仅手动抓取'
              }}
              · {{ states[item.connection_status] }}</small
            >
          </span>
        </button>
      </div>
    </aside>
    <div class="content">
      <template v-if="current">
        <section class="card mailbox" aria-label="当前邮箱">
          <header>
            <h2>{{ current.email }}</h2>
            <button :disabled="locked" @click="editor = current"><Pencil :size="15" />编辑配置</button>
            <button class="remove" :disabled="locked" @click="remove(current)">
              <Trash2 :size="15" />删除配置
            </button>
          </header>
          <div class="status" role="status">
            <b :class="current.connection_status">{{ states[current.connection_status] }}</b>
            <span>{{
              !current.enabled
                ? '已停用'
                : current.auto_fetch
                  ? '每 ' + current.interval_minutes + ' 分钟抓取'
                  : '仅手动抓取'
            }}</span>
            <span v-if="current.last_test_at">测试于 {{ timestamp(current.last_test_at) }}</span>
          </div>
          <p
            v-if="current.connection_message"
            :class="{ problem: current.connection_status === 'error' }"
          >
            {{ current.connection_message }}
          </p>
          <dl>
            <dt>收件服务</dt>
            <dd>
              {{ current.imap_host }}:{{ current.imap_port }} · {{ current.imap_security.toUpperCase() }}
            </dd>
            <template v-if="current.smtp_host">
              <dt>SMTP 测试</dt>
              <dd>
                {{ current.smtp_host }}:{{ current.smtp_port }} ·
                {{ current.smtp_security.toUpperCase() }}
              </dd>
            </template>
            <dt>目标岗位</dt>
            <dd>
              {{ current.job_titles.join('、') }} ·
              {{ current.use_default ? '缺少标准时使用通用量表' : '仅使用本人岗位标准' }}
            </dd>
            <dt>主题关键词</dt>
            <dd>{{ current.keywords.join('、') || '不限主题' }}</dd>
          </dl>
          <div class="actions">
            <button
              class="btn primary"
              :disabled="locked || !current.enabled"
              @click="run(current, 'fetch')"
            >
              <Inbox :size="16" />{{ operation === 'fetch' ? '抓取与评分中…' : '手动抓取' }}
            </button>
            <button class="btn" :disabled="locked" @click="run(current, 'test')">
              <Plug :size="16" />{{ operation === 'test' ? '测试中…' : '测试连接' }}
            </button>
            <button class="link" :disabled="locked || !current.enabled" @click="run(current, 'latest')">
              {{ operation === 'latest' ? '读取中…' : '查看最新邮件' }}
            </button>
          </div>
          <div class="preview" v-if="latest !== undefined">
            <template v-if="latest">
              <b>{{ latest.subject || '无主题' }}</b>
              <p>{{ latest.sender }} · {{ timestamp(latest.received_at) }}</p>
              <p>附件　{{ latest.filenames.join('、') || '无' }}</p>
            </template>
            <p v-else>收件箱暂无邮件</p>
          </div>
        </section>
        <MailboxLogs
          :key="current.id + (logs[0]?.id ?? '')"
          :logs="logs"
          :error="logError"
          :loading="operation === 'logs'"
          :disabled="locked"
          @refresh="run(current, 'logs')"
        />
      </template>
      <section class="card empty" v-else-if="missing && accounts.length">
        <h2>请从列表中选择邮箱</h2>
      </section>
      <section class="card empty" v-else>
        <Inbox :size="30" />
        <h2>连接招聘邮箱</h2>
        <p>点击「新增邮箱」填写收件服务器和授权码，保存后即可测试连接。</p>
      </section>
      <MailAttachments
        v-if="!missing"
        :config-id="current?.id"
        :disabled="locked"
        :revision="revision"
        @busy="busy = $event"
      />
    </div>
  </div>
  <MailboxEditor v-if="editor !== undefined" :item="editor" @close="editor = undefined" @saved="saved" />
</template>

<style scoped>
.heading,
.mailbox header,
.actions,
.mailbox button,
.status,
aside h2 {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.heading {
  justify-content: space-between;
  margin-bottom: 22px;
}
h1 {
  font-size: 26px;
  font-weight: 680;
}
h2 {
  font-size: 18px;
  overflow-wrap: anywhere;
}
small,
p:not(.note),
.status,
dt {
  color: var(--muted);
}
p {
  margin-top: 5px;
}
.error,
.note {
  margin: 0 0 14px;
}
.error button {
  text-decoration: underline;
}
.note {
  background: #e7f7f1;
  color: #157256;
  padding: 10px 14px;
  border-radius: 8px;
}
.layout {
  display: grid;
  grid-template-columns: 270px minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
aside {
  padding: 18px 12px 12px;
}
aside h2 {
  font-size: 16px;
  margin-left: 8px;
}
aside h2 small {
  background: var(--bg);
  font-size: 12px;
  font-weight: 500;
  border-radius: 5px;
  padding: 1px 7px;
}
aside p {
  text-align: center;
  padding: 16px 0;
}
.filter {
  position: relative;
  margin: 14px 6px 12px;
}
.filter svg {
  position: absolute;
  left: 10px;
  top: 12px;
  color: var(--muted);
}
.filter input {
  padding: 8px 8px 8px 33px;
}
.catalog {
  display: grid;
  gap: 4px;
  max-height: 65vh;
  overflow: auto;
  grid-template-columns: minmax(0, 1fr);
}
.catalog button {
  display: flex;
  gap: 10px;
  text-align: left;
  padding: 12px;
  border-radius: 8px;
}
.catalog svg {
  flex: none;
  margin-top: 2px;
}
.catalog span {
  min-width: 0;
}
.catalog b {
  font-size: 14px;
  display: block;
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
}
.catalog small {
  display: block;
  font-size: 12px;
  margin-top: 4px;
}
.catalog button:hover {
  background: var(--bg);
}
.catalog button[aria-pressed='true'] {
  color: var(--primary);
  background: #f0efff;
}
.content {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
.mailbox {
  overflow-wrap: anywhere;
  padding: 20px 22px;
}
.mailbox header {
  gap: 8px 16px;
}
.mailbox header h2 {
  margin-right: auto;
}
.mailbox header button {
  gap: 5px;
  color: var(--muted);
}
.mailbox header button:hover,
.link {
  color: var(--primary);
}
.mailbox header .remove:hover,
.mailbox .problem {
  color: #aa2038;
}
.status {
  margin-top: 10px;
  font-size: 13px;
  gap: 5px 14px;
}
.status b {
  border-radius: 5px;
  padding: 2px 8px;
  background: var(--bg);
  font-weight: 500;
}
.status .connected {
  background: #e7f7f1;
  color: #157256;
}
.status .error {
  background: #fff2f3;
  color: #aa2038;
  margin: 0;
}
.mailbox p {
  font-size: 13px;
}
dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 6px 16px;
  margin: 16px 0;
}
dd {
  margin: 0;
}
.actions {
  gap: 10px;
}
.link {
  padding: 6px;
}
.preview {
  background: var(--bg);
  border-radius: 8px;
  padding: 12px;
  margin-top: 14px;
}
.empty {
  padding: 46px 20px;
  text-align: center;
}
.empty svg {
  color: var(--primary);
  margin-bottom: 12px;
}
@media (max-width: 820px) {
  .layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 14px;
  }
  .catalog {
    max-height: 140px;
  }
  .mailbox {
    padding: 14px;
  }
}
@media (max-width: 540px) {
  h1 {
    font-size: 22px;
  }
  .heading p {
    display: none;
  }
  .mailbox header h2 {
    width: 100%;
  }
  .actions {
    gap: 7px;
  }
  .actions .btn {
    padding: 8px 10px;
  }
}
</style>
