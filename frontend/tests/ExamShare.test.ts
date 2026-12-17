import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { reactive } from 'vue'
import { ApiError } from '../src/api'
import { examApi, type SharedExam, type Submitted } from '../src/api/exams'
import ExamShare from '../src/views/ExamShare.vue'

const route = reactive({ params: { token: '' } })
vi.mock('vue-router', () => ({ useRoute: () => route }))

const paper: SharedExam = {
  exam: { title: '入职必修考试', subject: '员工制度', duration_minutes: 60 },
  questions: [
    {
      id: 'single',
      question_type: 'single_choice',
      question_text: '到哪里办理报到？',
      options: ['人事服务台', '财务部'],
      score: 2,
    },
    {
      id: 'multi',
      question_type: 'multiple_choice',
      question_text: '应携带哪些材料？',
      options: ['身份证', '学生证', '学历证书'],
      score: 6,
    },
    {
      id: 'judge',
      question_type: 'true_false',
      question_text: '可以申请延期。',
      options: [],
      score: 2,
    },
    {
      id: 'essay',
      question_type: 'short_answer',
      question_text: '怎样申请转正？',
      options: [],
      score: 10,
    },
  ],
}
const result: Submitted = {
  result_id: 'grade-id',
  score: 16.5,
  full_score: 20,
  questions: [
    { id: 'single', score: 2 },
    { id: 'multi', score: 6 },
    { id: 'judge', score: 1 },
    { id: 'essay', score: 7.5 },
  ],
}
const nameField = 'input[name=student_name]'
const departmentField = 'input[name=department]'
const hour = 60 * 60 * 1000

enableAutoUnmount(afterEach)
beforeEach(() => {
  route.params.token = 'invite-token'
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  vi.spyOn(examApi, 'share').mockResolvedValue(paper)
  vi.spyOn(examApi, 'submit').mockResolvedValue(result)
  // jsdom 不提供原生对话框行为，保留 open 标志便于验证取消和到时关闭。
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true
  })
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false
  })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})

function button(view: VueWrapper, label: string) {
  const found = view.findAll('button').find((item) => item.text() === label)
  if (!found) throw new Error('缺少按钮 ' + label)
  return found
}

async function load() {
  const view = mount(ExamShare)
  await flushPromises()
  return view
}

async function begin() {
  const view = await load()
  await view.get(nameField).setValue(' 李明 ')
  await view.get(departmentField).setValue(' 运营部 ')
  await view.get('form').trigger('submit')
  return view
}

async function submit(view: VueWrapper) {
  await button(view, '提交试卷').trigger('click')
  await button(view, '确认提交').trigger('click')
  await flushPromises()
}

test('用分享令牌取卷，失败后可重新加载，空白姓名或部门不能开考', async () => {
  vi.mocked(examApi.share).mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '取卷失败'))
  const view = await load()
  expect(view.text()).toContain('取卷失败')
  await button(view, '重新加载').trigger('click')
  await flushPromises()
  expect(examApi.share).toHaveBeenLastCalledWith(route.params.token)
  expect(view.text()).toContain(paper.exam.title)
  expect(view.text()).toContain('外部模型阅卷')
  expect(view.text()).not.toContain(paper.questions[0].question_text)
  for (const [name, department] of [
    ['  ', '运营部'],
    ['李明', '  '],
  ]) {
    await view.get(nameField).setValue(name)
    await view.get(departmentField).setValue(department)
    await view.get('form').trigger('submit')
    expect(view.find('.question').exists()).toBe(false)
  }
  vi.advanceTimersByTime(hour)
  expect(examApi.submit).not.toHaveBeenCalled()
})

test('四类题使用题目标识交卷，确认前可返回修改，只显示本次得分', async () => {
  // 即使上游意外多给了字段，页面也不能将整个响应序列化展示。
  const extra = { correct_answer: '隐藏答案', explanation: '隐藏解析' }
  vi.mocked(examApi.share).mockResolvedValueOnce({
    ...paper,
    questions: paper.questions.map((q) => ({ ...q, ...extra })),
  })
  vi.mocked(examApi.submit).mockResolvedValueOnce({
    ...result,
    questions: result.questions.map((q) => ({ ...q, ...extra })),
  })
  const view = await begin()
  expect(view.findAll('fieldset.question')).toHaveLength(4)
  expect(view.text()).not.toMatch(/隐藏答案|隐藏解析/)
  await view.get('input[name=single][value=A]').setValue()
  await view.get('input[name=multi][value=A]').setValue()
  await view.get('input[name=multi][value=C]').setValue()
  await view.get('input[name=judge][value=正确]').setValue()
  await button(view, '提交试卷').trigger('click')
  expect(view.get<HTMLDialogElement>('dialog').element.open).toBe(true)
  await button(view, '继续答题').trigger('click')
  expect(examApi.submit).not.toHaveBeenCalled()
  await view.get('textarea').setValue('在人才系统提出申请。')
  await submit(view)
  expect(examApi.submit).toHaveBeenCalledWith(route.params.token, {
    student_name: '李明',
    department: '运营部',
    answers: [
      { question_id: 'single', answer: 'A' },
      { question_id: 'multi', answer: ['A', 'C'] },
      { question_id: 'judge', answer: '正确' },
      { question_id: 'essay', answer: '在人才系统提出申请。' },
    ],
  })
  expect(view.text()).toContain('考试完成')
  expect(view.get('.score').text()).toContain('16.5 / 20')
  expect(view.findAll('.result li b').map((item) => item.text())).toEqual([
    '2 / 2 分',
    '6 / 6 分',
    '1 / 2 分',
    '7.5 / 10 分',
  ])
  expect(view.text()).not.toMatch(/隐藏答案|隐藏解析|correct_answer|完整数据|标准答案|导出/)
  expect(view.find('textarea').exists()).toBe(false)
  vi.advanceTimersByTime(hour)
  expect(examApi.submit).toHaveBeenCalledOnce()
})

test('倒计时从开考时开始，确认框仍打开时归零也只自动提交一次', async () => {
  const view = await begin()
  expect(view.text()).toContain('60:00')
  await view.get('textarea').setValue('先核对资料')
  vi.advanceTimersByTime(hour - 1000)
  await view.vm.$nextTick()
  expect(view.text()).toContain('00:01')
  await button(view, '提交试卷').trigger('click')
  expect(examApi.submit).not.toHaveBeenCalled()
  vi.advanceTimersByTime(1000)
  await flushPromises()
  expect(examApi.submit).toHaveBeenCalledOnce()
  expect(vi.mocked(examApi.submit).mock.calls[0][1].answers).toContainEqual({
    question_id: 'essay',
    answer: '先核对资料',
  })
  expect(view.text()).toContain('考试完成')
  vi.advanceTimersByTime(3000)
  expect(examApi.submit).toHaveBeenCalledOnce()
})

test('手动交卷仍在阅卷时到达时限，不再发起第二次请求', async () => {
  let finish!: (data: Submitted) => void
  vi.mocked(examApi.submit).mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  const view = await begin()
  vi.advanceTimersByTime(hour - 1000)
  await submit(view)
  expect(examApi.submit).toHaveBeenCalledOnce()
  vi.advanceTimersByTime(3000)
  expect(examApi.submit).toHaveBeenCalledOnce()
  finish(result)
  await flushPromises()
  expect(view.text()).toContain('考试完成')
})

test('重复交卷冲突不会产生新成绩或重新触发自动提交', async () => {
  vi.mocked(examApi.submit).mockRejectedValueOnce(
    new ApiError('EXAM_ALREADY_SUBMITTED', '已提交过试卷', {}, 409),
  )
  const view = await begin()
  await submit(view)
  expect(view.text()).toContain('已提交')
  expect(view.text()).not.toContain('考试完成')
  vi.advanceTimersByTime(hour)
  expect(examApi.submit).toHaveBeenCalledOnce()
})

test('网络异常保留作答，手动重试后可看到分数', async () => {
  vi.mocked(examApi.submit).mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '网络异常'))
  const view = await begin()
  await view.get('textarea').setValue('保留的作答')
  await submit(view)
  expect(view.text()).toContain('网络异常')
  expect(view.get<HTMLTextAreaElement>('textarea').element.value).toBe('保留的作答')
  await submit(view)
  expect(examApi.submit).toHaveBeenCalledTimes(2)
  expect(view.text()).toContain('考试完成')
})

test('离开页面后停止计时，再打开同一链接重新计时且没有上次作答', async () => {
  const view = await begin()
  await view.get('textarea').setValue('未提交作答')
  vi.advanceTimersByTime(10000)
  view.unmount()
  vi.advanceTimersByTime(hour)
  expect(examApi.submit).not.toHaveBeenCalled()
  const reopened = await begin()
  expect(reopened.text()).toContain('60:00')
  expect(reopened.get<HTMLTextAreaElement>('textarea').element.value).toBe('')
})

test('超时自动交卷失败后禁止再编辑，保留原答案供手动重试', async () => {
  vi.mocked(examApi.submit).mockRejectedValueOnce(new Error('private request error'))
  const view = await begin()
  await view.get('input[name=judge][value=错误]').setValue()
  vi.advanceTimersByTime(hour)
  await flushPromises()
  expect(view.get('[role=timer]').text()).toBe('00:00')
  expect(view.get('[role=alert]').text()).not.toContain('private')
  expect(view.get<HTMLFieldSetElement>('fieldset').element.disabled).toBe(true)
  vi.advanceTimersByTime(5000)
  expect(examApi.submit).toHaveBeenCalledOnce()
  await submit(view)
  const calls = vi.mocked(examApi.submit).mock.calls
  expect(calls[1][1]).toEqual(calls[0][1])
  expect(view.text()).toContain('考试完成')
})

test('交卷期间切换分享链接，原考生信息与迟到的成绩不进入新试卷', async () => {
  let finish!: (data: Submitted) => void
  vi.mocked(examApi.submit).mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  const view = await begin()
  await submit(view)
  vi.mocked(examApi.share).mockResolvedValueOnce({
    ...paper,
    exam: { ...paper.exam, title: '另一场考试' },
  })
  route.params.token = 'another-token'
  await flushPromises()
  expect(examApi.share).toHaveBeenLastCalledWith('another-token')
  finish(result)
  await flushPromises()
  expect(view.text()).toContain('另一场考试')
  expect(view.text()).not.toMatch(/李明|运营部|16\.5|考试完成/)
  expect(view.get<HTMLInputElement>(nameField).element.value).toBe('')
})
