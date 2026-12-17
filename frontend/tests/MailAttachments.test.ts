import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError, type Evaluation } from '../src/api'
import { mailApi, type Attachment } from '../src/api/mailboxes'
import MailAttachments from '../src/views/MailAttachments.vue'
import { notificationRevision } from '../src/api/activity'

const file: Attachment = {
  id: 'file',
  config_id: 'config-a',
  filename: '林一简历.txt',
  subject: '应聘数据分析师',
  created_at: '2026-12-15T12:00:00Z',
  job_title: '数据分析师',
  error: '',
  status: 'evaluated',
  evaluation_id: 'evaluation',
}
const failed: Attachment = { ...file, error: '没有标准', status: 'failed', evaluation_id: null }
const evaluation: Evaluation = {
  id: 'evaluation',
  job_description_id: 'jd',
  job_title: file.job_title,
  criteria_id: 'criteria',
  criteria_version: 2,
  filename: file.filename,
  candidate_name: '林一',
  candidate_position: '经营分析',
  work_years: 2,
  education: '本科',
  school: '示例大学',
  total_score: 80,
  model_score: 40,
  status: 'pending',
  mode: 'live',
  created_at: file.created_at,
  updated_at: file.created_at,
  metrics: [{ name: '技能', score: 40, max: 50, reason: '掌握窗口函数' }],
  resume_text: '候选人原文<script>test()</script>',
  criteria_content: '技能满分50',
  jd_content: '分析经营指标',
}

function deferred<T>() {
  let finish!: (value: T) => void
  const promise = new Promise<T>((resolve) => {
    finish = resolve
  })
  return { promise, finish }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.spyOn(mailApi, 'attachments').mockResolvedValue({ items: [file], total: 1 })
  vi.spyOn(mailApi, 'evaluation').mockResolvedValue(evaluation)
  vi.spyOn(mailApi, 'download').mockResolvedValue(new Blob(['原件']))
  vi.spyOn(mailApi, 'retry').mockResolvedValue(file)
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true
  })
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false
    this.dispatchEvent(new Event('close'))
  })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function open(configId?: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/mailboxes', component: {} },
      { path: '/recruitment/resumes', component: {} },
    ],
  })
  await router.push('/mailboxes')
  const wrapper = mount(MailAttachments, {
    global: { plugins: [router] },
    props: { configId, disabled: false, revision: 0 },
  })
  await flushPromises()
  async function click(name: string) {
    const button = wrapper.findAll('button').find((button) => button.text() === name)
    expect(button).toBeDefined()
    await button!.trigger('click')
    await flushPromises()
  }
  return { wrapper, click }
}

test('按配置分页、查看本人的全部邮箱，切换时清除旧邮箱的筛选范围', async () => {
  vi.mocked(mailApi.attachments).mockResolvedValueOnce({ items: [file], total: 11 })
  const { wrapper } = await open('config-a')
  expect(mailApi.attachments).toHaveBeenLastCalledWith('config-a', 1, 10)
  await wrapper.get('[aria-label="附件下一页"]').trigger('click')
  await flushPromises()
  expect(mailApi.attachments).toHaveBeenLastCalledWith('config-a', 2, 10)
  await wrapper.get('select').setValue('all')
  await flushPromises()
  expect(mailApi.attachments).toHaveBeenLastCalledWith(undefined, 1, 10)
  expect(wrapper.text()).toContain('邮箱编号 config-a')
  await wrapper.setProps({ configId: 'config-b' })
  await flushPromises()
  expect(mailApi.attachments).toHaveBeenLastCalledWith('config-b', 1, 10)
  expect(wrapper.get<HTMLSelectElement>('select').element.value).toBe('current')
  // 即使接口意外返回了其他邮箱的记录，也不能展示在选中的邮箱下。
  expect(wrapper.text()).not.toContain(file.filename)
  expect(wrapper.get('[role=alert]').text()).toContain('无法加载附件')
})

test('无可用配置时查看历史附件，列表失败可刷新，抓取后自动重读', async () => {
  vi.mocked(mailApi.attachments)
    .mockRejectedValueOnce(new ApiError('FAIL', '查询失败'))
    .mockResolvedValueOnce({ items: [], total: 0 })
    .mockResolvedValueOnce({
      items: [{ ...file, status: 'pending', evaluation_id: null, subject: '' }],
      total: 1,
    })
  const { wrapper, click } = await open()
  expect(wrapper.get('select').attributes('disabled')).toBeDefined()
  expect(wrapper.get('[role=alert]').text()).toBe('查询失败')
  await click('刷新附件')
  expect(wrapper.text()).toContain('暂无简历附件')
  await wrapper.setProps({ revision: 1 })
  await flushPromises()
  expect(wrapper.text()).toContain('待评分')
  expect(wrapper.text()).toContain('无主题')
  expect(wrapper.text()).not.toContain('重试评分')
  expect(wrapper.text()).not.toContain('查看评价')
  expect(mailApi.attachments).toHaveBeenLastCalledWith(undefined, 1, 10)
})

test('删除简历评价后保留邮箱原件，不显示重试或失效的评价入口', async () => {
  vi.mocked(mailApi.attachments).mockResolvedValueOnce({
    items: [{ ...file, evaluation_id: null }],
    total: 1,
  })
  const { wrapper } = await open('config-a')
  expect(wrapper.text()).toContain('评价已删除')
  expect(wrapper.text()).toContain('下载原件')
  expect(wrapper.text()).not.toContain('查看评价')
  expect(wrapper.text()).not.toContain('重试评分')
})

test('旧邮箱的列表响应晚到，不能覆盖当前邮箱', async () => {
  const pending = deferred<{ items: Attachment[]; total: number }>()
  vi.mocked(mailApi.attachments)
    .mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce({ items: [], total: 0 })
  const { wrapper } = await open('config-a')
  expect(wrapper.text()).toContain('读取附件')
  await wrapper.setProps({ configId: 'config-b' })
  pending.finish({ items: [file], total: 1 })
  await flushPromises()
  expect(wrapper.text()).not.toContain(file.filename)
  expect(wrapper.text()).toContain('暂无简历附件')
})

test('按评价标识回读原文、明细和评分依据，只读且不执行内嵌 HTML，关闭后移除正文', async () => {
  const { wrapper, click } = await open('config-a')
  await click('查看评价')
  expect(mailApi.evaluation).toHaveBeenCalledWith('evaluation')
  const dialog = wrapper.get('dialog[open]')
  expect(dialog.text()).toContain('综合评分 80')
  expect(dialog.text()).toContain('原始得分 40')
  expect(dialog.text()).toContain('岗位标准 v2')
  expect(dialog.text()).toContain(evaluation.resume_text)
  expect(dialog.text()).toContain(evaluation.criteria_content)
  expect(dialog.text()).toContain(evaluation.jd_content)
  expect(dialog.text()).toContain('掌握窗口函数')
  expect(dialog.find('script,input,textarea,.snapshot a').exists()).toBe(false)
  expect(dialog.findAll('a')).toHaveLength(1)
  expect(dialog.get('a').attributes('href')).toBe('/recruitment/resumes?evaluation=evaluation')
  await click('关闭')
  expect(wrapper.text()).not.toContain(evaluation.resume_text)
  expect(wrapper.emitted('busy')).toEqual([[true], [false]])
  vi.mocked(mailApi.evaluation).mockResolvedValueOnce({
    ...evaluation,
    mode: 'demo',
    candidate_name: '',
    criteria_version: null,
    model_score: 80,
    metrics: [{ name: '技能', score: 80, max: 100, reason: '' }],
    jd_content: '',
  })
  await click('查看评价')
  expect(dialog.text()).toContain('演示分')
  expect(dialog.text()).toContain('通用标准')
  expect(dialog.text()).toContain('未提供评分理由')
  await wrapper.setProps({ configId: 'config-b' })
  expect(wrapper.find('dialog[open]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain(evaluation.resume_text)
})

test('拒绝不匹配的评价，切换配置时丢弃迟到的评价', async () => {
  const later = deferred<Evaluation>()
  vi.mocked(mailApi.evaluation)
    .mockResolvedValueOnce({ ...evaluation, id: 'unknown' })
    .mockReturnValueOnce(later.promise)
  const { wrapper, click } = await open('config-a')
  await click('查看评价')
  expect(wrapper.get('[role=alert]').text()).toContain('附件处理失败')
  await click('查看评价')
  await wrapper.setProps({ configId: 'config-b' })
  later.finish(evaluation)
  await flushPromises()
  expect(wrapper.text()).not.toContain(evaluation.resume_text)
  expect(wrapper.find('dialog[open]').exists()).toBe(false)
  expect(wrapper.emitted('busy')).toEqual([[true], [false], [true], [false]])
})

test('重试失败的业务状态不能显示为成功，成功后改为查看评价，阻止重复提交', async () => {
  const later = deferred<Attachment>()
  vi.mocked(mailApi.attachments).mockResolvedValueOnce({ items: [failed], total: 1 })
  vi.mocked(mailApi.retry)
    .mockResolvedValueOnce({ ...failed, error: '模型超时' })
    .mockReturnValueOnce(later.promise)
  const { wrapper, click } = await open('config-a')
  expect(wrapper.text()).toContain('没有标准')
  const revision = notificationRevision.value
  await click('重试评分')
  expect(notificationRevision.value).toBe(revision)
  expect(mailApi.retry).toHaveBeenCalledWith(file.id)
  expect(wrapper.text()).toContain('模型超时')
  expect(wrapper.text()).not.toContain('已评分')
  await click('重试评分')
  await click('重试评分')
  expect(mailApi.retry).toHaveBeenCalledTimes(2)
  expect(wrapper.text()).toContain('处理中')
  later.finish(file)
  await flushPromises()
  expect(notificationRevision.value).toBe(revision + 1)
  expect(wrapper.text()).toContain('已评分')
  expect(wrapper.text()).toContain('查看评价')
  expect(wrapper.text()).not.toContain('模型超时')
})

test('重试响应必须是同一附件，父组件禁用时不能触发操作', async () => {
  vi.mocked(mailApi.attachments).mockResolvedValueOnce({ items: [failed], total: 1 })
  vi.mocked(mailApi.retry).mockResolvedValueOnce({ ...file, config_id: 'other' })
  const { wrapper, click } = await open('config-a')
  await wrapper.setProps({ disabled: true })
  await click('重试评分')
  expect(mailApi.retry).not.toHaveBeenCalled()
  await wrapper.setProps({ disabled: false })
  await click('重试评分')
  expect(wrapper.text()).toContain('附件处理失败')
  expect(wrapper.text()).not.toContain('已评分')
})

test('重试期间后台抓取更新，操作结束后再刷新列表', async () => {
  const waiting = deferred<Attachment>()
  vi.mocked(mailApi.attachments).mockResolvedValueOnce({ items: [failed], total: 1 })
  vi.mocked(mailApi.retry).mockReturnValueOnce(waiting.promise)
  const { wrapper, click } = await open('config-a')
  await click('重试评分')
  await wrapper.setProps({ revision: 2 })
  expect(mailApi.attachments).toHaveBeenCalledOnce()
  waiting.finish(file)
  await flushPromises()
  expect(mailApi.attachments).toHaveBeenCalledTimes(2)
  expect(wrapper.text()).toContain('已评分')
})

test('下载按附件标识请求，拒绝时不触发下载，成功后释放临时地址', async () => {
  const save = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const revoke = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:mail', revokeObjectURL: revoke })
  vi.mocked(mailApi.download).mockRejectedValueOnce(new ApiError('NOT_FOUND', '附件不可用'))
  const { wrapper, click } = await open()
  await click('下载原件')
  expect(wrapper.text()).toContain('附件不可用')
  expect(save).not.toHaveBeenCalled()
  await click('下载原件')
  expect(mailApi.download).toHaveBeenCalledWith(file.id)
  expect(save).toHaveBeenCalledOnce()
  expect(revoke).toHaveBeenCalledWith('blob:mail')
  expect(wrapper.text()).not.toContain('附件不可用')
})

test('离开页面后即使原件返回也不能下载', async () => {
  const later = deferred<Blob>()
  const save = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  vi.mocked(mailApi.download).mockReturnValueOnce(later.promise)
  const { wrapper, click } = await open()
  await click('下载原件')
  wrapper.unmount()
  later.finish(new Blob())
  await flushPromises()
  expect(save).not.toHaveBeenCalled()
})
