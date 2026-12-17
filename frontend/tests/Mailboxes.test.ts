import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { ApiError } from '../src/api'
import { mailApi, type MailLog, type Mailbox } from '../src/api/mailboxes'
import Mailboxes from '../src/views/Mailboxes.vue'
import { notificationRevision } from '../src/api/activity'

const date = '2026-12-15T10:00:00Z'
const settings = {
  email: 'hr@example.com',
  imap_host: 'imap.example.com',
  imap_port: 993,
  imap_security: 'ssl' as const,
  smtp_host: '',
  smtp_port: 465,
  smtp_security: 'ssl' as const,
  enabled: true,
  auto_fetch: false,
  interval_minutes: 30,
  keywords: ['简历', '应聘', '求职'],
  job_titles: ['数据分析师'],
  use_default: false,
}
const box: Mailbox = {
  ...settings,
  id: 'north',
  connection_status: 'untested',
  connection_message: '',
  created_at: date,
  updated_at: date,
  last_test_at: null,
  last_fetch_at: null,
}
const second: Mailbox = { ...box, id: 'south', email: 'local@example.com', enabled: false, keywords: [] }
const log: MailLog = {
  id: 'recent',
  created_at: date,
  trigger: 'manual',
  status: 'success',
  found: 120,
  scanned: 50,
  skipped: 0,
  duplicates: 3,
  saved: 4,
  evaluated: 4,
  failed: 0,
  by_type: { pdf: 3, docx: 1 },
  message: '',
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.spyOn(mailApi, 'list').mockResolvedValue([box])
  vi.spyOn(mailApi, 'logs').mockResolvedValue([])
  vi.spyOn(mailApi, 'attachments').mockResolvedValue({ items: [], total: 0 })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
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

async function render(configId?: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/mailboxes', component: Mailboxes }],
  })
  await router.push({ path: '/mailboxes', query: { config_id: configId } })
  const page = mount(Mailboxes, { global: { plugins: [router] } })
  await flushPromises()
  const button = (label: string) => page.findAll('button').find((b) => b.text() === label)!
  async function click(label: string) {
    await button(label).trigger('click')
    await flushPromises()
  }
  async function submit() {
    await page.get('form').trigger('submit')
    await flushPromises()
  }
  return {
    page,
    button,
    click,
    submit,
    field: (name: string) => page.get<HTMLInputElement>('[name="' + name + '"]'),
  }
}

test('待办定位指定邮箱，切换同页配置同步日志和附件，目标失效时不回退到其他邮箱', async () => {
  vi.mocked(mailApi.list).mockResolvedValue([box, second])
  const { page } = await render(second.id)
  expect(page.get('.mailbox h2').text()).toBe(second.email)
  expect(mailApi.logs).toHaveBeenCalledExactlyOnceWith(second.id)
  expect(mailApi.attachments).toHaveBeenCalledExactlyOnceWith(second.id, 1, 10)
  await page.get('[type=search]').setValue('LOCAL')
  await page.vm.$router.push('/mailboxes?config_id=north')
  await flushPromises()
  expect(page.get('.mailbox h2').text()).toBe(box.email)
  expect(page.get<HTMLInputElement>('[type=search]').element.value).toBe('')
  expect(mailApi.logs).toHaveBeenLastCalledWith(box.id)
  expect(mailApi.attachments).toHaveBeenLastCalledWith(box.id, 1, 10)
  await page.vm.$router.push('/mailboxes?config_id=missing')
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain('已删除或无权访问')
  expect(page.find('.mailbox').exists()).toBe(false)
  expect(mailApi.logs).toHaveBeenCalledTimes(2)
  expect(mailApi.attachments).toHaveBeenCalledTimes(2)
})

test('加载邮箱列表时改点另一待办，仅请求最后指定的邮箱详情', async () => {
  let finish!: (items: Mailbox[]) => void
  vi.mocked(mailApi.list).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  const { page } = await render(second.id)
  await page.vm.$router.push('/mailboxes?config_id=north')
  finish([box, second])
  await flushPromises()
  expect(mailApi.list).toHaveBeenCalledOnce()
  expect(mailApi.logs).toHaveBeenCalledExactlyOnceWith(box.id)
  expect(mailApi.attachments).toHaveBeenCalledExactlyOnceWith(box.id, 1, 10)
})

test('目标邮箱已删除且没有其他配置时，不误查全部历史附件', async () => {
  vi.mocked(mailApi.list).mockResolvedValueOnce([])
  const { page } = await render(box.id)
  expect(page.get('[role=alert]').text()).toContain('已删除或无权访问')
  expect(mailApi.logs).not.toHaveBeenCalled()
  expect(mailApi.attachments).not.toHaveBeenCalled()
})

test('加载失败可重试，搜索地址、切换邮箱同步更新日志及附件范围，停用时禁用抓取', async () => {
  vi.mocked(mailApi.list)
    .mockRejectedValueOnce(new ApiError('FAILED', '列表暂不可用'))
    .mockResolvedValueOnce([box, second])
  vi.mocked(mailApi.logs).mockResolvedValueOnce([log])
  const { page, button, click } = await render()
  expect(page.get('[role=alert]').text()).toContain('列表暂不可用')
  await click('重新加载')
  expect(mailApi.logs).toHaveBeenCalledWith(box.id)
  expect(page.text()).toContain('搜索命中 120')
  const search = page.get('[type=search]')
  await search.setValue('不存在')
  expect(page.text()).toContain('未找到匹配的地址')
  await search.setValue('LOCAL')
  await page.get('.catalog button').trigger('click')
  await flushPromises()
  expect(mailApi.logs).toHaveBeenLastCalledWith(second.id)
  expect(mailApi.attachments).toHaveBeenLastCalledWith(second.id, 1, 10)
  expect(page.text()).not.toContain('搜索命中')
  expect(page.text()).toContain('不限主题')
  expect(button('手动抓取').attributes('disabled')).toBeDefined()
  expect(button('查看最新邮件').attributes('disabled')).toBeDefined()
})

test('新增邮箱的口令、岗位与间隔校验，保存失败保留输入，成功只在本次请求携带口令', async () => {
  vi.mocked(mailApi.list).mockResolvedValueOnce([])
  const store = vi
    .spyOn(mailApi, 'save')
    .mockRejectedValueOnce(new ApiError('DUPLICATE', '邮箱重复'))
    .mockResolvedValueOnce({ ...box, auto_fetch: true })
  const { page, click, submit, field } = await render()
  expect(page.text()).toContain('暂无邮箱配置')
  await click('新增邮箱')
  await field('email').setValue(' hr@example.com ')
  await field('imap_host').setValue('imap.example.com')
  await field('job_titles').setValue('，')
  await submit()
  expect(page.get('[role=alert]').text()).toContain('1 至 10 个岗位')
  await field('job_titles').setValue(' 数据分析师， 数据分析师 ')
  await submit()
  expect(page.get('[role=alert]').text()).toContain('授权码')
  expect(store).not.toHaveBeenCalled()
  expect(field('interval_minutes').attributes('min')).toBe('1')
  await field('password').setValue('synthetic-only')
  await field('auto_fetch').setValue(true)
  expect(page.text()).toContain('停机期间不补抓')
  await submit()
  expect(page.get('[role=alert]').text()).toContain('邮箱重复')
  await submit()
  expect(store).toHaveBeenCalledWith(
    { ...settings, auto_fetch: true, password: 'synthetic-only' },
    undefined,
  )
  expect(page.html()).not.toContain('synthetic-only')
  expect(page.text()).toContain('每 30 分钟抓取')
  expect(page.text()).toContain('邮箱设置已保存')
  await click('编辑配置')
  expect(field('password').element.value).toBe('')
  expect(field('password').element.required).toBe(false)
  expect(field('email').element.readOnly).toBe(true)
  await click('取消')
  expect(page.find('form').exists()).toBe(false)
})

test('编辑时更换服务器需要重新授权，重置清空授权码，普通更新不带密码', async () => {
  const save = vi.spyOn(mailApi, 'save').mockResolvedValue({ ...box, use_default: true })
  const { page, click, field, submit } = await render()
  await click('编辑配置')
  await field('imap_security').setValue('starttls')
  expect(field('password').element.required).toBe(true)
  expect(page.text()).toContain('请重新填写授权码')
  await field('password').setValue('temporary')
  await click('重置')
  expect(field('imap_security').element.value).toBe('ssl')
  expect(field('password').element.value).toBe('')
  await field('use_default').setValue(true)
  await field('keywords').setValue('简历、职位,应聘')
  await submit()
  expect(save).toHaveBeenCalledWith(
    { ...settings, keywords: ['简历', '职位', '应聘'], use_default: true },
    box.id,
  )
  expect(save.mock.calls[0][0]).not.toHaveProperty('password')
  expect(page.text()).toContain('缺少标准时使用通用量表')
})

test('停用邮箱同时关闭自动抓取，间隔下限为一分钟，岗位不超过 100 个字符', async () => {
  vi.mocked(mailApi.list).mockResolvedValueOnce([{ ...box, auto_fetch: true }])
  const save = vi.spyOn(mailApi, 'save').mockResolvedValue({ ...box, enabled: false })
  const { page, click, field, submit } = await render()
  await click('编辑配置')
  await field('enabled').setValue(false)
  expect(field('auto_fetch').element.checked).toBe(false)
  expect(field('auto_fetch').element.disabled).toBe(true)
  await field('interval_minutes').setValue('0')
  expect(field('interval_minutes').element.validity.rangeUnderflow).toBe(true)
  await field('interval_minutes').setValue('1')
  await field('job_titles').setValue('岗'.repeat(101))
  await submit()
  expect(page.get('[role=alert]').text()).toContain('100 个字符')
  await field('job_titles').setValue('数据分析师')
  await submit()
  expect(save).toHaveBeenCalledWith({ ...settings, enabled: false, interval_minutes: 1 }, box.id)
})

test('口令重填后仅发送一次，修订成功后显示已保存的 SMTP 设置', async () => {
  let finish!: (value: Mailbox) => void
  const store = vi.spyOn(mailApi, 'save').mockReturnValueOnce(
    new Promise<Mailbox>((resolve) => {
      finish = resolve
    }),
  )
  const { page, click, field, submit } = await render()
  await click('编辑配置')
  await field('smtp_host').setValue('smtp.example.com')
  await field('smtp_port').setValue('587')
  await field('smtp_security').setValue('starttls')
  await field('password').setValue('synthetic-only')
  await submit()
  await submit()
  expect(store).toHaveBeenCalledOnce()
  expect(page.get('fieldset').attributes('disabled')).toBeDefined()
  finish({ ...box, smtp_host: 'smtp.example.com', smtp_port: 587, smtp_security: 'starttls' })
  await flushPromises()
  expect(page.text()).toContain('smtp.example.com:587')
})

test('连接测试返回 200 仍展示失败状态，成功时清除旧错误，最新邮件只展示转义后的摘要', async () => {
  vi.spyOn(mailApi, 'test')
    .mockResolvedValueOnce({
      ...box,
      last_test_at: date,
      connection_status: 'error',
      connection_message: '认证失败',
    })
    .mockResolvedValueOnce({ ...box, last_test_at: date, connection_status: 'connected' })
  vi.spyOn(mailApi, 'latest')
    .mockResolvedValueOnce(null)
    .mockResolvedValueOnce({
      subject: '<script>test()</script>',
      sender: 'mock@example.com',
      received_at: date,
      filenames: ['简历.pdf'],
    })
    .mockResolvedValueOnce({ subject: '', sender: 'hr@example.com', received_at: '', filenames: [] })
  const { page, click } = await render()
  const revision = notificationRevision.value
  await click('测试连接')
  expect(notificationRevision.value).toBe(revision + 1)
  expect(mailApi.test).toHaveBeenCalledWith(box.id)
  expect(page.text()).toContain('认证失败')
  expect(page.text()).toContain('连接失败')
  await click('测试连接')
  expect(page.text()).not.toContain('认证失败')
  expect(notificationRevision.value).toBe(revision + 2)
  expect(page.text()).toContain('连接正常')
  await click('查看最新邮件')
  expect(page.text()).toContain('收件箱暂无邮件')
  await click('查看最新邮件')
  expect(page.text()).toContain('简历.pdf')
  expect(page.get('.preview').text()).not.toContain(date)
  expect(page.find('script').exists()).toBe(false)
  await click('查看最新邮件')
  expect(page.get('.preview').text()).toContain('时间未知')
  expect(page.get('.preview').text()).toContain('无主题')
  await click('刷新日志')
  expect(page.find('.preview').exists()).toBe(false)
})

test.each([
  ['failed', '抓取失败'],
  ['partial', '部分失败'],
  ['success', '抓取完成'],
  ['running', '正在抓取'],
] as const)(
  '手动抓取按日志状态 %s 展示正确结果，区分搜索、扫描、去重、落盘和评分',
  async (status, text) => {
    const result = { ...log, status, failed: status === 'failed' || status === 'partial' ? 1 : 0 }
    vi.spyOn(mailApi, 'fetch').mockResolvedValueOnce(result)
    vi.mocked(mailApi.logs).mockResolvedValueOnce([]).mockResolvedValueOnce([result])
    const { page, click } = await render()
    vi.mocked(window.confirm).mockReturnValueOnce(false)
    await click('手动抓取')
    expect(mailApi.fetch).not.toHaveBeenCalled()
    await click('手动抓取')
    expect(mailApi.fetch).toHaveBeenCalledWith(box.id)
    expect(mailApi.attachments).toHaveBeenCalledTimes(2)
    expect(page.text()).toContain(text)
    if (status !== 'success') expect(page.text()).not.toContain('抓取完成')
    const row = page.get('[data-testid=mail-log]')
    for (const key of [
      '搜索命中 120',
      '实际扫描 50',
      '重复邮件 3',
      '保存附件 4',
      '评分成功 4',
      'PDF 3',
      'DOCX 1',
    ])
      expect(row.text()).toContain(key)
  },
)

test('网络错误只刷新日志，不再提交。日志读取失败时保留已返回的结果，支持查看历史自动轮询日志', async () => {
  vi.spyOn(mailApi, 'fetch')
    .mockRejectedValueOnce(new ApiError('TIMEOUT', '任务超时'))
    .mockResolvedValueOnce(log)
  vi.mocked(mailApi.logs)
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce([])
    .mockRejectedValueOnce(new Error('断开连接'))
    .mockResolvedValueOnce(
      Array.from({ length: 6 }, (_, i) => ({
        ...log,
        trigger: 'scheduled',
        id: String(i),
        skipped: 20,
        message: '第' + i + '轮',
      })),
    )
  const { page, click } = await render()
  await click('手动抓取')
  expect(page.text()).toContain('任务超时')
  expect(mailApi.fetch).toHaveBeenCalledOnce()
  await click('手动抓取')
  expect(page.text()).toContain('日志读取失败')
  expect(page.text()).toContain('实际扫描 50')
  await click('刷新日志')
  await page.get('[aria-label="日志下一页"]').trigger('click')
  expect(page.text()).toContain('第5轮')
  expect(page.text()).toContain('自动抓取')
  expect(page.text()).toContain('跳过 20')
  expect(mailApi.fetch).toHaveBeenCalledTimes(2)
})

test('确认删除前不写入，删除失败允许重试，删除成功后自动改为查看所有历史附件', async () => {
  const remove = vi
    .spyOn(mailApi, 'remove')
    .mockRejectedValueOnce(new ApiError('BUSY', '抓取进行中'))
    .mockResolvedValueOnce(undefined)
  vi.mocked(window.confirm).mockReturnValueOnce(false)
  const { page, click } = await render()
  await click('删除配置')
  expect(remove).not.toHaveBeenCalled()
  await click('删除配置')
  expect(page.text()).toContain('抓取进行中')
  await click('删除配置')
  expect(remove).toHaveBeenLastCalledWith(box.id)
  expect(page.text()).toContain('已删除配置')
  expect(mailApi.attachments).toHaveBeenLastCalledWith(undefined, 1, 10)
})

test('接口适配按配置或附件标识分别编码，原件下载使用授权请求', async () => {
  vi.restoreAllMocks()
  const http = vi.fn().mockImplementation(async () => Response.json({}))
  vi.stubGlobal('fetch', http)
  await mailApi.list()
  await mailApi.save({ ...settings, password: 'synthetic-only' })
  await mailApi.save(settings, 'a/b')
  await mailApi.remove('a/b')
  await mailApi.test('a/b')
  await mailApi.fetch('a/b')
  await mailApi.logs('a/b')
  await mailApi.latest('a/b')
  await mailApi.attachments('a/b', 2, 10)
  await mailApi.attachments(undefined, 1, 10)
  await mailApi.download('c/d')
  await mailApi.retry('c/d')
  await mailApi.evaluation('e/f')
  expect(
    http.mock.calls.map(
      ([url, init]) => (init.method || 'GET') + ' ' + url.replace('/api/v1/email-configs', ''),
    ),
  ).toEqual([
    'GET ',
    'POST ',
    'PUT /a%2Fb',
    'DELETE /a%2Fb',
    'POST /a%2Fb/test',
    'POST /a%2Fb/fetch',
    'GET /a%2Fb/logs',
    'GET /a%2Fb/latest-email',
    'GET /attachments?page=2&size=10&config_id=a%2Fb',
    'GET /attachments?page=1&size=10',
    'GET /attachments/c%2Fd/file',
    'POST /attachments/c%2Fd/retry',
    'GET /evaluations/e%2Ff',
  ])
  expect(http.mock.calls[2][1].body).not.toContain('password')
})
