// 只验证本机静态演示，使用合成邮箱和一次性测试串。
import { chromium, expect } from '@playwright/test'
import assert from 'node:assert/strict'

const url = new URL(process.env.DEMO_URL ?? 'http://127.0.0.1:4174/', import.meta.url)
if (url.protocol !== 'file:' && !['localhost', '127.0.0.1'].includes(url.hostname))
  throw new Error('仅验收本机演示站点')
url.hash = '/mailboxes'
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 970 }, serviceWorkers: 'block' })
    page.setDefaultTimeout(6500)
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))
    page.on('dialog', (d) => d.accept())
    await page.route('**/*', (r) => {
      const req = r.request()
      const target = new URL(req.url())
      if (
        target.origin !== url.origin ||
        target.pathname.startsWith('/api/') ||
        ['xhr', 'fetch'].includes(req.resourceType())
      ) {
        errors.push('Unexpected request: ' + target.pathname)
        return r.abort()
      }
      return r.continue()
    })
    const button = (name) => page.getByRole('button', { name, exact: true })
    const click = (name) => button(name).click()
    const field = (name) => page.locator('[name="' + name + '"]')
    const rows = page.getByTestId('mail-attachment')
    const summary = page.getByTestId('mail-log').first()
    const open = async () => {
      await page.goto(url.href)
      await expect(page.getByRole('heading', { name: '招聘邮箱' })).toBeVisible()
    }
    await open()
    await expect(rows).toHaveCount(10)
    await click('附件下一页')
    await expect(rows).toHaveCount(6)
    await click('附件上一页')
    await click('测试连接')
    await click('查看最新邮件')
    await expect(page.getByText('candidate@example.com', { exact: false })).toBeVisible()
    await click('手动抓取')
    await expect(summary).toContainText('评分成功 1')
    await expect(rows.first()).toContainText('唐宁')
    await click('手动抓取')
    await expect(summary).toContainText('重复邮件 17')
    const download = page.waitForEvent('download')
    await button('下载原件').first().click()
    assert.match((await download).suggestedFilename(), /唐宁/)
    await button('查看评价').first().click()
    const detail = page.getByRole('dialog', { name: '简历评价' })
    await expect(detail).toContainText('唐宁')
    await detail.getByRole('link', { name: '前往简历筛选' }).click()
    await expect(page).toHaveURL(/recruitment\/resumes\?evaluation=/)
    await expect(page.getByText(/唐宁/).first()).toBeVisible()
    await open()
    await click('新增邮箱')
    const marker = crypto.randomUUID()
    await field('email').fill('tests@example.com')
    await field('imap_host').fill('mail.example.com')
    await field('password').fill(marker)
    await field('job_titles').fill('未设置评分标准的岗位')
    await click('保存邮箱')
    await expect(page.getByText('邮箱设置已保存')).toBeVisible()
    assert.equal(
      await page.evaluate(
        (value) => JSON.stringify([localStorage, sessionStorage]).includes(value),
        marker,
      ),
      false,
    )
    await page.reload()
    await click('手动抓取')
    await expect(summary).toContainText('部分失败')
    await click('编辑配置')
    await field('use_default').check()
    await click('保存邮箱')
    await click('重试评分')
    await expect(rows.first()).toContainText('已评分')
    await click('删除配置')
    await page.getByLabel('附件范围').selectOption('all')
    await expect(rows.first()).toContainText('未设置评分标准的岗位')
    assert.deepEqual(errors, [])
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth + 1))
    await page.close()
    console.log(width, '邮箱列表、抓取去重、附件下载、评价联动、配置及删除、重试、密码不落盘均通过')
  }
} finally {
  await browser.close()
}
