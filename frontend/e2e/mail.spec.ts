import { expect, test, type Page, type Response } from '@playwright/test'
import { readFile, writeFile } from 'node:fs/promises'
import type { Attachment, LatestEmail, Mailbox, MailLog } from '../src/api/mailboxes'
import type { Evaluation } from '../src/api/types'

// 仅供 browser_mail.py 启动。临时库、合成账号和回环 TLS 邮箱三者缺一不可。
test.skip(process.env.M11_ISOLATED !== '1', '请通过 backend/tests/integration/browser_mail.py 执行')
test.use({ trace: 'off', screenshot: 'off', video: 'off', viewport: { width: 1440, height: 1120 } })
const live = process.env.LIVE_MAIL === '1'
const root = 'email-configs'

function env(key: string) {
  const value = process.env[key]
  if (!value) throw new Error('缺少隔离环境参数 ' + key)
  return value
}

function response(page: Page, method: string, path: string) {
  return page.waitForResponse(
    (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
    { timeout: 150_000 },
  )
}

async function readJson<T>(res: Response): Promise<T> {
  expect(res.ok(), new URL(res.url()).pathname + ' HTTP ' + res.status()).toBe(true)
  const raw = await res.text()
  expect(raw.includes(env('MAIL_SENDER_PASSWORD'))).toBe(false)
  return JSON.parse(raw)
}

async function login(page: Page, role: 'ADMIN' | 'USER') {
  await page.goto('/login')
  await page.getByLabel('用户名').fill(env('M11_' + role))
  await page.getByLabel('密码').fill(env('M11_' + role + '_PASSWORD'))
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL('/dashboard')
  await expect(page.locator('.mode')).toHaveText(live ? 'Dify 生成' : '离线模板')
}

async function createOwnMailbox(page: Page) {
  const nav = page.locator('#sidebar nav')
  const [initial, allAttachments] = await Promise.all([
    response(page, 'GET', root),
    response(page, 'GET', root + '/attachments'),
    nav.getByRole('link', { name: '邮箱管理', exact: true }).click(),
  ])
  await expect(page).toHaveURL('/mailboxes')
  expect(await readJson<Mailbox[]>(initial)).toEqual([])
  expect(await readJson<{ total: number }>(allAttachments)).toMatchObject({ total: 0 })
  const input = (name: string) => page.locator('[name="' + name + '"]')
  await page.getByRole('button', { name: '新增邮箱', exact: true }).click()
  await input('email').fill(env('MAIL_SENDER'))
  await input('password').fill(env('MAIL_SENDER_PASSWORD'))
  await input('imap_host').fill(env('MAIL_SMTP_HOST'))
  await input('imap_port').fill(env('M11_IMAP_PORT'))
  await input('smtp_host').fill(env('MAIL_SMTP_HOST'))
  await input('smtp_port').fill(env('MAIL_SMTP_PORT'))
  await input('job_titles').fill('数据分析师')
  await input('use_default').check()
  const [create] = await Promise.all([
    response(page, 'POST', root),
    page.getByRole('button', { name: '保存邮箱', exact: true }).click(),
  ])
  const box = await readJson<Mailbox>(create)
  expect('password' in box).toBe(false)
  expect(box.enabled && box.use_default && !box.auto_fetch).toBe(true)
  await expect(page.getByText('邮箱设置已保存', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: '刷新附件', exact: true })).toBeEnabled()
  return box
}

type MailArtifact = { id: string; kind: string; stats: { status: string } }
type Frame = {
  thread_id: string
  code: string
  payload?: { card: { type: string } }
  artifacts: MailArtifact[]
  saved: boolean
  requires_confirmation: boolean
}

async function stream(res: Response) {
  expect(res.status()).toBe(200)
  expect(res.headers()['content-type']).toContain('text/event-stream')
  const all = [...(await res.text()).matchAll(/^event: (\w+)\r?\ndata: ([^\n]+)/gm)].map(
    ([, event, data]) => ({ event, data: JSON.parse(data) as Frame }),
  )
  const error = all.find((frame) => frame.event === 'error')
  if (error) throw new Error('邮件操作失败 ' + error.data.code)
  expect(all.map((frame) => frame.event).slice(-2)).toEqual(['final', 'done'])
  return {
    card: all.find((frame) => frame.event === 'interrupt')?.data.payload?.card,
    final: all[all.length - 2].data,
  }
}

test('招聘邮箱抓取与评分、重复检查、人工确认发送至隔离 SMTP', async ({
  page,
  browser,
  baseURL,
}, info) => {
  test.setTimeout(live ? 360_000 : 90_000)
  expect(baseURL).toBe('http://127.0.0.1:3016')
  expect(env('MAIL_SMTP_HOST')).toBe('127.0.0.1')
  expect(env('MAIL_SENDER')).toBe('hr@example.com')
  const capture = async (target: Page, name: string) => {
    await target.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage: true,
      animations: 'disabled',
      mask: [target.locator('#account, input[type=password]')],
      maskColor: '#e4e8f2',
    })
  }

  await login(page, 'ADMIN')
  const action = (name: string) => page.getByRole('button', { name, exact: true })
  const box = await createOwnMailbox(page)
  const path = root + '/' + box.id
  const [check] = await Promise.all([response(page, 'POST', path + '/test'), action('测试连接').click()])
  expect((await readJson<Mailbox>(check)).connection_status).toBe('connected')
  const [list] = await Promise.all([response(page, 'GET', root), page.reload()])
  expect((await readJson<Mailbox[]>(list))[0].connection_status).toBe('connected')
  const [preview] = await Promise.all([
    response(page, 'GET', path + '/latest-email'),
    action('查看最新邮件').click(),
  ])
  const latest = await readJson<LatestEmail>(preview)
  expect(latest.filenames).toEqual(['林清禾简历.txt'])
  await expect(page.getByText(latest.subject, { exact: true })).toBeVisible()
  await expect(action('手动抓取')).toBeEnabled()
  await capture(page, '01-connected')

  async function fetchMail() {
    page.once('dialog', (dialog) => dialog.accept())
    const [res] = await Promise.all([
      response(page, 'POST', path + '/fetch'),
      action('手动抓取').click(),
    ])
    const log = await readJson<MailLog>(res)
    expect(log.status).toBe('success')
    expect(log.trigger).toBe('manual')
    expect([log.found, log.scanned, log.failed]).toEqual([1, 1, 0])
    return log
  }

  const [first, attachmentRead] = await Promise.all([
    fetchMail(),
    response(page, 'GET', root + '/attachments'),
  ])
  expect([first.saved, first.evaluated, first.duplicates]).toEqual([1, 1, 0])
  expect(first.by_type).toEqual({ txt: 1 })
  const batch = await readJson<{ items: Attachment[]; total: number }>(attachmentRead)
  expect(batch.total).toBe(1)
  const [attachment] = batch.items
  expect(attachment.status).toBe('evaluated')
  expect(attachment.job_title).toBe('数据分析师')
  const [file] = await Promise.all([
    response(page, 'GET', root + '/attachments/' + attachment.id + '/file'),
    action('下载原件').click(),
  ])
  expect((await file.body()).equals(await readFile('../docs/examples/screening/resume.txt'))).toBe(true)
  const [evaluationRead] = await Promise.all([
    response(page, 'GET', root + '/evaluations/' + attachment.evaluation_id),
    action('查看评价').click(),
  ])
  const detail = await readJson<Evaluation>(evaluationRead)
  expect(detail.id).toBe(attachment.evaluation_id)
  expect(detail.mode).toBe(live ? 'live' : 'demo')
  expect(detail.status).toBe('pending')
  expect(detail.resume_text).toContain('林清禾')
  expect(detail.metrics.length).toBeGreaterThan(0)
  const dialog = page.getByRole('dialog', { name: '简历评价' })
  await expect(dialog).toBeVisible()
  await capture(page, '02-evaluation')
  await dialog.getByRole('button', { name: '关闭' }).click()
  const repeat = await fetchMail()
  expect([repeat.saved, repeat.evaluated, repeat.duplicates]).toEqual([0, 0, 1])
  await expect(page.getByTestId('mail-log')).toHaveCount(2)
  await expect(action('手动抓取')).toBeEnabled()
  const [logs] = await Promise.all([response(page, 'GET', path + '/logs'), page.reload()])
  expect((await readJson<MailLog[]>(logs)).map((row) => row.id)).toEqual([repeat.id, first.id])
  await expect(page.getByTestId('mail-attachment')).toHaveCount(1)
  await capture(page, '03-fetch-logs')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  console.info(
    '首轮 1 封、1 个附件、1 次评分；再次抓取跳过 1 封。原件一致，评分',
    detail.total_score,
    '模式',
    detail.mode,
  )

  // 两个登录身份都能配置相同的隔离邮箱，但配置 ID、日志和附件按本人隔离。
  const hr = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1120 } })
  const user = await hr.newPage()
  await login(user, 'USER')
  const secondBox = await createOwnMailbox(user)
  expect(secondBox.id).not.toBe(box.id)
  const [secondList, secondAttachments, secondLogs] = await Promise.all([
    response(user, 'GET', root),
    response(user, 'GET', root + '/attachments'),
    response(user, 'GET', root + '/' + secondBox.id + '/logs'),
    user.reload(),
  ])
  expect((await readJson<Mailbox[]>(secondList)).map((item) => item.id)).toEqual([secondBox.id])
  expect(await readJson<{ total: number }>(secondAttachments)).toMatchObject({ total: 0 })
  expect(await readJson<MailLog[]>(secondLogs)).toEqual([])
  await expect(user.getByTestId('mail-log')).toHaveCount(0)
  await user.locator('#sidebar nav').getByRole('link', { name: 'HR Agent', exact: true }).click()
  const composer = user.getByLabel('输入消息', { exact: true })
  await composer.fill(
    '请起草一封面试邀请邮件给 candidate@example.com，林清禾应聘数据分析师，面试时间为 2027 年 1 月 15 日 14:00，线上视频面试，请回复确认，署名招聘组。',
  )
  const [draft] = await Promise.all([response(user, 'POST', 'agent/chat'), composer.press('Enter')])
  const prepared = await stream(draft)
  expect(prepared.card?.type).toBe('email')
  expect(prepared.final.requires_confirmation).toBe(true)
  expect(prepared.final.saved).toBe(false)
  expect(prepared.final.artifacts).toHaveLength(0)
  const card = user.getByTestId('agent-card')
  const field = (name: string) => card.locator('[name="' + name + '"]')
  const send = (target: Page) => target.getByTestId('agent-confirm')
  await expect(card).toHaveAttribute('data-card-type', 'email')
  await expect(field('recipient_email')).toHaveValue('candidate@example.com')
  await expect(field('subject')).toHaveValue(/\S/)
  await expect(field('body')).toHaveValue(/\S/)
  if (live) {
    const content = await field('body').inputValue()
    expect(content.includes('面试') && /林清禾|数据分析师|14[:：]00/.test(content)).toBe(true)
    expect(content.includes('candidate@example.com')).toBe(false)
  } else {
    await expect(send(user)).toBeDisabled()
  }
  await capture(user, '04-draft')

  const subject = '数据分析师面试邀请（已核对）'
  const body =
    '林清禾您好，邀请您于 2027 年 1 月 15 日 14:00 参加数据分析师线上面试。请回复确认。\n招聘组（邮件已人工核对）'
  const thread = 'conversations/' + prepared.final.thread_id
  const pending = thread + '/pending-confirmation'
  await field('subject').fill(subject)
  await field('body').fill(body)
  await expect(user.getByText('已保存填写内容')).toBeVisible()
  await user.reload()
  await expect(field('subject')).toHaveValue(subject)
  await expect(field('body')).toHaveValue(body)
  await expect(send(user)).toBeEnabled()
  await capture(user, '05-review')
  const other = await hr.newPage()
  await other.goto(user.url())
  await expect(send(other)).toBeEnabled()

  await writeFile(env('M11_CONFIRM_MARKER'), 'confirmed')
  const [submission] = await Promise.all([
    response(user, 'POST', 'agent/send-email'),
    send(user).click(),
  ])
  const { final } = await stream(submission)
  expect(final.saved).toBe(true)
  expect(final.requires_confirmation).toBe(false)
  expect(final.artifacts).toHaveLength(1)
  expect(final.artifacts[0].kind).toBe('email_submission')
  expect(final.artifacts[0].stats.status).toBe('submitted')
  const [replay] = await Promise.all([response(other, 'POST', 'agent/send-email'), send(other).click()])
  expect(replay.status()).toBe(409)
  expect((await replay.json()).code).toBe('CONFIRMATION_DUPLICATE')
  await expect(other.getByText(/该确认已处理/)).toBeVisible()
  await other.close()
  const [after, history] = await Promise.all([
    response(user, 'GET', pending),
    response(user, 'GET', thread + '/messages'),
    user.reload(),
  ])
  expect((await after.json()).card).toBeNull()
  expect((await history.json()).items.at(-1).context.artifacts[0].id).toBe(final.artifacts[0].id)
  const result = user.locator('[data-testid=agent-artifact][data-kind=email_submission]')
  await expect(result).toContainText('已提交给服务器，未确认送达')
  await expect(card).toHaveCount(0)
  await capture(user, '06-submitted')
  console.info('已恢复编辑草稿、人工确认，重复提交 409，历史回读 submitted')
  await hr.close()
})
