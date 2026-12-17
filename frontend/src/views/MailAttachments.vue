<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Download, FileText, RefreshCw } from 'lucide-vue-next'
import { ApiError, type Evaluation } from '../api'
import { mailApi, type Attachment } from '../api/mailboxes'
import { notificationRevision } from '../api/activity'
import KnowledgePager from './KnowledgePager.vue'

const props = defineProps<{ configId?: string; disabled: boolean; revision: number }>()
const emit = defineEmits<{ busy: [state: boolean] }>()
const size = 10
const page = ref(1)
const total = ref(0)
const scope = ref<'current' | 'all'>('all')
const items = ref<Attachment[]>([])
const loading = ref(false)
const error = ref('')
const busy = ref('')
const locked = computed(() => props.disabled || loading.value || !!busy.value)
const detail = ref<Evaluation>()
const dialog = ref<HTMLDialogElement>()
const status = { evaluated: '已评分', pending: '待评分', failed: '评分失败' }
let version = 0

function finish() {
  if (busy.value) {
    busy.value = ''
    emit('busy', false)
  }
}

async function load(index = 1) {
  const current = ++version
  const filter = scope.value === 'current' ? props.configId : undefined
  loading.value = true
  error.value = ''
  try {
    const data = await mailApi.attachments(filter, index, size)
    if (current !== version) return
    if (filter && data.items.some((item) => item.config_id !== filter)) throw new Error()
    page.value = index
    total.value = data.total
    items.value = data.items
  } catch (e) {
    if (current === version) error.value = e instanceof ApiError ? e.message : '无法加载附件，请刷新重试'
  } finally {
    if (current === version) loading.value = false
  }
}

function changeScope() {
  finish()
  if (dialog.value?.open) dialog.value.close()
  detail.value = undefined
  items.value = []
  page.value = 1
  total.value = 0
  void load()
}

watch(
  [() => props.configId, () => props.revision],
  ([id], [before]) => {
    if (id !== before) {
      scope.value = id ? 'current' : 'all'
      changeScope()
    } else if (!busy.value) void load()
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  ++version
  finish()
})

async function run(item: Attachment, action: 'download' | 'retry' | 'evaluation') {
  if (locked.value) return
  const current = version
  const revision = props.revision
  busy.value = item.id
  emit('busy', true)
  error.value = ''
  try {
    if (action === 'evaluation' && item.evaluation_id) {
      const result = await mailApi.evaluation(item.evaluation_id)
      if (current !== version) return
      if (result.id !== item.evaluation_id) throw new Error()
      detail.value = result
      dialog.value?.showModal()
    } else if (action === 'retry') {
      const updated = await mailApi.retry(item.id)
      if (current !== version) return
      if (updated.id !== item.id || updated.config_id !== item.config_id) throw new Error()
      if (updated.status !== item.status) notificationRevision.value++
      items.value = items.value.map((row) => (row.id === item.id ? updated : row))
    } else if (action === 'download') {
      const blob = await mailApi.download(item.id)
      if (current !== version) return
      const anchor = document.createElement('a')
      anchor.href = URL.createObjectURL(blob)
      anchor.download = item.filename.replace(/[\\/]/g, '_')
      try {
        anchor.click()
      } finally {
        URL.revokeObjectURL(anchor.href)
      }
    }
  } catch (e) {
    if (current === version)
      error.value = e instanceof ApiError ? e.message : '附件处理失败，请刷新核对结果'
  } finally {
    if (current === version) {
      finish()
      // 后台抓取可能在本次重试或下载期间完成，操作结束后再刷新列表。
      if (revision !== props.revision) void load()
    }
  }
}
</script>

<template>
  <section class="card attachments" aria-label="简历附件" data-testid="mail-attachments">
    <header>
      <h2>
        简历附件 <small>{{ total }}</small>
      </h2>
      <div class="actions">
        <select
          v-model="scope"
          aria-label="附件范围"
          :disabled="locked || !configId"
          @change="changeScope"
        >
          <option value="current">仅当前邮箱</option>
          <option value="all">本人全部邮箱</option>
        </select>
        <button class="btn" :disabled="locked" @click="load(page)">
          <RefreshCw :size="14" />刷新附件
        </button>
      </div>
    </header>
    <p v-if="scope === 'all'">这里也能查看删除邮箱配置前保存的附件。</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="loading" role="status">正在读取附件…</p>
    <p v-else-if="!items.length && !error">暂无简历附件。抓取后可在此查看原件和评分依据。</p>
    <p v-else-if="items.some((item) => item.status === 'failed')">
      真实模式下，重试评分会向模型发送简历、岗位名称和评分标准。
    </p>
    <article v-for="item of items" :key="item.id" data-testid="mail-attachment">
      <div class="info">
        <b>{{ item.filename }}</b>
        <p>{{ item.subject || '无主题' }}</p>
        <p>
          {{ new Date(item.created_at).toLocaleString('zh-CN', { hour12: false }) }}
          <template v-if="item.job_title"> · {{ item.job_title }}</template>
          <template v-if="scope === 'all'"> · 邮箱编号 {{ item.config_id.slice(0, 8) }}</template>
        </p>
        <p v-if="item.error" class="failed">{{ item.error }}</p>
      </div>
      <div class="actions">
        <span v-if="busy === item.id" role="status">处理中…</span>
        <span v-else-if="item.status === 'evaluated' && !item.evaluation_id" class="pending"
          >评价已删除</span
        >
        <span v-else :class="item.status">{{ status[item.status] }}</span>
        <button :disabled="locked" @click="run(item, 'download')">
          <Download :size="15" />下载原件
        </button>
        <button v-if="item.evaluation_id" :disabled="locked" @click="run(item, 'evaluation')">
          <FileText :size="15" />查看评价
        </button>
        <button v-else-if="item.status === 'failed'" :disabled="locked" @click="run(item, 'retry')">
          <RefreshCw :size="15" />重试评分
        </button>
      </div>
    </article>
    <KnowledgePager label="附件" v-bind="{ page, size, total }" :disabled="locked" @change="load" />

    <dialog ref="dialog" aria-label="简历评价" @close="detail = undefined">
      <template v-if="detail">
        <header>
          <h2>简历评价</h2>
          <div class="actions">
            <RouterLink
              class="btn primary"
              :to="{ path: '/recruitment/resumes', query: { evaluation: detail.id } }"
              >前往简历筛选</RouterLink
            >
            <button class="btn" @click="dialog?.close()">关闭</button>
          </div>
        </header>
        <div class="summary">
          <strong>{{ detail.candidate_name || detail.filename }} · {{ detail.job_title }}</strong>
          <b>{{ detail.mode === 'demo' ? '演示分' : '综合评分' }} {{ detail.total_score }} 分</b>
        </div>
        <p>模型评分仅供参考，请对照原文复核。</p>
        <div class="compare">
          <section>
            <h3>简历原文</h3>
            <div class="snapshot">{{ detail.resume_text }}</div>
          </section>
          <section>
            <h3>评分明细</h3>
            <p v-if="detail.model_score !== detail.total_score">
              原始得分 {{ detail.model_score }}，已折算为百分制。
            </p>
            <div v-for="(metric, index) of detail.metrics" :key="index" class="metric">
              <b>{{ metric.name }} · {{ metric.score }} / {{ metric.max }} 分</b>
              <p>{{ metric.reason || '未提供评分理由' }}</p>
            </div>
            <details>
              <summary>
                评分依据 ·
                {{ detail.criteria_version ? '岗位标准 v' + detail.criteria_version : '通用标准' }}
              </summary>
              <div class="snapshot">{{ detail.criteria_content }}</div>
            </details>
            <details v-if="detail.jd_content">
              <summary>评分时的岗位描述</summary>
              <div class="snapshot">{{ detail.jd_content }}</div>
            </details>
          </section>
        </div>
      </template>
    </dialog>
  </section>
</template>

<style scoped>
.attachments {
  padding: 18px 22px;
  overflow-wrap: anywhere;
}
header,
article,
.summary,
.actions,
.actions button {
  display: flex;
  align-items: center;
  gap: 10px;
}
header,
article,
.summary {
  justify-content: space-between;
}
header,
.actions,
.summary {
  flex-wrap: wrap;
}
h2 {
  font-size: 18px;
}
small {
  margin-left: 5px;
  font-weight: 400;
}
h3 {
  font-size: 15px;
}
small,
p:not(.error, .failed),
.pending {
  color: var(--muted);
  font-size: 13px;
}
.attachments > p,
article,
.summary,
.compare {
  margin-top: 14px;
}
select {
  width: auto;
  font-size: 13px;
  padding: 6px 8px;
  min-height: 34px;
}
.btn {
  min-height: 34px;
  padding: 6px 10px;
  font-size: 13px;
}
article {
  border-top: 1px solid var(--line);
  padding-top: 14px;
}
.info {
  min-width: 0;
}
article .actions {
  flex: none;
  max-width: 100%;
  gap: 16px;
  font-size: 13px;
}
article .actions button {
  gap: 4px;
  color: var(--primary);
  padding-block: 7px;
}
.failed {
  color: #aa2038;
}
.evaluated {
  color: #157256;
}
dialog {
  padding: 22px;
  color: var(--text);
  border: 0;
  border-radius: 14px;
  width: min(920px, 94%);
}
dialog::backdrop {
  background: #1b264a55;
}
.summary {
  padding: 14px;
  margin-bottom: 6px;
  background: #f0efff;
  border-radius: 8px;
}
.summary b,
summary {
  color: var(--primary);
}
.compare {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
}
.metric,
details {
  margin-top: 12px;
}
summary {
  cursor: pointer;
}
.snapshot {
  white-space: pre-wrap;
  margin-top: 10px;
  background: var(--bg);
  padding: 14px;
  border-radius: 8px;
  max-height: 48vh;
  overflow: auto;
}
@media (max-width: 980px) {
  article {
    align-items: flex-start;
    flex-direction: column;
  }
  .compare {
    grid-template-columns: minmax(0, 1fr);
  }
  dialog {
    padding: 16px;
  }
}
@media (max-width: 560px) {
  .attachments {
    padding: 14px;
  }
}
</style>
