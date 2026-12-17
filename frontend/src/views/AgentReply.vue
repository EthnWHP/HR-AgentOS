<script setup lang="ts">
import { shareUrl, isShowcase } from '../platform'
import { computed, onBeforeUnmount, ref } from 'vue'
import {
  ArrowUpRight,
  CircleAlert,
  CircleCheck,
  ClipboardList,
  FilePenLine,
  FileText,
  FileUser,
  Link2,
  ListChecks,
  LoaderCircle,
  MailCheck,
  Sparkles,
  Trash2,
} from 'lucide-vue-next'
import type { AgentArtifact, AgentMessage } from '../api/agent'
import { examApi } from '../api/exams'
import JobPreview from './JobPreview.vue'
import KnowledgeReply from './KnowledgeReply.vue'

const props = defineProps<{
  content: string
  context: AgentMessage['context']
  progress?: string
}>()
const kinds = {
  jd: { label: '职位描述', icon: FileText },
  scoring_criteria: { label: '评分标准', icon: ListChecks },
  resume_evaluation: { label: '简历评价', icon: FileUser },
  interview_plan: { label: '面试方案', icon: ClipboardList },
  exam: { label: '培训试卷', icon: FilePenLine },
  email_submission: { label: '邮件提交记录', icon: MailCheck },
  deleted: { label: '已删除', icon: Trash2 },
}

const running = computed(() => props.context.status === 'processing')
const knowledge = computed(() => props.context.sources?.length || props.context.used_kb !== undefined)
const warning = computed(() => {
  if (props.context.error) return props.context.error
  return {
    processing: '',
    complete: '',
    empty: '未收到正文，请重新发起需求。',
    interrupted: '连接中断，请刷新对话并核对结果。',
    partial: '仅收到部分结果，请核对已生成的内容。',
    failed: '本次请求失败，请检查后重新发起。',
  }[props.context.status]
})

// 只从服务端登记的资源类型与标识构造站内路由，不采用模型生成的链接。
function validId(id: unknown): id is string {
  return typeof id === 'string' && /^[A-Za-z0-9_-]+$/.test(id)
}
function target({ kind, id, stats = {} }: AgentArtifact) {
  if (kind === 'jd') return '/recruitment/jd/' + id
  if (kind === 'scoring_criteria' && validId(stats.job_id))
    return '/recruitment/jd/' + stats.job_id + '?tab=criteria&criteria=' + id
  if (kind === 'resume_evaluation' && validId(stats.job_description_id))
    return '/recruitment/resumes?job=' + stats.job_description_id + '&evaluation=' + id
  if (kind === 'interview_plan' && validId(stats.resume_evaluation_id))
    return '/recruitment/interview-plans?evaluation=' + stats.resume_evaluation_id
  if (kind === 'exam') return '/exams/' + id + '/edit'
}
function caption({ kind, stats = {} }: AgentArtifact) {
  if (kind === 'email_submission') {
    if (isShowcase && stats.status === 'submitted') return '模拟提交成功，未对外发送'
    return stats.status === 'submitted' ? '已提交给服务器，未确认送达' : '提交状态待核对'
  }
  const parts = [kinds[kind].label]
  if (typeof stats.question_count === 'number') parts.push(stats.question_count + ' 题')
  if (typeof stats.total_score === 'number') parts.push(stats.total_score + ' 分')
  if (kind === 'exam') {
    if (typeof stats.failed_blocks === 'number' && stats.failed_blocks)
      parts.push('跳过 ' + stats.failed_blocks + ' 个无效题块')
    if (stats.material_missing) parts.push('未使用文档')
  }
  return parts.join(' · ')
}
const artifacts = computed(() =>
  (props.context.artifacts ?? [])
    .filter((item) => Object.hasOwn(kinds, item.kind) && validId(item.id))
    .map((item) => ({ ...item, to: target(item), caption: caption(item) })),
)
const saved = computed(
  () =>
    props.context.status === 'complete' &&
    props.context.saved &&
    !warning.value &&
    artifacts.value.some((item) => item.kind !== 'deleted' && item.kind !== 'email_submission'),
)

// 分享令牌不进对话历史。点击时用当前作者身份重新读取试卷。
const copying = ref('')
const copied = ref('')
const copyError = ref('')
let left = false
onBeforeUnmount(() => {
  left = true
})
async function copyLink(id: string) {
  if (copying.value) return
  copying.value = id
  copied.value = copyError.value = ''
  try {
    const paper = await examApi.paper(id)
    if (left) return
    if (paper.id !== id || !paper.share_token) throw new Error()
    const url = shareUrl(paper.share_token)
    try {
      await navigator.clipboard.writeText(url)
      copied.value = id
    } catch {
      if (!left) window.prompt('请手动复制答题链接', url)
    }
  } catch {
    copyError.value = '暂时无法复制答题链接，请打开试卷核对。'
  } finally {
    copying.value = ''
  }
}
</script>

<template>
  <div class="reply">
    <KnowledgeReply
      v-if="knowledge"
      agent
      :context="{ ...context, knowledge_base_id: null }"
      :content="content"
      :retryable="false"
    />
    <template v-else>
      <header>
        <Sparkles :size="16" />
        <b>智能助手</b>
        <span v-if="running" role="status"
          ><LoaderCircle :size="13" class="spin" />{{ progress || '正在处理…' }}</span
        >
        <span v-else-if="saved" class="saved"><CircleCheck :size="13" />已保存</span>
      </header>
      <JobPreview v-if="content" :value="content" :streaming="running" />
      <p v-if="warning" class="error" role="alert"><CircleAlert :size="15" />{{ warning }}</p>
    </template>
    <div v-if="artifacts.length" class="results">
      <div v-for="item in artifacts" :key="item.kind + item.id" class="result">
        <component
          :is="item.to ? 'RouterLink' : 'div'"
          class="artifact"
          :data-kind="item.kind"
          data-testid="agent-artifact"
          :to="item.to"
          :title="item.title"
        >
          <component :is="kinds[item.kind].icon" :size="19" />
          <span>
            <small>{{ item.caption }}</small>
            <b>{{ item.title }}</b>
            <template v-if="item.kind === 'email_submission'">
              <small v-if="typeof item.stats?.sender === 'string'"
                >发件人　{{ item.stats.sender }}</small
              >
              <small v-if="typeof item.stats?.recipient_email === 'string'"
                >收件人　{{ item.stats.recipient_email }}</small
              >
            </template>
          </span>
          <ArrowUpRight v-if="item.to" :size="16" />
        </component>
        <button
          v-if="item.kind === 'exam'"
          type="button"
          :disabled="!!copying"
          @click="copyLink(item.id)"
        >
          <Link2 :size="15" />
          {{ copied === item.id ? '链接已复制' : copying === item.id ? '正在读取…' : '复制答题链接' }}
        </button>
      </div>
    </div>
    <p v-if="copyError" role="alert" class="error">{{ copyError }}</p>
  </div>
</template>

<style scoped>
.reply {
  min-width: 0;
  overflow-wrap: anywhere;
}
header,
header span,
.error,
.artifact,
.result button {
  display: flex;
  align-items: center;
  gap: 8px;
}
header,
.result button {
  color: var(--primary);
}
header b {
  color: var(--text);
}
header span {
  font-size: 12px;
  gap: 5px;
}
.saved {
  color: #137853;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (prefers-reduced-motion: reduce) {
  .spin {
    animation: none;
  }
}
.reply :deep(.preview) {
  position: static;
  padding: 0;
  margin: 8px 0 0;
}
.reply :deep(.preview > :last-child) {
  margin-bottom: 0;
}
.error {
  margin-top: 10px;
}
.results {
  margin-top: 12px;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(245px, 100%), 1fr));
  gap: 10px;
}
.result {
  min-width: 0;
  border: 1px solid var(--line);
  border-radius: 10px;
}
svg {
  flex: none;
}
.artifact {
  border-radius: inherit;
  padding: 12px 14px;
  gap: 12px;
}
a.artifact:hover {
  text-decoration: none;
  background: #f7f7ff;
}
.artifact span {
  flex: 1;
  min-width: 0;
}
.artifact b,
.artifact small {
  display: block;
}
.artifact b {
  color: var(--text);
  font-weight: 550;
}
.artifact small,
.artifact[data-kind='deleted'] {
  color: var(--muted);
  font-size: 12px;
}
.result button {
  margin: 0 14px 12px;
  font-size: 13px;
}
.result button:hover {
  text-decoration: underline;
}
</style>
