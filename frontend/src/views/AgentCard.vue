<script setup lang="ts">
import { isShowcase } from '../platform'
import { computed, ref, watch } from 'vue'
import { Check, ClipboardCheck, Mail, Send, Trash2, TriangleAlert, X } from 'lucide-vue-next'
import type { AgentCard, AgentField } from '../api/agent'

const props = defineProps<{ card: AgentCard; busy: boolean }>()
const emit = defineEmits<{
  change: [values: Record<string, unknown>]
  confirm: [values: Record<string, unknown>, file?: File]
}>()
const actions: Record<string, string> = {
  jd: '确认生成 JD 和评分标准',
  edit_jd: '确认修改',
  edit_criteria: '确认修改',
  delete: '确认删除',
  resume: '确认评分',
  interview: '确认生成方案',
  exam: '确认生成试卷',
  email: isShowcase ? '确认模拟发送' : '确认并发送邮件',
}
const hints: Record<string, string> = {
  job_title: '如 AI 产品经理',
  location: '如 上海',
  salary: '如 20–30K',
  experience: '如 3 年以上',
  education: '如 本科及以上',
  recipient_email: '如 candidate@example.com',
}
const deleting = computed(() => props.card.type === 'delete')
const email = computed(() => props.card.type === 'email')
const collapsed = ref(false)
const placeholder =
  /【[^】\n]*(?:待补|待填|待定|待确认|请填|请补)[^】\n]*】|\[[^\]\n]*(?:待补|待填|待定|待确认|请填|请补)[^\]\n]*\]/
const draft = ref<Record<string, unknown>>({})
// 文件仅在当前卡片的浏览器内存中保留，不随文本草稿发送。
const file = ref<File>()
const fileError = ref('')
const pickerId = ref(0)

function clearFile() {
  file.value = undefined
  fileError.value = ''
  pickerId.value++
}

watch(
  () => props.card.digest,
  () => {
    clearFile()
    collapsed.value = false
  },
)
watch(
  () => props.card.values,
  (values) => {
    const next: Record<string, unknown> = {}
    for (const field of props.card.fields) {
      const value = values[field.name]
      if (field.kind === 'file') continue
      if (field.kind === 'multiselect') {
        const allowed = new Set(field.options?.map((o) => o.value))
        next[field.name] = Array.isArray(value) ? value.filter((v) => allowed.has(v)) : []
      } else if (field.kind === 'select') {
        next[field.name] = field.options?.some((o) => o.value === value) ? value : ''
      } else {
        next[field.name] = value ?? ''
      }
    }
    draft.value = next
  },
  { immediate: true, deep: true },
)

function update(name: string, value: unknown) {
  draft.value = { ...draft.value, [name]: value }
  emit('change', draft.value)
}

function input(field: AgentField, event: Event) {
  const el = event.target as HTMLInputElement
  update(field.name, field.kind === 'number' && el.value ? el.valueAsNumber : el.value)
}

function selected(name: string): string[] {
  return draft.value[name] as string[]
}

function toggle(name: string, value: string) {
  const choices = selected(name)
  update(name, choices.includes(value) ? choices.filter((v) => v !== value) : [...choices, value])
}

function chooseFile(event: Event) {
  const picked = (event.target as HTMLInputElement).files?.[0]
  fileError.value = ''
  file.value = undefined
  if (!picked) return
  if (!/\.(pdf|docx?|txt|md|markdown)$/i.test(picked.name)) fileError.value = '不支持该文件格式'
  else if (!picked.size) fileError.value = '简历文件为空'
  else if (picked.size > 10 * 1024 * 1024) fileError.value = '简历不能超过 10 MiB'
  else file.value = picked
}

function empty(field: AgentField) {
  if (!field.required) return false
  if (field.kind === 'file') return !file.value
  if (field.kind === 'multiselect') return !selected(field.name).length
  return !String(draft.value[field.name]).trim()
}

const missing = computed(() => props.card.fields.filter(empty))
const problem = computed(() => {
  if (fileError.value) return fileError.value
  if (missing.value.length) return '请补充' + missing.value.map((field) => field.label).join('、')
  if (email.value) {
    const { recipient_email, subject, body } = draft.value
    if (
      typeof recipient_email !== 'string' ||
      !/^[^\s@;,，；<>]+@[^\s@;,，；<>]+\.[^\s@;,，；<>]+$/.test(recipient_email.trim())
    )
      return '请填写一个有效的收件人邮箱'
    if (typeof subject !== 'string' || !subject.trim() || /[\r\n]/.test(subject))
      return '请填写单行邮件主题'
    if (typeof body !== 'string' || !body.trim()) return '请填写邮件正文'
    if (placeholder.test(subject) || placeholder.test(body)) return '请替换主题和正文中的待补充内容'
  }
  if (props.card.type === 'exam') {
    const count = Number(draft.value.question_count)
    const total = Number(draft.value.total_score)
    if (!Number.isInteger(count) || count < (selected('question_types')?.length || 1) || count > 100)
      return '总题数应为 1 至 100 的整数，每种题型至少 1 题'
    if (!Number.isInteger(total) || total < count || total > 10000)
      return '总分应为不超过 10000 的整数，每题至少 1 分'
    if (selected('document_ids')?.length > 10) return '最多选择 10 份材料'
  }
  return ''
})

function confirm() {
  if (!props.busy && !collapsed.value && !problem.value) emit('confirm', draft.value, file.value)
}
</script>

<template>
  <section
    class="confirmation"
    :class="{ deleting }"
    :aria-label="card.title"
    data-testid="agent-card"
    :data-card-type="card.type"
  >
    <header>
      <TriangleAlert v-if="deleting" :size="18" />
      <Mail v-else-if="email" :size="18" />
      <ClipboardCheck v-else :size="18" />
      <h3>{{ card.title }}</h3>
      <span>{{ email ? '草稿 · 未发送' : '待确认' }}</span>
    </header>
    <p v-if="collapsed" class="description">已暂停发送，可随时继续编辑这份草稿。</p>
    <p v-else-if="card.description" class="description">{{ card.description }}</p>
    <fieldset v-if="!collapsed" class="fields" :class="{ hiring: card.type === 'jd' }" :disabled="busy">
      <div
        v-for="field in card.fields"
        :key="field.name"
        class="field"
        :class="{ wide: email || !['text', 'number'].includes(field.kind), missing: empty(field) }"
      >
        <span class="label">
          {{ field.label }}<span v-if="field.required" aria-hidden="true">*</span>
          <small v-else>选填</small>
          <small v-if="field.kind === 'multiselect' && field.options?.length">
            已选 {{ selected(field.name).length }} 项
          </small>
        </span>
        <select
          v-if="field.kind === 'select'"
          :name="field.name"
          :aria-label="field.label"
          :value="draft[field.name]"
          :required="field.required"
          :aria-invalid="empty(field)"
          @change="input(field, $event)"
        >
          <option value="">{{ field.placeholder || (field.required ? '请选择' : '不选择') }}</option>
          <option v-for="o in field.options" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <div
          v-else-if="field.kind === 'multiselect'"
          role="group"
          :aria-label="field.label"
          :aria-invalid="empty(field)"
          class="choices"
          :class="{ kinds: field.name === 'question_types' }"
        >
          <label v-for="o in field.options" :key="o.value">
            <input
              type="checkbox"
              :name="field.name"
              :value="o.value"
              :checked="selected(field.name).includes(o.value)"
              @change="toggle(field.name, o.value)"
            />
            {{ o.label }}
          </label>
          <small v-if="!field.options?.length">暂无可选项</small>
        </div>
        <template v-else-if="field.kind === 'file'">
          <div class="upload">
            <input
              :key="pickerId"
              type="file"
              :name="field.name"
              :aria-label="field.label"
              :aria-required="field.required"
              :aria-invalid="empty(field)"
              accept=".pdf,.doc,.docx,.txt,.md,.markdown"
              @change="chooseFile"
            />
            <button v-if="file" type="button" aria-label="移除简历" @click="clearFile">
              <X :size="16" />
            </button>
          </div>
          <small>单份不超过 10 MiB，支持 PDF、DOC、DOCX、TXT 和 Markdown。刷新后需重新选择。</small>
        </template>
        <textarea
          v-else-if="field.kind === 'textarea'"
          :name="field.name"
          :aria-label="field.label"
          :placeholder="field.placeholder"
          :required="field.required"
          :aria-invalid="empty(field)"
          :value="String(draft[field.name])"
          :maxlength="card.type === 'jd' || email ? 10000 : 2000"
          :rows="email ? 8 : 3"
          @input="input(field, $event)"
        />
        <input
          v-else
          :type="email && field.name === 'recipient_email' ? 'email' : field.kind"
          :autocomplete="email ? 'off' : undefined"
          :name="field.name"
          :aria-label="field.label"
          :placeholder="field.placeholder || hints[field.name]"
          :required="field.required"
          :aria-invalid="empty(field)"
          :value="draft[field.name]"
          :maxlength="field.name === 'subject' && !email ? 100 : 200"
          @input="input(field, $event)"
        />
      </div>
    </fieldset>
    <p v-if="email && !collapsed" class="caution">
      <TriangleAlert :size="15" />
      <span
        >{{ isShowcase ? '本次只模拟提交，不会发送邮件。' : '确认后邮件将对外发送。' }}请核对收件人<b
          v-if="draft.recipient_email"
        >
          {{ draft.recipient_email }}</b
        >、时间、地点和署名。</span
      >
    </p>
    <footer>
      <span v-if="!collapsed" role="status">{{ problem }}</span>
      <button v-if="email" type="button" class="btn" :disabled="busy" @click="collapsed = !collapsed">
        {{ collapsed ? '继续编辑' : '先不发送' }}
      </button>
      <button
        v-if="!collapsed"
        type="button"
        data-testid="agent-confirm"
        class="btn"
        :class="deleting ? 'danger' : 'primary'"
        :disabled="busy || !!problem"
        @click="confirm"
      >
        <Trash2 v-if="deleting" :size="16" />
        <Send v-else-if="email" :size="16" />
        <Check v-else :size="16" />
        {{ actions[card.type] || '确认提交' }}
      </button>
    </footer>
  </section>
</template>

<style scoped>
.confirmation {
  container-type: inline-size;
  border: 1px solid #d7d9f4;
  padding: clamp(12px, 3%, 20px);
  border-radius: 14px;
  background: #fff;
  box-shadow: 0 3px 14px #24264f08;
  overflow-wrap: anywhere;
}
header,
.label,
footer,
.upload,
.choices label {
  display: flex;
  align-items: center;
  gap: 8px;
}
header {
  color: var(--primary);
}
header svg {
  flex: none;
}
h3 {
  font-size: 16px;
  color: var(--text);
}
header span {
  flex: none;
  margin-left: auto;
  padding: 2px 9px;
  border-radius: 6px;
  font-size: 12px;
  background: #f2f2ff;
}
.description {
  margin-top: 8px;
  white-space: pre-line;
  color: var(--muted);
  font-size: 13px;
}
.caution {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  color: #89510e;
  font-size: 13px;
  margin-top: 10px;
}
.caution svg {
  flex: none;
  margin-top: 2px;
}
.deleting {
  border-color: #f1c8ca;
}
.deleting header,
.deleting .description {
  color: #aa2038;
}
.deleting header span {
  background: #fff2f3;
}
.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 16px;
  min-width: 0;
  border: 0;
  margin: 16px 0 0;
  padding: 0;
}
.field {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 5px;
  align-content: start;
}
.wide {
  grid-column: 1/-1;
}
.label {
  font-size: 13px;
  font-weight: 600;
  gap: 5px;
}
.label span {
  color: #b63748;
}
small {
  font-size: 12px;
  font-weight: 400;
  color: var(--muted);
}
input,
textarea,
select {
  min-width: 0;
  padding: 8px 10px;
}
.missing [aria-invalid='true'] {
  background: #fffaf0;
  border-color: #e1b85b;
}
.choices {
  display: grid;
  max-height: 170px;
  overflow-y: auto;
  border-radius: 8px;
  border: 1px solid var(--line);
  padding: 5px;
}
.kinds {
  grid-template-columns: repeat(auto-fit, minmax(94px, 1fr));
}
.choices label {
  padding: 6px;
  border-radius: 5px;
  cursor: pointer;
}
.choices label:hover {
  background: #f5f6ff;
}
input[type='checkbox'] {
  accent-color: var(--primary);
  flex: none;
  width: 15px;
  height: 15px;
  margin: 0;
}
input[type='file']::file-selector-button {
  font: inherit;
  color: var(--primary);
  cursor: pointer;
  border: 0;
  background: #f2f2ff;
  padding: 4px 8px;
  border-radius: 5px;
  margin-right: 10px;
}
.upload button {
  display: grid;
  color: var(--muted);
  padding: 6px;
}
footer {
  margin-top: 16px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
footer span {
  margin-right: auto;
  color: #91560c;
  font-size: 13px;
}
footer span:empty {
  display: none;
}
@container (min-width: 510px) {
  .hiring {
    grid-template-columns: repeat(6, minmax(0, 1fr));
  }
  .hiring .field:not(.wide) {
    grid-column: span 2;
  }
  .hiring .field:nth-child(-n + 2) {
    grid-column: span 3;
  }
}
@container (max-width: 430px) {
  .fields {
    grid-template-columns: minmax(0, 1fr);
  }
  .btn {
    width: 100%;
    white-space: normal;
  }
}
</style>
