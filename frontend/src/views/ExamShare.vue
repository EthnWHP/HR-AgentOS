<script setup lang="ts">
import { isShowcase } from '../platform'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { CheckCircle2, Clock3, GraduationCap, Send } from 'lucide-vue-next'
import { ApiError } from '../api'
import { examApi, labels, type SharedExam, type Submitted } from '../api/exams'

const route = useRoute()
const paper = ref<SharedExam>()
const student = ref('')
const department = ref('')
const answers = ref<Record<string, string | string[]>>({})
const started = ref(false)
const submitting = ref(false)
const duplicate = ref(false)
const submitted = ref<Submitted>()
const error = ref('')
const confirmation = ref<HTMLDialogElement>()
const receiptHeading = ref<HTMLElement>()
const remaining = ref(0)
let timer: number | undefined
let version = 0

const questions = computed(() => paper.value?.questions ?? [])
const total = computed(() => Number(questions.value.reduce((sum, q) => sum + q.score, 0).toFixed(6)))
const answered = computed(
  () =>
    Object.values(answers.value).filter((value) => (Array.isArray(value) ? value.length : value.trim()))
      .length,
)
const scores = computed(() => new Map(submitted.value?.questions.map((q) => [q.id, q.score])))
const clock = computed(() =>
  [Math.floor(remaining.value / 60), remaining.value % 60]
    .map((n) => String(n).padStart(2, '0'))
    .join(':'),
)

function letter(i: number) {
  return String.fromCharCode(65 + i)
}

async function load() {
  const current = ++version
  window.clearInterval(timer)
  paper.value = submitted.value = undefined
  student.value = department.value = error.value = ''
  started.value = submitting.value = duplicate.value = false
  answers.value = {}
  try {
    const data = await examApi.share(String(route.params.token))
    if (current !== version) return
    paper.value = data
    for (const q of data.questions) answers.value[q.id] = q.question_type === 'multiple_choice' ? [] : ''
  } catch (e) {
    if (current === version) error.value = e instanceof ApiError ? e.message : '无法加载试卷，请稍后重试'
  }
}
watch(() => route.params.token, load, { immediate: true })
onBeforeUnmount(() => {
  version++
  window.clearInterval(timer)
})

function start() {
  if (!paper.value || started.value || !student.value.trim() || !department.value.trim()) return
  started.value = true
  remaining.value = paper.value.exam.duration_minutes * 60
  // 按本地截止时刻计算，后台标签页定时器限速时仍能在恢复后正确对时。
  const deadline = Date.now() + remaining.value * 1000
  timer = window.setInterval(() => {
    remaining.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
    if (!remaining.value) {
      window.clearInterval(timer)
      void submit()
    }
  }, 1000)
}

async function submit() {
  if (!started.value || submitting.value || submitted.value || duplicate.value) return
  confirmation.value?.close()
  const current = version
  submitting.value = true
  error.value = ''
  try {
    const result = await examApi.submit(String(route.params.token), {
      student_name: student.value.trim(),
      department: department.value.trim(),
      answers: questions.value.map((q) => ({ question_id: q.id, answer: answers.value[q.id] })),
    })
    if (version !== current) return
    window.clearInterval(timer)
    submitted.value = result
    answers.value = {}
    await nextTick()
    receiptHeading.value?.focus()
  } catch (e) {
    if (version !== current) return
    duplicate.value = e instanceof ApiError && e.code === 'EXAM_ALREADY_SUBMITTED'
    if (duplicate.value) window.clearInterval(timer)
    error.value = e instanceof ApiError ? e.message : '交卷失败，请稍后重试'
  } finally {
    if (version === current) submitting.value = false
  }
}
</script>

<template>
  <div class="share" :class="{ narrow: !started || submitted || duplicate }">
    <div class="brand">
      <span><GraduationCap :size="23" /></span>HR Agent
      <small>{{ isShowcase ? '培训考试 · 演示模式' : '培训考试' }}</small>
    </div>
    <div v-if="!paper" class="card message" role="status">
      <template v-if="error">
        <p class="error" role="alert">{{ error }}</p>
        <button class="btn" @click="load">重新加载</button>
      </template>
      <p v-else>正在读取试卷…</p>
    </div>
    <form v-else-if="!started" class="card intro" autocomplete="off" @submit.prevent="start">
      <p class="subject">{{ paper.exam.subject }}</p>
      <h1>{{ paper.exam.title }}</h1>
      <div class="meta">
        <span><Clock3 :size="16" /> {{ paper.exam.duration_minutes }} 分钟</span>
        <span>共 {{ questions.length }} 题</span>
        <span>满分 {{ total }} 分</span>
      </div>
      <label
        >考生姓名<input
          name="student_name"
          v-model="student"
          placeholder="请输入姓名"
          required
          maxlength="100"
      /></label>
      <label
        >部门名称<input
          name="department"
          v-model="department"
          placeholder="请输入部门"
          required
          maxlength="100"
      /></label>
      <p class="hint">
        请核对姓名和部门，每人仅可交卷一次。开始后计时，到时自动提交。刷新页面会清空本次作答。
      </p>
      <p
        v-if="
          isShowcase ||
          questions.some((q) => q.question_type === 'true_false' || q.question_type === 'short_answer')
        "
        class="hint"
      >
        {{
          isShowcase
            ? '仅模拟判分，成绩保存在本机浏览器，请使用虚构姓名和部门。'
            : '判断题和简答题可能由外部模型阅卷。'
        }}请勿在答案中填写个人隐私或机密信息。
      </p>
      <button class="btn primary" :disabled="!student.trim() || !department.trim()">开始考试</button>
    </form>
    <section v-else-if="submitted" class="card result" role="status">
      <CheckCircle2 :size="34" />
      <h1 tabindex="-1" ref="receiptHeading">考试完成</h1>
      <p>{{ paper.exam.title }}</p>
      <div class="score">
        <strong>{{ submitted.score }}</strong> / {{ submitted.full_score }} 分
      </div>
      <p class="hint">本次成绩仅在这里展示，刷新或关闭页面后无法再次查看。</p>
      <ol>
        <li v-for="(q, i) in questions" :key="q.id">
          <span>第 {{ i + 1 }} 题 · {{ labels[q.question_type] }}</span>
          <b>{{ scores.get(q.id) }} / {{ q.score }} 分</b>
        </li>
      </ol>
    </section>
    <section v-else-if="duplicate" class="card message">
      <h1>无法重复交卷</h1>
      <p role="alert">{{ error }}</p>
      <p class="hint">如需查询成绩，请联系出题人。</p>
    </section>
    <template v-else>
      <h1>{{ paper.exam.title }}</h1>
      <p class="byline">{{ student }} · {{ department }}</p>
      <div class="card progress">
        <div class="line">
          <span
            >已答 <b>{{ answered }}</b> / {{ questions.length }} 题</span
          >
          <span role="timer" aria-label="剩余时间" :class="{ urgent: remaining <= 300 }"
            ><Clock3 :size="17" />{{ clock }}</span
          >
        </div>
        <progress aria-label="作答进度" :max="questions.length" :value="answered" />
        <p v-if="submitting" role="status">
          {{ remaining ? '正在阅卷，请稍候…' : '时间到，正在自动交卷…' }}
        </p>
        <p v-else-if="error" role="alert" class="error">{{ error }}</p>
      </div>
      <fieldset
        v-for="(q, i) in questions"
        :key="q.id"
        class="card question"
        :data-question-id="q.id"
        :disabled="submitting || !remaining"
        :aria-labelledby="'q-' + q.id"
      >
        <header>
          <span>{{ labels[q.question_type] }}</span>{{ q.score }} 分
        </header>
        <h2 :id="'q-' + q.id">{{ i + 1 }}. {{ q.question_text }}</h2>
        <textarea
          v-if="q.question_type === 'short_answer'"
          v-model="answers[q.id]"
          :aria-labelledby="'q-' + q.id"
          placeholder="请填写答案"
          rows="4"
          maxlength="5000"
        />
        <template v-else-if="q.question_type === 'true_false'">
          <label v-for="value in ['正确', '错误']" :key="value">
            <input type="radio" :name="q.id" :value="value" v-model="answers[q.id]" />{{ value }}
          </label>
        </template>
        <template v-else>
          <label v-for="(option, index) in q.options" :key="index">
            <input
              :type="q.question_type === 'multiple_choice' ? 'checkbox' : 'radio'"
              :name="q.id"
              :value="letter(index)"
              v-model="answers[q.id]"
            />
            <span>{{ letter(index) }}. {{ option }}</span>
          </label>
        </template>
      </fieldset>
      <footer>
        <span>{{ remaining ? '未答 ' + (questions.length - answered) + ' 题' : '答题时间已结束' }}</span>
        <button class="btn primary" :disabled="submitting" @click="confirmation?.showModal()">
          <Send :size="16" />{{ submitting ? '正在阅卷…' : '提交试卷' }}
        </button>
      </footer>
      <dialog ref="confirmation" aria-labelledby="confirm-title">
        <h2 id="confirm-title">确认交卷？</h2>
        <p v-if="answered < questions.length">还有 {{ questions.length - answered }} 道题未作答。</p>
        <p>提交后无法修改答案或再次交卷。</p>
        <footer>
          <button class="btn" @click="confirmation?.close()">继续答题</button>
          <button class="btn primary" @click="submit">确认提交</button>
        </footer>
      </dialog>
    </template>
  </div>
</template>

<style scoped>
.share {
  width: min(780px, calc(100% - 32px));
  margin: 34px auto 56px;
  outline: none;
  overflow-wrap: anywhere;
}
.narrow {
  max-width: 520px;
  margin-top: 8vh;
}
.brand {
  margin-bottom: 24px;
}
.brand small {
  font-size: 14px;
  color: var(--muted);
  letter-spacing: 0;
  font-weight: 500;
  border-left: 1px solid var(--line);
  padding-left: 12px;
  margin-left: 3px;
}
.message,
.intro,
.result {
  padding: clamp(20px, 5vw, 36px);
}
.message {
  display: grid;
  justify-items: center;
  gap: 16px;
}
.subject {
  color: var(--primary);
  font-weight: 600;
  margin-bottom: 6px;
}
h1 {
  font-size: 24px;
}
h2 {
  font-size: 16px;
  line-height: 1.7;
  margin-bottom: 14px;
  white-space: pre-wrap;
}
.meta,
.meta span,
.line,
.line span,
header,
footer,
.result li,
.question label {
  display: flex;
  align-items: center;
  gap: 8px;
}
.meta,
.byline,
.hint,
.result p,
footer,
header {
  color: var(--muted);
}
.meta {
  gap: 18px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--line);
  padding: 12px 0 24px;
}
.intro label {
  display: block;
  margin: 18px 0;
  font-weight: 550;
}
.intro input {
  margin-top: 6px;
  font-weight: 400;
}
.intro button {
  margin-top: 24px;
  width: 100%;
}
.hint {
  font-size: 13px;
  line-height: 1.75;
}
.byline {
  margin: 4px 0 16px;
}
.progress {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 14px 22px;
  box-shadow: 0 3px 12px #1d31500d;
}
.progress p {
  margin-top: 10px;
}
progress {
  display: block;
  width: 100%;
  height: 6px;
  accent-color: var(--primary);
  margin-top: 8px;
}
.line,
header,
footer,
.result li {
  justify-content: space-between;
}
[role='timer'] {
  color: var(--primary);
  font-variant-numeric: tabular-nums;
  font-weight: 650;
  font-size: 17px;
}
[role='timer'].urgent {
  color: #b32740;
}
.question {
  min-width: 0;
  margin: 14px 0 0;
  padding: 22px;
  scroll-margin-top: 100px;
}
header {
  font-size: 13px;
  margin-bottom: 12px;
}
header span {
  font-weight: 550;
  color: var(--primary);
  background: #f1f1ff;
  border-radius: 6px;
  padding: 3px 9px;
}
.question label {
  padding: 10px 14px;
  border: 1px solid var(--line);
  border-radius: 8px;
  cursor: pointer;
  margin-top: 8px;
  gap: 12px;
}
.question label:hover,
.question label:has(:checked) {
  border-color: #aba8f5;
  background: #f6f6ff;
}
.question input {
  flex: none;
  width: 16px;
  height: 16px;
  padding: 0;
  margin: 0;
  accent-color: var(--primary);
}
.question input:focus-visible {
  outline: 2px solid #8a87ff;
  outline-offset: 2px;
}
footer {
  margin-top: 22px;
}
dialog {
  width: min(380px, calc(100% - 32px));
  color: var(--text);
  border: none;
  border-radius: 14px;
  padding: 24px;
}
dialog::backdrop {
  background: #15213b66;
}
dialog footer {
  justify-content: flex-end;
}
.result {
  text-align: center;
}
.result > svg {
  color: #16825c;
}
.result h1 {
  margin: 8px 0 4px;
}
.score {
  margin: 20px auto;
  font-size: 18px;
  background: #f5f5ff;
  border-radius: 10px;
  padding: 12px;
}
.score strong {
  font-size: 36px;
  color: var(--primary);
}
ol {
  padding: 0;
  margin: 16px 0 0;
}
.result li {
  padding: 12px 0;
  border-top: 1px solid var(--line);
}
@media (max-width: 540px) {
  .share {
    margin-top: 18px;
  }
  .brand {
    margin-bottom: 16px;
  }
  h1 {
    font-size: 21px;
  }
  .progress,
  .question {
    padding: 16px;
  }
  .meta {
    font-size: 13px;
    gap: 12px;
  }
}
</style>
