<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChartNoAxesColumn, ChevronDown, History, MessagesSquare, Pencil, X } from 'lucide-vue-next'
import { api, ApiError, type Interview, type InterviewEvaluation } from '../api'

const props = defineProps<{ interview: Interview; disabled?: boolean }>()
const emit = defineEmits<{ saved: [evaluation: InterviewEvaluation] }>()
const report = computed(() => props.interview.evaluation)
const history = computed(() => report.value?.manual_override?.history.slice().reverse() ?? [])
const editor = ref<HTMLDialogElement>()
const saving = ref(false)
const canEdit = computed(
  () =>
    !props.disabled &&
    !saving.value &&
    !!report.value?.dimensions.length &&
    !report.value.insufficient &&
    report.value.total_score != null,
)
const error = ref('')
const notice = ref('')
const note = ref('')
const recommendation = ref('待定')
const scores = ref<(number | null)[]>([])
const facts: Record<string, string> = {
  none: '无具体事实',
  claim: '陈述主张',
  action: '具体行动',
  data: '数据佐证',
}
const followups: Record<string, string> = { none: '未追问', surface: '表层追问', deep: '深入追问' }

function scoreOf(d: InterviewEvaluation['dimensions'][number]) {
  return d.status === 'scored' ? d.score : null
}

// 只提交本次实际变动。首次 AI 评分作对照，不作为下次编辑的初始值。
const changes = computed(() =>
  (report.value?.dimensions ?? []).flatMap((d, i) => {
    const score = scores.value[i]
    return score != null && score !== scoreOf(d) ? [{ name: d.name, score }] : []
  }),
)
const changed = computed(
  () => changes.value.length > 0 || recommendation.value !== report.value?.recommendation,
)

watch(
  () => props.interview.id,
  () => {
    editor.value?.close()
    notice.value = ''
  },
)

function openEditor() {
  const r = report.value
  if (!r || !canEdit.value) return
  scores.value = r.dimensions.map(scoreOf)
  recommendation.value = r.recommendation
  error.value = note.value = notice.value = ''
  editor.value?.showModal()
}

async function save() {
  if (!report.value || !canEdit.value) return
  if (!changed.value) {
    error.value = '请修改至少一项分数或推荐结论'
    return
  }
  if (!note.value.trim()) {
    error.value = '请填写修订原因，便于后续核对'
    return
  }
  const id = props.interview.id
  saving.value = true
  error.value = ''
  try {
    const saved = await api.reviewInterview(id, {
      dimensions: changes.value,
      note: note.value.trim(),
      ...(recommendation.value !== report.value.recommendation
        ? { recommendation: recommendation.value }
        : {}),
    })
    if (id !== props.interview.id || !editor.value) return
    editor.value.close()
    emit('saved', saved)
    notice.value = '已保存修订，当前总分 ' + saved.total_score + ' 分'
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '修订未保存，请检查网络后重试'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section v-if="report" class="interview-report" aria-label="面试评价">
    <header class="overview">
      <div class="score">
        <small>面试总分</small>
        <strong v-if="report.total_score != null" class="total-score">{{ report.total_score }}</strong>
        <b v-else>暂不计分</b>
        <span v-if="report.total_score != null">/ 100</span>
      </div>
      <div class="verdict">
        <strong
          class="decision"
          :class="{
            positive: report.recommendation === '推荐',
            negative: report.recommendation === '不推荐',
          }"
          >{{ report.recommendation }}</strong
        >
        <small
          >{{ report.mode === 'demo' ? '离线示例' : '模型置信度 ' + report.confidence }} · 规则
          {{ report.rule_version }}</small
        >
      </div>
      <button class="btn" :disabled="!canEdit" @click="openEditor"><Pencil :size="15" />修订分数</button>
    </header>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <div v-if="report.insufficient || report.notes.length" class="caution">
      <b>{{ report.insufficient ? '证据不足，建议补充材料后重新分析' : '复核提醒' }}</b>
      <p v-for="item in report.notes" :key="item">{{ item }}</p>
    </div>

    <details v-if="report.manual_override" class="manual-history">
      <summary>
        <History :size="16" />
        <span
          >人工修订 {{ report.manual_override.count }} 次 · AI 原总分
          {{ report.manual_override.original_total_score }} 分
          <small v-if="history.length">最近一次修订原因 · {{ history[0].note }}</small>
        </span>
        <ChevronDown :size="16" />
      </summary>
      <p v-if="!history.length">暂无修订明细</p>
      <div v-for="(entry, i) in history" :key="i" class="revision">
        <b>总分 {{ entry.total_before }} → {{ entry.total_after }}</b>
        <small>{{ entry.operator }} · {{ new Date(entry.at).toLocaleString('zh-CN') }}</small>
        <p v-for="change in entry.changes" :key="change.name">
          {{ change.name }}
          {{ change.before_status === 'insufficient' ? '未评分' : change.before_score }} →
          {{ change.manual_score }}
        </p>
        <p v-if="entry.recommendation">
          推荐结论 {{ entry.recommendation.from }} → {{ entry.recommendation.to }}
        </p>
        <p class="reason">{{ entry.note }}</p>
      </div>
    </details>
    <p v-if="report.summary" class="text">{{ report.summary }}</p>

    <h3><ChartNoAxesColumn :size="17" />评分依据</h3>
    <p class="basis">{{ report.score_basis }}</p>
    <div class="dimensions">
      <div v-for="d in report.dimensions" :key="d.name" class="dimension">
        <header>
          <b>{{ d.name }}</b>
          <small v-if="d.manual">人工 · AI 原分 {{ d.ai_score ?? '未评分' }}</small>
          <small v-else>{{ d.derived ? '问答推导' : '模型评价' }}</small>
          <strong v-if="d.status === 'scored'">{{ d.score }} / {{ d.max }}</strong>
          <small v-else>未评分</small>
        </header>
        <div aria-hidden="true" class="meter">
          <i v-for="n in d.max" :key="n" :class="{ filled: d.status === 'scored' && n <= d.score }"></i>
        </div>
        <p v-if="d.reason"><b v-if="d.manual">原评分依据 · </b>{{ d.reason }}</p>
        <blockquote v-if="d.evidence">{{ d.evidence }}</blockquote>
      </div>
    </div>
    <div v-if="report.strengths.length || report.risks.length" class="findings">
      <div v-if="report.strengths.length">
        <b>优势</b>
        <ul>
          <li v-for="item in report.strengths" :key="item">{{ item }}</li>
        </ul>
      </div>
      <div v-if="report.risks.length">
        <b>待核实事项</b>
        <ul>
          <li v-for="item in report.risks" :key="item">{{ item }}</li>
        </ul>
      </div>
    </div>
    <details v-if="report.risk_signals.length">
      <summary>风险信号与原话 · {{ report.risk_signals.length }} 条 <ChevronDown :size="16" /></summary>
      <div v-for="(risk, i) in report.risk_signals" :key="i" class="risk">
        <b>{{ risk.type }}</b>
        <p>{{ risk.detail }}</p>
        <blockquote v-if="risk.quote">{{ risk.quote }}</blockquote>
      </div>
    </details>

    <h3>
      <MessagesSquare :size="17" />逐题复核 <small>{{ report.qa_pairs.length }} 组问答</small>
    </h3>
    <div class="execution">
      <b
        >面试官追问深度 · {{ report.execution.depth_level }}
        <template v-if="report.execution.depth_score != null"
          >（{{ report.execution.depth_score }} / 4）</template
        >
      </b>
      <span v-if="report.execution.sufficient"
        >追问 {{ report.execution.followup_count }} 组，深入追问
        {{ report.execution.deep_count }} 组</span
      >
      <p v-if="!report.execution.sufficient">{{ report.execution.note }}</p>
      <small>仅评价面试执行，不计入候选人总分。</small>
    </div>
    <details v-for="(pair, i) in report.qa_pairs" :key="i" class="qa-pair">
      <summary>
        <strong>{{ i + 1 }}</strong>
        <span>{{ pair.question }}</span>
        <small :class="{ flagged: pair.verdict !== '切题' }">{{ pair.verdict || '未判定' }}</small>
        <ChevronDown :size="16" />
      </summary>
      <div class="answer">
        <small>
          <template v-if="pair.question_turns?.length">
            第 {{ pair.question_turns.join('、') }} 轮提问 ·
          </template>
          {{ pair.answer_speaker || '候选人' }}
          <template v-if="pair.answer_turns?.length">
            · 第 {{ pair.answer_turns.join('、') }} 轮</template
          >
        </small>
        <p>{{ pair.answer || '未作答' }}</p>
        <div class="labels">
          <span v-if="pair.substance">{{ facts[pair.substance] }}</span>
          <span>{{ followups[pair.followup] || '追问未判定' }}</span>
        </div>
        <p v-if="pair.note" class="reason">{{ pair.note }}</p>
      </div>
    </details>

    <dialog ref="editor" aria-label="修订面试评分" @cancel="saving && $event.preventDefault()">
      <form @submit.prevent="save">
        <header>
          <h2>修订面试评分</h2>
          <button type="button" aria-label="关闭" :disabled="saving" @click="editor?.close()">
            <X :size="20" />
          </button>
        </header>
        <p class="basis">每项 0 至 4 分。系统会重算总分，保留原分、逐题标签和修订记录。</p>
        <fieldset :disabled="!canEdit">
          <div class="grade-row" v-for="(d, i) in report.dimensions" :key="d.name">
            <div>
              <b>{{ d.name }}</b>
              <small
                >AI 原分 {{ (d.manual ? d.ai_score : scoreOf(d)) ?? '未评分' }} · 当前
                {{ scoreOf(d) ?? '未评分' }}</small
              >
            </div>
            <select v-model.number="scores[i]" :aria-label="d.name + '修订分数'">
              <option v-if="d.status !== 'scored'" :value="null">未评分</option>
              <option v-for="n in [0, 1, 2, 3, 4]" :key="n" :value="n">{{ n }} 分</option>
            </select>
          </div>
          <label class="grade-row">
            <b>推荐结论</b>
            <select v-model="recommendation" aria-label="推荐结论">
              <option v-for="v in ['推荐', '待定', '不推荐']" :key="v">{{ v }}</option>
            </select>
          </label>
          <label>
            <b>修订原因</b>
            <textarea
              v-model="note"
              rows="3"
              maxlength="500"
              aria-label="修订原因"
              aria-required="true"
              placeholder="请说明你依据的问答内容和调整理由"
            ></textarea>
          </label>
        </fieldset>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <footer>
          <button type="button" class="btn" :disabled="saving" @click="editor?.close()">取消</button>
          <button type="submit" class="btn primary" :disabled="!canEdit">
            {{ saving ? '保存中…' : '保存修订' }}
          </button>
        </footer>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.interview-report {
  min-width: 0;
  overflow-wrap: anywhere;
  line-height: 1.7;
}
header,
footer,
h3,
summary,
.labels,
.execution {
  display: flex;
  align-items: center;
  gap: 8px;
}
header,
.labels,
.execution {
  flex-wrap: wrap;
}
small,
.basis,
.score {
  color: var(--muted);
}
small {
  display: block;
  font-size: 12px;
  font-weight: 400;
}
.overview {
  background: #f4f5ff;
  border-radius: 10px;
  padding: 15px 18px;
  gap: 14px 24px;
}
.score {
  line-height: 1.15;
}
.score b,
.total-score {
  display: inline-block;
  margin-top: 5px;
  color: var(--primary);
}
.total-score {
  font-size: 32px;
  font-variant-numeric: tabular-nums;
  letter-spacing: -1px;
}
.verdict {
  flex: 1 1 auto;
}
.decision,
.qa-pair summary small,
.labels span {
  display: inline-block;
  background: #edf1f7;
  color: #475873;
  font-size: 12px;
  border-radius: 6px;
  white-space: nowrap;
  padding: 1px 7px;
}
.decision,
.qa-pair summary .flagged,
.caution {
  background: #fff5de;
  color: #935700;
}
.decision {
  margin-bottom: 4px;
  font-size: 14px;
}
.positive,
.qa-pair summary small {
  background: #e5f7ee;
  color: #167152;
}
.negative {
  color: #af2e46;
  background: #ffe9ed;
}
.notice {
  color: #167152;
  margin-top: 10px;
}
.caution,
.execution {
  font-size: 13px;
  padding: 12px 14px;
  border-radius: 8px;
  margin-top: 12px;
}
.text {
  margin-top: 14px;
  white-space: pre-line;
}
h3 {
  margin: 24px 0 6px;
  font-size: 16px;
}
h3 svg,
.manual-history summary,
.dimension strong {
  color: var(--primary);
}
.basis,
.dimension,
.findings,
.answer,
.revision,
.risk {
  font-size: 13px;
}
.dimensions,
.findings {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 270px), 1fr));
  gap: 12px;
  margin: 12px 0;
}
.dimension {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 14px;
}
.dimension header {
  font-size: 14px;
}
.dimension header :last-child {
  margin-left: auto;
}
.meter {
  display: flex;
  gap: 4px;
  margin: 8px 0 12px;
}
.meter i {
  height: 4px;
  flex: 1;
  background: #edf0f6;
  border-radius: 3px;
}
.meter .filled {
  background: #716bec;
}
blockquote {
  color: var(--muted);
  margin: 8px 0 0;
  padding-left: 10px;
  border-left: 2px solid #dce1ee;
}
.findings {
  margin: 18px 0;
}
ul {
  margin: 4px 0 0;
  padding-left: 20px;
}
li::marker {
  color: #8b95b0;
}
.execution {
  background: var(--bg);
  margin-bottom: 8px;
  gap: 2px 14px;
}
.execution small,
.execution p {
  width: 100%;
}
details {
  border-bottom: 1px solid var(--line);
}
summary {
  list-style: none;
  padding: 12px 0;
  cursor: pointer;
  font-weight: 550;
}
summary::-webkit-details-marker {
  display: none;
}
summary svg {
  flex: none;
}
summary svg:last-child {
  margin-left: auto;
  color: var(--muted);
}
details[open] summary svg:last-child {
  transform: rotate(180deg);
}
summary:hover {
  color: var(--primary);
}
.qa-pair summary strong {
  flex: none;
  color: var(--primary);
  background: #f0efff;
  text-align: center;
  min-width: 24px;
  border-radius: 6px;
}
summary span {
  flex: 1;
  min-width: 0;
}
details:not([open]) summary span small,
.qa-pair:not([open]) summary span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.answer,
.revision,
.risk {
  padding: 0 0 14px 8px;
}
.answer {
  padding-left: 32px;
}
.qa-pair[open] summary span,
.answer p,
.reason {
  white-space: pre-wrap;
}
.reason {
  color: var(--muted);
  margin-top: 6px;
}
.labels {
  margin-top: 6px;
}
dialog {
  width: min(500px, 94vw);
  max-height: 90dvh;
  border: 0;
  border-radius: 14px;
  color: inherit;
  padding: 22px;
  box-shadow: 0 18px 80px #19243b22;
}
dialog::backdrop {
  background: #17244666;
}
dialog header {
  justify-content: space-between;
  margin-bottom: 4px;
}
h2 {
  font-size: 18px;
}
fieldset {
  min-width: 0;
  border: 0;
  padding: 0;
  margin: 12px 0;
}
.grade-row {
  display: grid;
  grid-template-columns: 1fr 100px;
  align-items: center;
  gap: 8px;
  border-top: 1px solid var(--line);
  padding: 9px 0;
}
select {
  padding: 6px 8px;
}
textarea {
  display: block;
  margin-top: 6px;
}
footer {
  justify-content: flex-end;
  margin-top: 16px;
}
@media (max-width: 540px) {
  .overview {
    padding: 12px;
    gap: 10px;
  }
  .overview .btn {
    width: 100%;
  }
  .answer {
    padding-left: 0;
  }
  dialog {
    padding: 16px;
  }
}
</style>
