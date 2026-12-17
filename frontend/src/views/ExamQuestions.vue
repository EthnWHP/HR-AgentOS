<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { Plus, Trash2, X } from 'lucide-vue-next'
import { labels, type ExamQuestion, type QuestionType } from '../api/exams'

const questions = defineModel<ExamQuestion[]>({ required: true })
defineProps<{ editing: boolean }>()
const list = ref<HTMLElement>()
const abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
const choice = (type: QuestionType) => type === 'single_choice' || type === 'multiple_choice'

function changeType(q: ExamQuestion) {
  q.options = choice(q.question_type) ? ['', ''] : []
  q.correct_answer = ''
}

async function append() {
  const question: ExamQuestion = {
    question_type: 'single_choice',
    question_text: '',
    score: 1,
    options: [],
    correct_answer: '',
    explanation: '',
  }
  changeType(question)
  questions.value.push(question)
  await nextTick()
  list.value?.querySelector<HTMLTextAreaElement>('article:last-of-type textarea')?.focus()
}

function answer(q: ExamQuestion, letter: string) {
  if (q.question_type === 'single_choice') q.correct_answer = letter
  else if (q.correct_answer.includes(letter)) q.correct_answer = q.correct_answer.replace(letter, '')
  else q.correct_answer = [...q.correct_answer, letter].sort().join('')
}

function removeOption(q: ExamQuestion, idx: number) {
  // 移除一个选项后，后续字母和正确答案一起前移。
  q.options.splice(idx, 1)
  q.correct_answer = [...q.correct_answer]
    .filter((l) => l !== abc[idx])
    .map((l) => (abc.indexOf(l) > idx ? abc[abc.indexOf(l) - 1] : l))
    .join('')
}
</script>

<template>
  <div ref="list" class="list">
    <article v-for="(q, i) in questions" :key="i" :aria-label="'第 ' + (i + 1) + ' 题'">
      <div class="heading">
        <b>第 {{ i + 1 }} 题</b>
        <template v-if="editing">
          <select
            v-model="q.question_type"
            :aria-label="'第 ' + (i + 1) + ' 题题型'"
            @change="changeType(q)"
          >
            <option v-for="(name, kind) in labels" :key="kind" :value="kind">{{ name }}</option>
          </select>
          <label class="score"
            ><input
              type="number"
              min="0"
              max="10000"
              step="any"
              v-model.number="q.score"
              :aria-label="'第 ' + (i + 1) + ' 题分值'"
            />分</label
          >
          <button
            class="remove"
            type="button"
            :aria-label="'删除第 ' + (i + 1) + ' 题'"
            @click="questions.splice(i, 1)"
          >
            <Trash2 :size="16" />
          </button>
        </template>
        <template v-else>
          <span>{{ labels[q.question_type] }}</span>
          <strong>{{ q.score }} 分</strong>
        </template>
      </div>
      <template v-if="editing">
        <textarea
          rows="2"
          placeholder="输入题干"
          v-model="q.question_text"
          maxlength="4000"
          :aria-label="'第 ' + (i + 1) + ' 题题干'"
        ></textarea>
        <template v-if="choice(q.question_type)">
          <small>{{ q.question_type === 'single_choice' ? '点选' : '勾选' }}正确答案</small>
          <div class="option" v-for="(_, j) in q.options" :key="j">
            <label>
              <input
                :type="q.question_type === 'single_choice' ? 'radio' : 'checkbox'"
                :name="'answer-' + i"
                :aria-label="'第 ' + (i + 1) + ' 题正确答案 ' + abc[j]"
                :checked="q.correct_answer.includes(abc[j])"
                @change="answer(q, abc[j])"
              />
              {{ abc[j] }}
            </label>
            <input
              type="text"
              v-model="q.options[j]"
              maxlength="1000"
              placeholder="输入选项内容"
              :aria-label="'第 ' + (i + 1) + ' 题选项 ' + abc[j]"
            />
            <button
              type="button"
              class="remove"
              :aria-label="'移除选项 ' + abc[j]"
              :disabled="q.options.length <= 2"
              @click="removeOption(q, j)"
            >
              <X :size="15" />
            </button>
          </div>
          <button
            type="button"
            class="more"
            :disabled="q.options.length >= 26"
            @click="q.options.push('')"
          >
            <Plus :size="15" />添加选项
          </button>
        </template>
        <label v-else class="block"
          >参考答案
          <select v-if="q.question_type === 'true_false'" v-model="q.correct_answer">
            <option value="" disabled>请选择</option>
            <option>正确</option>
            <option>错误</option>
          </select>
          <textarea v-else v-model="q.correct_answer" maxlength="5000" rows="2"></textarea>
        </label>
        <label class="block"
          >解析（选填）<textarea v-model="q.explanation" maxlength="5000" rows="2"></textarea>
        </label>
      </template>
      <template v-else>
        <p class="question">{{ q.question_text }}</p>
        <p
          v-for="(option, j) in q.options"
          :key="j"
          class="line"
          :class="{ correct: q.correct_answer.includes(abc[j]) }"
        >
          <b>{{ abc[j] }}.</b> {{ option }}
        </p>
        <div class="key">
          <p><b>参考答案</b>{{ q.correct_answer }}</p>
          <p v-if="q.explanation"><b>解析</b>{{ q.explanation }}</p>
        </div>
      </template>
    </article>
    <button v-if="editing" class="btn" type="button" @click="append" :disabled="questions.length >= 100">
      <Plus :size="16" />添加题目
    </button>
  </div>
</template>

<style scoped>
article {
  padding: 20px 0;
  overflow-wrap: anywhere;
  border-top: 1px solid var(--line);
}
.heading,
.option,
label:not(.block),
button {
  display: flex;
  align-items: center;
  gap: 8px;
}
.heading {
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.heading span {
  font-size: 12px;
  background: #eeefff;
  padding: 3px 7px;
  border-radius: 5px;
  color: var(--primary);
}
.heading strong,
.score {
  margin-left: auto;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
}
input,
select,
textarea {
  font-size: 14px;
  min-width: 0;
  padding: 7px 10px;
}
.heading select {
  width: 105px;
}
.score input {
  width: 82px;
}
input[type='radio'],
input[type='checkbox'] {
  width: 16px;
  height: 16px;
  accent-color: var(--primary);
  margin: 0;
}
.option {
  margin-top: 8px;
}
.option label {
  min-width: 38px;
  cursor: pointer;
}
.block,
small,
.more {
  display: block;
  color: var(--muted);
  font-size: 13px;
  margin-top: 9px;
}
.block select,
.block textarea {
  margin-top: 5px;
  color: var(--text);
}
.remove {
  padding: 6px;
  border-radius: 6px;
  color: var(--muted);
}
.remove:enabled:hover {
  background: #fff0f2;
  color: #b02d42;
}
.more {
  display: flex;
  color: var(--primary);
}
.btn {
  width: 100%;
  color: var(--primary);
  border-style: dashed;
  margin-top: 12px;
}
p {
  white-space: pre-wrap;
}
.question {
  font-size: 15px;
  margin-bottom: 8px;
}
.line {
  color: var(--muted);
  padding: 3px 0;
}
.line b {
  margin-right: 5px;
}
.correct {
  color: #087a5b;
  font-weight: 550;
}
.key {
  margin-top: 12px;
  background: #f5f7fc;
  font-size: 13px;
  border-radius: 8px;
  color: #394969;
  padding: 10px 12px;
}
.key p + p {
  margin-top: 6px;
}
.key b {
  margin-right: 10px;
}
@media (max-width: 540px) {
  .heading {
    gap: 5px;
  }
  .heading select {
    width: 86px;
  }
  .score input {
    width: 65px;
  }
}
</style>
