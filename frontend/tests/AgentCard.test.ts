import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import type { AgentCard as Card, AgentField } from '../src/api/agent'
import AgentCard from '../src/views/AgentCard.vue'

enableAutoUnmount(afterEach)

const options = [
  { value: 'a', label: '产品经理 · 广州' },
  { value: 'b', label: '产品经理 · 深圳' },
]
function field(name: string, label: string, kind: AgentField['kind'] = 'text'): AgentField {
  return { name, label, kind, required: true }
}
function show(type: string, fields: AgentField[], values: Record<string, unknown> = {}) {
  const card: Card = {
    type,
    fields,
    values,
    missing_fields: [],
    digest: 'first',
    title: '请确认需求',
    description: '核对后再提交',
  }
  return mount(AgentCard, { props: { card, busy: false } })
}
const confirm = '[data-testid="agent-confirm"]'

const mailFields = [
  field('recipient_email', '收件人邮箱'),
  field('subject', '主题'),
  field('body', '正文', 'textarea'),
]
const mail = {
  recipient_email: 'applicant@example.com',
  subject: '线上面试邀请',
  body: '您好，\n请回复方便面试的时间。\n招聘团队',
}

test('邮件暂不发送后仍能编辑，正文换行和收件地址更改都不提交', async () => {
  const view = show('email', mailFields, mail)
  expect(view.text()).toContain('确认后邮件将对外发送')
  expect(view.get(confirm).text()).toBe('确认并发送邮件')
  expect(view.get('[type=email]').attributes('maxlength')).toBe('200')
  expect(view.get('[name=subject]').attributes('maxlength')).toBe('200')
  expect(view.get('[name=body]').attributes('maxlength')).toBe('10000')
  const revised = { ...mail, recipient_email: 'candidate@example.com', body: mail.body + '\n敬上' }
  await view.get('[name=recipient_email]').setValue(revised.recipient_email)
  expect(view.get('.caution').text()).toContain(revised.recipient_email)
  await view.get('[name=body]').trigger('keydown', { key: 'Enter' })
  await view.get('[name=body]').setValue(revised.body)
  await view.get('footer button').trigger('click')
  expect(view.find(confirm).exists()).toBe(false)
  expect(view.get('footer button').text()).toBe('继续编辑')
  await view.get('footer button').trigger('click')
  expect(view.get<HTMLTextAreaElement>('[name=body]').element.value).toBe(revised.body)
  expect(view.emitted('change')?.at(-1)).toEqual([revised])
  expect(view.emitted('confirm')).toBeUndefined()
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')).toEqual([[revised, undefined]])
})

test.each([
  ['recipient_email', 'bad', '有效的收件人邮箱'],
  ['recipient_email', 'user@example.com,other@example.com', '有效的收件人邮箱'],
  ['subject', '主题\nBcc: another@example.com', '单行邮件主题'],
  ['subject', '招聘【岗位待定】', '请替换'],
  ['body', '面试时间为【待补充】。', '请替换'],
  ['body', '时间为[请填写时间]。', '请替换'],
  ['body', ' \n ', '请补充正文'],
])('校验邮件 %s 字段 %s，非法值或占位内容不会提交', async (name, value, hint) => {
  const view = show('email', mailFields, { ...mail, [name]: value })
  expect(view.get('[role=status]').text()).toContain(hint)
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')).toBeUndefined()
  await view.get('[name=' + name + ']').setValue(mail[name as keyof typeof mail])
  expect(view.get(confirm).attributes('disabled')).toBeUndefined()
})

test('招聘卡只回填声明的值，漏填时标出缺项并禁止提交', async () => {
  const view = show('jd', [field('job_title', '岗位名称'), field('salary', '薪资范围')], {
    job_title: '产品经理',
    salary: null,
    extra: '未声明',
  })
  expect(view.get('[role=status]').text()).toBe('请补充薪资范围')
  expect(view.get('[name=salary]').attributes('aria-invalid')).toBe('true')
  await view.get('[name=salary]').setValue('   ')
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
  await view.get('[name=salary]').setValue('20-30K')
  const values = { job_title: '产品经理', salary: '20-30K' }
  expect(view.emitted('change')?.at(-1)).toEqual([values])
  expect(view.emitted('confirm')).toBeUndefined()
  expect(view.get(confirm).text()).toBe('确认生成 JD 和评分标准')
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')).toEqual([[values, undefined]])
  expect(view.props('card').values.salary).toBeNull()
  expect(view.text()).not.toMatch(/自动执行|取消确认/)
})

test('读取检查点不会触发草稿回写，繁忙期间锁定控件', async () => {
  const view = show('jd', [field('location', '地点')])
  await view.setProps({ card: { ...view.props('card'), values: { location: '长沙' } }, busy: true })
  expect(view.get<HTMLInputElement>('[name=location]').element.value).toBe('长沙')
  expect(view.get('fieldset').attributes()).toHaveProperty('disabled')
  await view.get(confirm).trigger('click')
  expect(view.emitted('change')).toBeUndefined()
  expect(view.emitted('confirm')).toBeUndefined()
})

test('同名岗位不自动选择，按用户选择提交 ID 和修改要求', async () => {
  const view = show(
    'edit_jd',
    [
      { ...field('target_id', '目标岗位', 'select'), options },
      field('instruction', '修改要求', 'textarea'),
    ],
    { target_id: 'stale' },
  )
  await view.get('textarea').setValue('改为线上面试')
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
  await view.get('select').setValue('b')
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')?.[0][0]).toEqual({ target_id: 'b', instruction: '改为线上面试' })
})

test('批量删除使用选中的集合，回车和取消所有选择均不会误删', async () => {
  const view = show('delete', [{ ...field('target_ids', '删除对象', 'multiselect'), options }], {
    target_ids: ['a', 'b', 'stale'],
  })
  expect(view.get(confirm).classes()).toContain('danger')
  expect(view.get(confirm).text()).toBe('确认删除')
  await view.get('[value=a]').trigger('keydown', { key: 'Enter' })
  await view.get('[value=a]').setValue(false)
  await view.get('[value=b]').setValue(false)
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
  expect(view.emitted('confirm')).toBeUndefined()
  await view.get('[value=a]').setValue(true)
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')?.[0][0]).toEqual({ target_ids: ['a'] })
})

function resume() {
  const view = show(
    'resume',
    [{ ...field('job_description_id', '岗位', 'select'), options }, field('file', '简历文件', 'file')],
    { job_description_id: 'a', file: '不能用上轮的文件名替代简历' },
  )
  async function choose(file?: File) {
    const input = view.get('input[type=file]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
  }
  return { view, choose }
}

test('阻止无效、空白和过大的简历，支持清除选中项', async () => {
  const { view, choose } = resume()
  await choose()
  expect(view.text()).toContain('请补充简历文件')
  await choose(new File(['示例'], '视频.mp4'))
  expect(view.text()).toContain('不支持该文件格式')
  await choose(new File([], '空文件.txt'))
  expect(view.text()).toContain('简历文件为空')
  await choose(new File([new Uint8Array(10 * 1024 * 1024 + 1)], '长文档.pdf'))
  expect(view.text()).toContain('不能超过 10 MiB')
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
  await choose(new File(['示例'], '合成简历.docx'))
  await view.get('[aria-label="移除简历"]').trigger('click')
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
})

test('简历只随确认提交，草稿和新一轮确认不包含原件', async () => {
  const { view, choose } = resume()
  const file = new File(['示例'], '合成简历.MD')
  await choose(file)
  await view.get('select').setValue('b')
  expect(view.emitted('change')).toEqual([[{ job_description_id: 'b' }]])
  await view.setProps({ card: { ...view.props('card'), values: { job_description_id: 'b' } } })
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')).toEqual([[{ job_description_id: 'b' }, file]])
  await view.setProps({ card: { ...view.props('card'), digest: 'next' } })
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
})

function exam(materials: typeof options = []) {
  return show(
    'exam',
    [
      {
        ...field('question_types', '题型', 'multiselect'),
        options: [
          { value: 'single_choice', label: '单选' },
          { value: 'multiple_choice', label: '多选' },
        ],
      },
      field('question_count', '总题数', 'number'),
      field('total_score', '总分', 'number'),
      { ...field('document_ids', '出题材料', 'multiselect'), required: false, options: materials },
      { ...field('plan_id', '参考面试方案', 'select'), required: false, options: [] },
    ],
    { question_types: ['single_choice'], question_count: 1, total_score: 100 },
  )
}

test('题型数和总分约束，确认时以数值提交，空材料和可选单选保留默认空值', async () => {
  const view = exam()
  expect(view.text()).toContain('暂无可选项')
  await view.get('[value=multiple_choice]').setValue(true)
  expect(view.text()).toContain('每种题型至少 1 题')
  await view.get('[name=question_count]').setValue('101')
  expect(view.get(confirm).attributes()).toHaveProperty('disabled')
  await view.get('[name=question_count]').setValue('3')
  await view.get('[name=total_score]').setValue('2')
  expect(view.text()).toContain('每题至少 1 分')
  await view.get('[name=total_score]').setValue('')
  expect(view.text()).toContain('请补充总分')
  await view.get('[name=total_score]').setValue('60')
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')?.[0][0]).toEqual({
    question_types: ['single_choice', 'multiple_choice'],
    question_count: 3,
    total_score: 60,
    plan_id: '',
    document_ids: [],
  })
})

test('出题材料最多选 10 份，改正后允许提交', async () => {
  const view = exam(Array.from({ length: 11 }, (_, i) => ({ label: '手册' + i, value: 'doc-' + i })))
  for (const row of view.findAll('[name=document_ids]')) await row.setValue(true)
  expect(view.text()).toContain('最多选择 10 份材料')
  await view.get('[value=doc-0]').setValue(false)
  await view.get(confirm).trigger('click')
  expect(view.emitted('confirm')).toHaveLength(1)
})
