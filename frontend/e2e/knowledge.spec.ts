import { test, expect } from '@playwright/test'
import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import type { SearchHit } from '../src/api'

// 不拦截任何业务请求。仅 LIVE_E2E=1 可以使用真实向量模型。
test.use({ trace: 'off', video: 'off', screenshot: 'off' })
test('知识库 · 创建、向量化、刷新、分块、复用、检索与清理', async ({ page, baseURL }, info) => {
  test.setTimeout(160_000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(baseURL!).hostname)
  const live = process.env.LIVE_E2E === '1'
  const button = (name: string) => page.getByRole('button', { name, exact: true })
  const response = (method: string, path: string) =>
    page.waitForResponse(
      (r) => r.request().method() === method && new URL(r.url()).pathname === '/api/v1/' + path,
      { timeout: 80000 },
    )
  const shot = (name: string, fullPage = true) =>
    page.screenshot({
      path: info.outputPath(name + '.png'),
      fullPage,
      animations: 'disabled',
      mask: [page.locator('#account')],
      maskColor: '#e3e8f0',
    })
  const name = 'kb_' + randomUUID().slice(0, 12)
  await page.goto('/')
  await button('创建本地账号').click()
  await page.getByLabel('邮箱').fill(name + '@example.com')
  await page.getByLabel('用户名').fill(name)
  await page.getByLabel('密码').fill(randomUUID())
  await button('注册并登录').click()
  const [catalog] = await Promise.all([
    response('GET', 'knowledge-bases'),
    page.locator('#sidebar nav').getByRole('link', { name: '知识库管理', exact: true }).click(),
  ])
  const { embedding_model: model } = await catalog.json()
  expect(model).toBeTruthy()
  expect(model !== 'demo', '请核对后端 EMBEDDING_MODE 与 LIVE_E2E').toBe(live)
  console.info('embedding_model', model)
  await button('新建知识库').click()
  await page.getByLabel('知识库名称').fill('员工入职与转正制度')
  await expect(page.getByLabel('公开知识库')).not.toBeChecked()
  await expect(page.getByLabel('允许检索')).toBeChecked()
  const [created] = await Promise.all([
    response('POST', 'knowledge-bases'),
    button('创建知识库').click(),
  ])
  expect(created.status()).toBe(201)
  const kb = await created.json()
  const file = {
    name: '员工手册.md',
    mimeType: 'text/markdown',
    buffer: readFileSync('../docs/examples/knowledge/员工手册.md'),
  }
  const upload = async () => {
    const picker = page.locator('input[type=file]')
    await expect(picker).toBeEnabled()
    await picker.setInputFiles(file)
  }
  const [uploaded] = await Promise.all([response('POST', 'documents/upload'), upload()])
  expect(uploaded.status()).toBe(202)
  const pending = await uploaded.json()
  expect(pending.processing_status).toBe('processing')
  expect(pending.embedding_model).toBe(model)
  await expect(page.locator('.status.completed')).toBeVisible({ timeout: 75000 })
  await page.reload()
  await expect(page.locator('article .row')).toContainText('3 块')
  const [chunks] = await Promise.all([
    response('GET', 'documents/' + pending.id + '/chunks'),
    button('预览分块').click(),
  ])
  const blocks = await chunks.json()
  expect(blocks.items.map((b: { chunk_index: number }) => b.chunk_index)).toEqual([0, 1, 2])
  await expect(page.locator('dialog[open] article')).toHaveCount(3)
  await expect(page.locator('dialog[open] article').nth(1)).toContainText('七个工作日')
  console.info('upload', uploaded.status(), 'read-back', blocks.total, 'chunks')
  await shot('01-chunks')
  await button('关闭预览').click()
  const [again] = await Promise.all([response('POST', 'documents/upload'), upload()])
  expect(again.status()).toBe(200)
  expect(await again.json()).toMatchObject({
    id: pending.id,
    reused: true,
    processing_status: 'completed',
  })
  await expect(page.locator('.notice')).toContainText('已复用')
  await expect(page.locator('article .row')).toHaveCount(1)
  await page.getByLabel('检索问题').fill('试用期转正申请需要提前多久提交，最终由谁审批？')
  const [result] = await Promise.all([
    response('POST', 'knowledge-bases/' + kb.id + '/search'),
    button('开始检索').click(),
  ])
  expect(result.status()).toBe(200)
  const hits: SearchHit[] = (await result.json()).items
  console.info(
    'reuse',
    again.status(),
    'search',
    hits.map((h) => [h.chunk_index, Number(h.score.toFixed(4))]),
  )
  expect(hits[0]).toMatchObject({ document_id: pending.id, chunk_index: 1 })
  await expect(page.locator('.search-results article').first()).toContainText(
    '部门负责人是转正申请的最终审批人',
  )
  await shot('02-search')
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  const height = await page.evaluate(() => document.documentElement.scrollHeight)
  await page.setViewportSize({ width: 390, height })
  await shot('03-mobile', false)
  await page.setViewportSize({ width: 390, height: 844 })
  await button('编辑知识库').click()
  await page.getByLabel('允许检索').uncheck()
  await button('保存修改').click()
  await expect(page.getByText(/此库已关闭检索/)).toBeVisible()
  await expect(page.getByLabel('检索问题')).toHaveCount(0)
  page.once('dialog', (dialog) => dialog.accept())
  const [removed] = await Promise.all([
    response('DELETE', 'documents/' + pending.id),
    button('删除文档').click(),
  ])
  expect(removed.status()).toBe(204)
  await expect(page.getByText(/暂无文档/)).toBeVisible()
  page.once('dialog', (dialog) => dialog.accept())
  const [deleted] = await Promise.all([
    response('DELETE', 'knowledge-bases/' + kb.id),
    button('删除知识库').click(),
  ])
  expect(deleted.status()).toBe(204)
  await page.reload()
  await expect(button('新建知识库')).toBeVisible()
  await expect(page.locator('.catalog button').filter({ hasText: kb.name })).toHaveCount(0)
  console.info('delete document / base', removed.status(), deleted.status())
})
