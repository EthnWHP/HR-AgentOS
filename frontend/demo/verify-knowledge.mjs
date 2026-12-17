// 演示构建访问真实 Vue 页面，不连接后端和外部模型。
import assert from 'node:assert/strict'
import { chromium, expect } from '@playwright/test'

const start = new URL(process.env.DEMO_URL ?? 'http://127.0.0.1:4174/', import.meta.url)
if (start.protocol !== 'file:' && !['localhost', '127.0.0.1'].includes(start.hostname))
  throw new Error('只验收本机演示页')
start.hash = '/knowledge'
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })
async function verify(width) {
  const page = await browser.newPage({ viewport: { width, height: 950 }, serviceWorkers: 'block' })
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  page.setDefaultTimeout(6000)
  await page.route('**/*', (route) => {
    const req = route.request()
    const u = new URL(req.url())
    if (
      u.origin !== start.origin ||
      u.pathname.startsWith('/api/') ||
      ['fetch', 'xhr'].includes(req.resourceType())
    ) {
      errors.push('意外请求 ' + u.pathname)
      return route.abort()
    }
    return route.continue()
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const draft = page.getByLabel('提问内容')
  const replies = page.locator('article.answer')
  async function submit(text, n) {
    await expect(draft).toBeEnabled()
    await draft.fill(text)
    await draft.press('Enter')
    await expect(replies).toHaveCount(n)
    await expect(replies.last().locator('.status')).toContainText('已保存')
  }
  const check = async () => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    )
    assert.deepEqual(errors, [])
  }
  try {
    await page.goto(start.href)
    await expect(page.locator('.catalog button')).toHaveCount(3)
    await expect(page.locator('article .row')).toHaveCount(4)
    await button('预览分块').first().click()
    await expect(page.locator('dialog[open] article').nth(1)).toContainText('七个工作日')
    await button('关闭预览').click()
    await page.getByLabel('检索问题').fill('试用期转正提前多久？')
    await button('开始检索').click()
    await expect(page.locator('.search-results article').first()).toContainText('部门负责人')
    await check()
    await button('新建知识库').click()
    await page.getByLabel('知识库名称').fill('合成验收库')
    await button('创建知识库').click()
    await expect(page.getByText('知识库已创建')).toBeVisible()
    const file = {
      name: '仅作上传测试的样例.md',
      mimeType: 'text/markdown',
      buffer: Buffer.from('离线测试文件，文件内容不保存'),
    }
    const upload = () => page.locator('input[type=file]').setInputFiles(file)
    await upload()
    await expect(page.locator('article .row .status.completed')).toBeVisible()
    await expect(page.locator('article .row').first()).toContainText('模拟文档-')
    assert.equal(
      await page.evaluate(() => /仅作上传测试的样例|离线测试文件/.test(JSON.stringify(sessionStorage))),
      false,
    )
    await upload()
    await expect(page.locator('.notice')).toContainText('已复用')
    await page.getByRole('link', { name: '在此库提问', exact: true }).click()
    await expect(draft).toBeEnabled()
    await draft.fill('试用期转正')
    await draft.press('Shift+Enter')
    await expect(draft).toHaveValue('试用期转正\n')
    await expect(replies).toHaveCount(0)
    await submit('试用期转正申请需要提前多久提交，最终由谁审批？', 1)
    await button('查看来源 1').first().click()
    await expect(replies.first().locator('.source')).toContainText('第 2 块')
    await expect(replies.first().locator('.excerpt')).toContainText('七个工作日')
    await check()
    await submit('那需要附上哪些材料？', 2)
    await expect(replies.last().locator('.content')).toContainText('工作总结')
    await submit('每月发多少餐补？', 3)
    await expect(replies.last()).toContainText('未使用知识库')
    await expect(replies.last().locator('.cite')).toHaveCount(0)
    await page.reload()
    await expect(replies).toHaveCount(3)
    await expect(replies.nth(1)).toContainText('目标完成清单')
    await expect(replies.first().locator('.cite')).toHaveCount(1)
    await draft.fill('试用期转正需要提前多久申请？')
    await draft.press('Enter')
    await button('停止生成').click()
    await expect(replies.last()).toContainText('已停止生成')
    await page.reload()
    await expect(replies.last()).toContainText('已停止生成')
    await replies.last().getByRole('button', { name: '重试' }).click()
    await expect(replies.last().locator('.status')).toContainText('已保存')
    await button('删除会话').first().click()
    await expect(replies).toHaveCount(0)
    await page.goto(start.href)
    await page.locator('.catalog button').filter({ hasText: '合成验收库' }).click()
    await button('编辑知识库').click()
    await page.getByLabel('允许检索').uncheck()
    await button('保存修改').click()
    await expect(page.getByText(/此库已关闭检索/)).toBeVisible()
    page.once('dialog', (d) => d.accept())
    await button('删除文档').click()
    await expect(page.getByText(/暂无文档/)).toBeVisible()
    page.once('dialog', (d) => d.accept())
    await button('删除知识库').click()
    await expect(page.locator('.catalog button')).toHaveCount(3)
    await check()
    console.log(
      width,
      '通过 · 分块、检索、新建、上传复用、引用、追问、无依据、回读、停用与删除；无后端请求',
    )
  } catch (error) {
    console.error(page.url(), errors, (await page.locator('body').innerText()).slice(0, 250))
    throw error
  } finally {
    await page.close()
  }
}
try {
  for (const width of [1440, 390]) await verify(width)
} finally {
  await browser.close()
}
