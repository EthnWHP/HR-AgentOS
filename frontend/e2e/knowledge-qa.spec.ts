import { test, expect } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

test.use({ trace: 'off', video: 'off', screenshot: 'off' })
test('制度问答 · 真实接口上传、回答、出处、追问、无依据和历史回读', async ({ page, baseURL }, info) => {
  test.setTimeout(250000)
  expect(['127.0.0.1', 'localhost']).toContain(new URL(baseURL!).hostname)
  const live = process.env.LIVE_E2E === '1'
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const knowledge = page.locator('#sidebar nav').getByRole('link', { name: '知识库管理', exact: true })
  const reply = page.locator('article.answer')
  const response = (method: string, path: string) =>
    page.waitForResponse(
      (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
      { timeout: 90000 },
    )
  const capture = async (name: string) =>
    page.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage: true,
      animations: 'disabled',
      mask: [page.locator('#account')],
      maskColor: '#e4e8f2',
    })
  const user = 'qa_' + randomUUID().slice(0, 12)
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('邮箱').fill(user + '@example.com')
  await page.getByLabel('用户名').fill(user)
  await page.getByLabel('密码').fill(randomUUID())
  await button('注册并登录').click()
  const [catalog] = await Promise.all([response('GET', 'knowledge-bases'), knowledge.click()])
  const meta = await catalog.json()
  expect(meta.embedding_model !== 'demo').toBe(live)
  expect(meta.chat_model !== 'demo').toBe(live)
  console.info('models', meta.embedding_model, meta.chat_model)
  await button('新建知识库').click()
  await page.getByLabel('知识库名称').fill('员工入职与转正制度')
  const [created] = await Promise.all([
    response('POST', 'knowledge-bases'),
    button('创建知识库').click(),
  ])
  const kb = (await created.json()).id
  const picker = page.locator('input[type=file]')
  await expect(picker).toBeEnabled()
  await picker.setInputFiles({
    name: '员工手册.md',
    mimeType: 'text/markdown',
    buffer: readFileSync('../docs/examples/knowledge/员工手册.md'),
  })
  await expect(page.locator('.status.completed')).toBeVisible({ timeout: 75000 })
  await page.getByRole('link', { name: '在此库提问', exact: true }).click()
  await expect(page.getByLabel('检索范围')).toHaveValue(kb)
  const draft = page.getByLabel('提问内容')
  await expect(draft).toBeEnabled()
  await capture('01-start')

  async function submit(text: string, keyboard = false) {
    if (keyboard) {
      const [line1, line2] = text.split('\n')
      await draft.fill(line1)
      await draft.press('Shift+Enter')
      await page.keyboard.insertText(line2)
      await expect(draft).toHaveValue(text)
      await expect(reply).toHaveCount(0)
    } else await draft.fill(text)
    const [result] = await Promise.all([
      response('POST', 'knowledge-assistant/ask'),
      keyboard ? draft.press('Enter') : button('发送').click(),
    ])
    expect(result.status()).toBe(200)
    expect(result.headers()['content-type']).toContain('text/event-stream')
    const frames = (await result.text())
      .trim()
      .split(/\r?\n\r?\n/)
      .filter((x) => x.startsWith('event:'))
    const events = frames.map((frame) => frame.split('\n')[0].slice(7).trim())
    expect(events.slice(0, 2)).toEqual(['meta', 'sources'])
    expect(events.slice(-2)).toEqual(['final', 'done'])
    const final = JSON.parse(frames.at(-2)!.split('\ndata: ')[1])
    expect(final.saved).toBe(true)
    expect(events.filter((t) => t === 'delta').length).toBeGreaterThan(0)
    await expect(reply.last().locator('.status')).toContainText('已保存')
    console.info('deltas', events.length - 4, 'sources', final.count, 'saved', final.saved)
    return final
  }

  const question = '试用期转正申请需要提前多久提交，\n最终由谁审批？'
  const first = await submit(question, true)
  expect(first.rerank_enabled).toBe(live)
  if (live) {
    expect(first.rerank_model).toBe('qwen3.7-text-rerank')
    await expect(reply.first().locator('summary')).toContainText('qwen3.7-text-rerank')
  }
  const id = new URL(page.url()).searchParams.get('conversation_id')
  expect(id).toBeTruthy()
  expect(first.response).toContain('部门负责人')
  expect(first.sources[0].chunk_index).toBe(1)
  await reply.first().getByRole('button', { name: '查看来源 1' }).first().click()
  await expect(reply.first().locator('.source').first()).toContainText('第 2 块')
  await expect(reply.first().locator('.excerpt').first()).toContainText('七个工作日')
  await expect(reply.first().locator('.source').first()).toContainText('员工手册.md')
  await capture('02-answer')
  await reply.first().locator('summary').click()
  const second = await submit('那需要附上哪些材料？')
  expect(second.response).toContain('总结')
  expect(second.response).toContain('清单')
  await page.reload()
  await expect(reply).toHaveCount(2)
  await expect(reply.last().locator('.content')).toContainText('总结')
  await expect(reply.first().locator('summary')).toContainText('参考来源')
  if (live) await expect(reply.first().locator('summary')).toContainText('qwen3.7-text-rerank')
  await expect(page.getByLabel('检索范围')).toHaveValue(kb)
  await capture('03-history')
  const missing = await submit('公司给每位员工每月发放多少元潜水装备津贴？')
  expect(missing.sources).toEqual([])
  await expect(reply.last().locator('.content')).toContainText('未使用知识库')
  await expect(reply.last().locator('details')).toHaveCount(0)
  await capture('04-no-source')

  await button('新建会话').click()
  await expect(reply).toHaveCount(0)
  await page.getByLabel('检索范围').selectOption('')
  const greeting = await submit('你好！')
  expect(greeting.used_kb).toBe(false)
  await expect(page.locator('.history .open')).toHaveCount(2)
  const filter = page.getByLabel('筛选会话知识库')
  await filter.selectOption(kb)
  await expect(page.locator('.history .open')).toHaveCount(1)
  await page.locator('.history .open').click()
  await expect(reply).toHaveCount(3)
  await expect(reply.last().locator('.content')).toContainText('未使用知识库')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.setViewportSize({
    width: 390,
    height: await page.evaluate(() => document.documentElement.scrollHeight),
  })
  await reply.last().locator('small').last().scrollIntoViewIfNeeded()
  await page.screenshot({
    path: info.outputPath('05-mobile.png'),
    animations: 'disabled',
    mask: [page.locator('#account')],
  })
  await page.setViewportSize({ width: 1400, height: 900 })
  const [deleted] = await Promise.all([
    response('DELETE', 'conversations/' + id),
    button('删除会话').click(),
  ])
  expect(deleted.status()).toBe(204)
  await expect(reply).toHaveCount(0)
  await filter.selectOption('')
  await expect(page.locator('.history .open')).toHaveCount(1)
  await button('删除会话').click()
  await expect(page.locator('.history .open')).toHaveCount(0)
  await knowledge.click()
  await expect(page.locator('article .row')).toContainText('3 块')
  page.once('dialog', (dialog) => dialog.accept())
  const [cleaned] = await Promise.all([
    response('DELETE', 'knowledge-bases/' + kb),
    button('删除知识库').click(),
  ])
  expect(cleaned.status()).toBe(204)
  console.info('history filter/delete, documents retained and KB cleanup OK')
})
