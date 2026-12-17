import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { api, ApiError, type Page } from '../src/api'
import { notificationRevision } from '../src/api/activity'
import {
  agentApi,
  type AgentArtifact,
  type AgentCard,
  type AgentConversation,
  type AgentFinal,
  type AgentMessage,
} from '../src/api/agent'
import AgentWorkspace from '../src/views/AgentWorkspace.vue'

const stamp = '2026-12-15T09:01:00Z'
const session: AgentConversation = {
  id: 'one',
  title: '分析师',
  updated_at: stamp,
  created_at: stamp,
  message_count: 2,
  source: 'workbench',
}
const other = { ...session, id: 'two', title: '运营' }
const url = '/agent?conversation_id='
const field = 'input[name=salary]'
const confirm = '[data-testid=agent-confirm]'
const composer = 'textarea[aria-label=输入消息]'
const card: AgentCard = {
  type: 'jd',
  digest: 'digest',
  title: '确认招聘需求',
  description: '核对后提交',
  values: { salary: '' },
  missing_fields: ['salary'],
  fields: [{ name: 'salary', label: '薪资范围', kind: 'text', required: true }],
}
const job: AgentArtifact = { kind: 'jd', id: 'job', title: '职位说明' }
const result: AgentFinal = {
  response: '请确认',
  artifacts: [],
  message_id: 'final',
  requires_confirmation: true,
  saved: false,
}
const saved: AgentFinal = {
  ...result,
  requires_confirmation: false,
  saved: true,
  response: '已生成',
  artifacts: [job],
}
const mailCard: AgentCard = {
  type: 'email',
  digest: 'mail',
  title: '邮件草稿',
  description: '核对收件人和内容',
  fields: [
    { name: 'recipient_email', label: '收件人邮箱', kind: 'text', required: true },
    { name: 'subject', label: '主题', kind: 'text', required: true },
    { name: 'body', label: '正文', kind: 'textarea', required: true },
  ],
  values: { recipient_email: 'candidate@example.com', subject: '面试邀请', body: '您好，请回复时间。' },
  missing_fields: [],
}
const receipt: AgentFinal = {
  ...saved,
  response: '邮件已提交给 SMTP 服务器，尚无送达回执。',
  artifacts: [
    {
      kind: 'email_submission',
      id: 'mail-1',
      title: '面试邀请',
      stats: { status: 'submitted', recipient_email: 'candidate@example.com', sender: 'hr@example.com' },
    },
  ],
}
function list<T>(items: T[], total = items.length): Page<T> {
  return { items, total, page: 1, size: 30 }
}
function row(
  seq: number,
  content: string,
  status: AgentMessage['context']['status'] = 'complete',
): AgentMessage {
  return {
    id: 'm' + seq,
    seq,
    conversation_id: session.id,
    role: seq % 2 ? 'user' : 'assistant',
    content,
    context: { status },
    created_at: stamp,
  }
}
function wait() {
  let done!: () => void
  const promise = new Promise<void>((resolve) => {
    done = resolve
  })
  return { promise, done }
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.spyOn(agentApi, 'list').mockResolvedValue(list([session, other]))
  vi.spyOn(agentApi, 'create').mockResolvedValue(session)
  vi.spyOn(agentApi, 'messages').mockResolvedValue(list([row(1, '我想招聘'), row(2, '请核对')]))
  vi.spyOn(agentApi, 'pending').mockResolvedValue(card)
  vi.spyOn(agentApi, 'patch').mockResolvedValue(undefined)
  vi.spyOn(agentApi, 'sendEmail').mockResolvedValue(receipt)
  vi.spyOn(agentApi, 'chat').mockImplementation(async (_id, _msg, events) => {
    events.onProgress('route', '意图识别', 'running')
    events.onProgress('route', '意图识别', 'done')
    events.onInterrupt(card)
    return result
  })
  vi.spyOn(agentApi, 'resume').mockImplementation(async (_id, _value, _file, events) => {
    events.onText('生成中')
    events.onArtifact(job)
    return saved
  })
  vi.spyOn(api, 'deleteConversation').mockResolvedValue(undefined)
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})

async function show(id = 'one') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/agent', component: AgentWorkspace },
      { path: '/:match(.*)*', component: { template: '<p>其他页面</p>' } },
    ],
  })
  await router.push(id ? url + id : '/agent')
  const view = mount(RouterView, { global: { plugins: [router] } })
  await flushPromises()
  async function click(selector: string) {
    await view.get(selector).trigger('click')
    await flushPromises()
  }
  async function send(message: string) {
    await view.get(composer).setValue(message)
    await view.get('form').trigger('submit')
    await flushPromises()
  }
  return { view, router, click, send }
}

test('首页示例仅填充，兼容中文输入法、换行、重复按键，首次发送绑定会话且确认前无写入', async () => {
  const { view, router, click } = await show('')
  expect(view.findAll('.starters button')).toHaveLength(7)
  await click('.starters button')
  const input = view.get<HTMLTextAreaElement>(composer)
  expect(input.element.value).toContain('数据分析师')
  for (const options of [
    { shiftKey: true },
    { isComposing: true },
    { repeat: true },
    { keyCode: 229 },
  ]) {
    await input.trigger('keydown', { key: 'Enter', ...options })
  }
  expect(agentApi.create).not.toHaveBeenCalled()
  await input.setValue('上海\n招聘')
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(agentApi.create).toHaveBeenCalledOnce()
  expect(agentApi.chat).toHaveBeenCalledWith('one', '上海\n招聘', expect.anything(), expect.anything())
  expect(router.currentRoute.value.query.conversation_id).toBe('one')
  expect(view.get(confirm).attributes('disabled')).toBeDefined()
  expect(agentApi.resume).not.toHaveBeenCalled()
  expect(view.text()).not.toContain('自动执行')
  expect(view.text()).not.toContain('取消确认')
})

test('邮件示例只填充，草稿出现后回车仍然只提交聊天消息', async () => {
  vi.mocked(agentApi.chat)
    .mockImplementationOnce(async (_id, _msg, events) => {
      events.onInterrupt(mailCard)
      return result
    })
    .mockResolvedValueOnce(result)
  vi.mocked(agentApi.pending).mockResolvedValue(mailCard)
  const { view } = await show('')
  const starter = view.findAll('.starters button').find((b) => b.text() === '起草招聘邮件')
  await starter!.trigger('click')
  const input = view.get<HTMLTextAreaElement>(composer)
  expect(input.element.value).toContain('面试邀请邮件')
  expect(agentApi.chat).not.toHaveBeenCalled()
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(view.get(confirm).text()).toBe('确认并发送邮件')
  expect(view.get('.composer button').text()).toBe('发送消息')
  await input.setValue('确认发送')
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(agentApi.chat).toHaveBeenCalledTimes(2)
  expect(agentApi.sendEmail).not.toHaveBeenCalled()
  expect(agentApi.resume).not.toHaveBeenCalled()
})

test('仅点击邮件确认才提交，修改先落草稿，连点与回读不会再次发送', async () => {
  vi.mocked(agentApi.pending).mockResolvedValueOnce(mailCard)
  const patch = wait()
  const submitted = wait()
  vi.mocked(agentApi.patch).mockReturnValueOnce(patch.promise)
  vi.mocked(agentApi.sendEmail).mockImplementationOnce(async () => {
    await submitted.promise
    return receipt
  })
  const { view, click } = await show()
  const revised = { ...mailCard.values, body: '您好，\n烦请回复线上面试时间。' }
  await view.get('[name=body]').setValue(revised.body)
  await click(confirm)
  await click(confirm)
  expect(agentApi.patch).toHaveBeenCalledWith('one', mailCard.digest, revised)
  expect(agentApi.sendEmail).not.toHaveBeenCalled()
  patch.done()
  await flushPromises()
  expect(agentApi.sendEmail).toHaveBeenCalledWith(
    'one',
    { digest: mailCard.digest, ...revised },
    expect.anything(),
    expect.anything(),
  )
  expect(agentApi.resume).not.toHaveBeenCalled()
  expect(view.get('.composer button').text()).toBe('正在提交邮件…')
  expect(view.get('.composer button').attributes()).toHaveProperty('disabled')
  submitted.done()
  await flushPromises()
  expect(view.find(confirm).exists()).toBe(false)
  expect(view.get('[data-kind=email_submission]').text()).toContain('已提交给服务器，未确认送达')
  expect(view.text()).not.toMatch(/已送达|已保存/)
  vi.mocked(agentApi.pending).mockResolvedValueOnce(null)
  vi.mocked(agentApi.messages).mockResolvedValueOnce(
    list([
      {
        ...row(2, receipt.response),
        context: { status: 'complete', saved: true, artifacts: receipt.artifacts },
      },
    ]),
  )
  await click('.bar button')
  expect(view.get('[data-kind=email_submission]').text()).toContain('candidate@example.com')
  expect(view.get('[data-kind=email_submission]').text()).toContain('hr@example.com')
  expect(agentApi.sendEmail).toHaveBeenCalledOnce()
})

test('服务器明确拒收后显示原原因和新卡，改好地址后需再次点击确认', async () => {
  vi.mocked(agentApi.pending).mockResolvedValueOnce(mailCard)
  vi.mocked(agentApi.sendEmail).mockImplementationOnce(async (_id, _value, events) => {
    events.onInterrupt({ ...mailCard, digest: 'again' })
    return { ...result, response: '邮件被拒收' }
  })
  const { view, click } = await show()
  await click(confirm)
  expect(view.text()).toContain('邮件被拒收')
  expect(view.find('[data-kind=email_submission]').exists()).toBe(false)
  await view.get('[name=recipient_email]').setValue('verified@example.com')
  expect(agentApi.sendEmail).toHaveBeenCalledOnce()
  await click(confirm)
  expect(agentApi.sendEmail).toHaveBeenCalledTimes(2)
  expect(vi.mocked(agentApi.sendEmail).mock.calls[1][1]).toMatchObject({
    digest: 'again',
    recipient_email: 'verified@example.com',
  })
})

test.each([
  new ApiError('MAIL_FORBIDDEN', '无发件权限', {}, 403),
  new ApiError('MAIL_NOT_CONFIGURED', '尚未配置邮箱', {}, 409),
  new ApiError('CONFIRM_AGAIN', '登录状态已刷新，请核对内容并重新确认。', {}, 401),
])('邮件提交前校验失败可保留草稿 %o', async (failure) => {
  vi.mocked(agentApi.pending).mockResolvedValue(mailCard)
  vi.mocked(agentApi.sendEmail).mockRejectedValueOnce(failure)
  const { view, click } = await show()
  await click(confirm)
  expect(view.text()).toContain(failure.message)
  expect(view.get('[name=body]').element).toHaveProperty('value', mailCard.values.body)
  expect(agentApi.sendEmail).toHaveBeenCalledOnce()
})

test.each([
  new ApiError('MAIL_SUBMISSION_UNKNOWN', '邮件提交结果未知，避免重复发送'),
  new ApiError('STREAM_INTERRUPTED', '请重新生成'),
  new ApiError('NETWORK_ERROR', '请稍后重试'),
  new ApiError('HTTP_ERROR', '请稍后重试', {}, 504),
])('提交邮件后结果未知则隐藏旧卡，提示核对并禁止重试 %o', async (failure) => {
  vi.mocked(agentApi.pending).mockResolvedValueOnce(mailCard).mockResolvedValueOnce(null)
  vi.mocked(agentApi.sendEmail).mockRejectedValueOnce(failure)
  const { view, click } = await show()
  await click(confirm)
  expect(view.find(confirm).exists()).toBe(false)
  expect(view.text()).toContain('避免重复发送')
  expect(view.text()).not.toMatch(/请重新生成|请稍后重试|已送达/)
  await click('.bar button')
  expect(agentApi.sendEmail).toHaveBeenCalledOnce()
  expect(view.find(confirm).exists()).toBe(false)
})

test('仅提交一次，确认前写完草稿，随后显示正式产物', async () => {
  const { view, click } = await show()
  const pending = wait()
  vi.mocked(agentApi.patch).mockReturnValueOnce(pending.promise)
  await view.get(field).setValue('20k')
  await click(confirm)
  expect(agentApi.resume).not.toHaveBeenCalled()
  await click(confirm)
  expect(agentApi.patch).toHaveBeenCalledWith('one', 'digest', { salary: '20k' })
  pending.done()
  await flushPromises()
  expect(agentApi.resume).toHaveBeenCalledOnce()
  expect(agentApi.resume).toHaveBeenCalledWith(
    'one',
    { digest: 'digest', salary: '20k' },
    undefined,
    expect.anything(),
    expect.anything(),
  )
  expect(view.get('[data-kind=jd]').attributes('href')).toBe('/recruitment/jd/job')
  expect(view.find(confirm).exists()).toBe(false)
  expect(view.text()).toContain('已保存')
})

test('防抖期间的连续编辑按发出顺序保存，追问保留后端最新字段', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const pending = wait()
  vi.mocked(agentApi.patch).mockReturnValueOnce(pending.promise)
  vi.mocked(agentApi.chat).mockResolvedValueOnce({ ...result, response: '月薪即可' })
  const { view, send } = await show()
  await view.get(field).setValue('1')
  await view.get(field).setValue('12')
  await vi.advanceTimersByTimeAsync(350)
  expect(agentApi.patch).toHaveBeenCalledTimes(1)
  expect(vi.mocked(agentApi.patch).mock.calls[0][2]).toEqual({ salary: '12' })
  await view.get(field).setValue('12K')
  expect(agentApi.patch).toHaveBeenCalledTimes(1)
  pending.done()
  await flushPromises()
  expect(agentApi.patch).toHaveBeenLastCalledWith('one', 'digest', { salary: '12K' })
  expect(view.text()).toContain('已保存填写内容')
  vi.mocked(agentApi.pending).mockResolvedValueOnce({ ...card, values: { salary: '12K' } })
  await send('这个薪资是按月吗')
  expect(view.text()).toContain('月薪即可')
  expect(view.get<HTMLInputElement>(field).element.value).toBe('12K')
  expect(agentApi.resume).not.toHaveBeenCalled()
})

test('切换会话按会话标识回读，删除会话不产生确认操作', async () => {
  const { view, router, click } = await show()
  await click('.history-toggle')
  expect(view.find('aside.expanded').exists()).toBe(true)
  await view.get(field).setValue('15K')
  vi.mocked(agentApi.pending).mockResolvedValueOnce({
    ...card,
    digest: 'second',
    values: { salary: '30K' },
  })
  await click('.open[title=运营]')
  expect(agentApi.patch).toHaveBeenCalledWith('one', 'digest', { salary: '15K' })
  expect(view.get<HTMLInputElement>(field).element.value).toBe('30K')
  expect(router.currentRoute.value.query.conversation_id).toBe('two')
  await click('.open[title=分析师] + .delete')
  expect(view.find(field).exists()).toBe(true)
  await click('.open[title=运营] + .delete')
  expect(api.deleteConversation).toHaveBeenLastCalledWith('two')
  expect(router.currentRoute.value.query.conversation_id).toBeUndefined()
  expect(view.find(field).exists()).toBe(false)
  expect(agentApi.resume).not.toHaveBeenCalled()
})

test('外部切换工作台 URL 时更新内容，离开页面前同步待确认字段', async () => {
  const { view, router } = await show()
  await router.push(url + 'two')
  expect(agentApi.pending).toHaveBeenLastCalledWith('two')
  await view.get(field).setValue('15K')
  await router.push('/elsewhere')
  expect(agentApi.patch).toHaveBeenCalledWith('two', 'digest', { salary: '15K' })
})

test('草稿保存失败可重试，失败期间不丢输入不执行生成', async () => {
  vi.mocked(agentApi.patch).mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '请检查网络'))
  const { view, click } = await show()
  await view.get(field).setValue('15K')
  await click(confirm)
  expect(view.text()).toContain('请检查网络')
  expect(view.get<HTMLInputElement>(field).element.value).toBe('15K')
  expect(agentApi.resume).not.toHaveBeenCalled()
  await click('.draft button')
  expect(view.text()).toContain('已保存填写内容')
})

test.each([
  ['CONFIRMATION_ABANDONED', '该确认已失效'],
  ['CONFIRMATION_MISSING', '该确认已失效'],
  ['CONFIRMATION_DUPLICATE', '该确认已处理'],
])('提交旧卡 %s 提示实际冲突原因并重新读取', async (code, warning) => {
  const { view, click } = await show()
  vi.mocked(agentApi.pending).mockResolvedValueOnce(null)
  vi.mocked(agentApi.resume).mockRejectedValueOnce(new ApiError(code, '已处理', {}, 409))
  await view.get(field).setValue('15K')
  await click(confirm)
  expect(view.text()).toContain(warning)
  expect(view.find(confirm).exists()).toBe(false)
  expect(agentApi.pending).toHaveBeenCalledTimes(2)
})

test('编辑时若卡片已失效，同步后锁定旧操作', async () => {
  const { view, click } = await show()
  vi.mocked(agentApi.pending).mockResolvedValueOnce(null)
  vi.mocked(agentApi.patch).mockRejectedValueOnce(
    new ApiError('CONFIRMATION_DUPLICATE', '已处理', {}, 409),
  )
  await view.get(field).setValue('15K')
  await click(confirm)
  expect(view.text()).toContain('该确认已处理')
  expect(agentApi.resume).not.toHaveBeenCalled()
  expect(view.find(confirm).exists()).toBe(false)
})

test('确认值非法保持当前卡并允许继续填写', async () => {
  const { view, click } = await show()
  vi.mocked(agentApi.resume).mockRejectedValueOnce(
    new ApiError('MISSING_FIELDS', '请填写有效薪资', {}, 422),
  )
  await view.get(field).setValue('?')
  await click(confirm)
  expect(view.text()).toContain('请填写有效薪资')
  expect(view.find(confirm).exists()).toBe(true)
  expect(view.text()).not.toContain('确认 ·')
})

test('另一种业务取代旧卡，仅渲染新卡及废弃提示', async () => {
  vi.mocked(agentApi.chat).mockImplementationOnce(async (_id, _msg, events) => {
    events.onInterrupt({
      ...card,
      type: 'interview',
      digest: 'second',
      title: '面试方案',
      fields: [],
      values: {},
    })
    return { ...result, abandoned: true }
  })
  const { view, send } = await show()
  await send('另起一个面试方案')
  expect(view.text()).toContain('上一张确认卡已失效')
  expect(view.find(field).exists()).toBe(false)
  expect(view.get('[data-testid=agent-card]').attributes('data-card-type')).toBe('interview')
})

test('助手收到新评价与面试方案时刷新待办，其他产物不触发', async () => {
  const initial = notificationRevision.value
  vi.mocked(agentApi.resume).mockImplementationOnce(async (_id, _msg, _file, events) => {
    events.onArtifact(job)
    expect(notificationRevision.value).toBe(initial)
    events.onArtifact({ kind: 'resume_evaluation', id: 'r1', title: '简历评价' })
    events.onArtifact({ kind: 'interview_plan', id: 'p1', title: '面试方案' })
    return saved
  })
  const { view, click } = await show()
  await view.get(field).setValue('15K')
  await click(confirm)
  expect(notificationRevision.value).toBe(initial + 2)
})

test('断流后仅展示已落库的部分产物，恢复历史时不推断整体保存成功', async () => {
  vi.mocked(agentApi.resume).mockImplementationOnce(async (_id, _msg, _file, events) => {
    events.onText('正文')
    events.onArtifact(job)
    throw new ApiError('STREAM_INTERRUPTED', '连接中断')
  })
  const { view, click } = await show()
  await view.get(field).setValue('15K')
  await click(confirm)
  expect(view.text()).toContain('连接中断')
  expect(view.find('[data-kind=jd]').exists()).toBe(true)
  expect(view.find('.saved').exists()).toBe(false)
  vi.mocked(agentApi.pending).mockResolvedValue(null)
  vi.mocked(agentApi.messages).mockResolvedValue(
    list([{ ...row(2, '正文'), context: { status: 'partial', saved: false, artifacts: [job] } }]),
  )
  await click('.bar button')
  expect(view.find('[data-kind=jd]').exists()).toBe(true)
  expect(view.find('.saved').exists()).toBe(false)
  expect(agentApi.resume).toHaveBeenCalledOnce()
})

test('新建会话网络失败用同一请求标识重试，知识问题回读引用', async () => {
  vi.mocked(agentApi.create).mockRejectedValueOnce(new Error())
  vi.mocked(agentApi.chat).mockImplementationOnce(async (_id, _msg, events) => {
    events.onSources({
      count: 1,
      used_kb: true,
      rerank_enabled: false,
      sources: [{ file_name: '手册', document_id: 'doc', chunk_index: 0, score: 1 }],
    })
    return { ...result, requires_confirmation: false, response: '参考手册 [1]' }
  })
  const { view, send } = await show('')
  await send('查看制度')
  expect(view.text()).toContain('请求失败')
  await view.get('form').trigger('submit')
  await flushPromises()
  const calls = vi.mocked(agentApi.create).mock.calls
  expect(calls[0][1]).toEqual(calls[1][1])
  expect(view.text()).toContain('参考手册')
  expect(view.find('details').exists()).toBe(true)
})

test('读取待确认卡失败时禁用发送，刷新可恢复', async () => {
  vi.mocked(agentApi.pending).mockRejectedValueOnce(new Error())
  const { view, click } = await show()
  expect(view.text()).toContain('无法恢复对话')
  expect(view.get(composer).attributes('disabled')).toBeDefined()
  await click('.bar button')
  expect(view.find(field).exists()).toBe(true)
})

test('追问成功但回读确认卡失败，保留回复并禁用过期卡片', async () => {
  const { view, send } = await show()
  vi.mocked(agentApi.pending).mockRejectedValueOnce(new Error())
  vi.mocked(agentApi.chat).mockResolvedValueOnce({ ...result, response: '请填写薪资范围' })
  await send('我应该填写哪个字段？')
  expect(view.text()).toContain('请填写薪资范围')
  expect(view.text()).toContain('确认卡读取失败')
  expect(view.find(confirm).exists()).toBe(false)
})

test('另起需求已作废旧确认时，即使新需求失败也提示作废', async () => {
  const { view, send } = await show()
  vi.mocked(agentApi.chat).mockRejectedValueOnce(
    new ApiError('AGENT_FAILED', '无法生成试卷', { abandoned: true }),
  )
  await send('帮我出试卷')
  expect(view.text()).toContain('无法生成试卷')
  expect(view.text()).toContain('上一张确认卡已失效')
  expect(view.find(confirm).exists()).toBe(false)
})

test('处理中刷新后轮询回读并解除锁定，尝试加载历史按序号去重', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  vi.mocked(agentApi.pending).mockResolvedValue(null)
  vi.mocked(agentApi.messages)
    .mockResolvedValueOnce(list([row(2, '', 'processing')]))
    .mockResolvedValueOnce(list([row(30, '已完成')], 31))
    .mockRejectedValueOnce(new ApiError('NETWORK_ERROR', '失败'))
    .mockResolvedValueOnce(list([row(29, '更早消息'), row(30, '已完成')], 31))
  const { view, click } = await show()
  expect(view.get(composer).attributes('disabled')).toBeDefined()
  await vi.advanceTimersByTimeAsync(2000)
  expect(view.get(composer).attributes('disabled')).toBeUndefined()
  await click('.older')
  expect(view.text()).toContain('读取更早消息失败')
  await click('.older')
  expect(view.text().match(/已完成/g)).toHaveLength(1)
  expect(view.text()).toContain('更早消息')
})

test('停止接收后强制重新读取，不直接重试确认', async () => {
  vi.mocked(agentApi.chat).mockImplementationOnce(async (_id, _msg, _events, signal) => {
    return await new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error())))
  })
  const { view, click, send } = await show()
  await send('帮我招聘')
  await click('.composer button')
  expect(view.text()).toContain('已停止接收')
  expect(view.get(composer).attributes('disabled')).toBeDefined()
})

test('无消息标识时提示历史未保存，仍能新建对话', async () => {
  vi.mocked(agentApi.chat).mockResolvedValueOnce({
    ...result,
    requires_confirmation: false,
    message_id: null,
  })
  const { view, click, send } = await show()
  await send('帮我招聘')
  expect(view.text()).toContain('未写入对话历史')
  await click('.top .primary')
  expect(view.find('.welcome').exists()).toBe(true)
})
