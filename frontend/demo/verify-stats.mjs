import { chromium, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'

const home = new URL(process.env.DEMO_URL ?? 'http://127.0.0.1:4174/', import.meta.url)
if (home.protocol !== 'file:' && !['127.0.0.1', 'localhost'].includes(home.hostname))
  throw new Error('仅测试本地页面')
home.hash = '/dashboard'
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 940 }, serviceWorkers: 'block' })
    page.setDefaultTimeout(7500)
    const errors = []
    page.on('pageerror', (err) => errors.push(err.stack || err.message))
    await page.route('**/*', (r) => {
      const target = new URL(r.request().url())
      if (
        target.origin !== home.origin ||
        target.pathname.startsWith('/api/') ||
        ['xhr', 'fetch'].includes(r.request().resourceType())
      ) {
        errors.push(target.pathname)
        return r.abort()
      }
      return r.continue()
    })
    const byId = (name) => page.getByTestId(name)
    const button = (name) => page.getByRole('button', { name, exact: true })
    const input = byId('intent-input')
    const value = async (key) => Number(await byId('stat-' + key).innerText())
    const recent = page.getByRole('region', { name: '最近活动' })
    try {
      await page.goto(home.href)
      await expect(byId('stat-trend')).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width + 1,
      )
      const original = await value('jobs')
      const counts = []
      for (const days of [7, 30, 90, 7]) {
        await byId('days-' + days).click()
        await expect(byId('stat-distribution')).toBeVisible()
        const count = await value('resumes')
        counts.push(count)
        const funnel = page.locator('.stage b')
        await expect(funnel).toHaveCount(4)
        const amounts = (await funnel.allTextContents()).map((s) => s.split('/').map(Number))
        for (const [n, d] of amounts) assert.ok(n <= d && d === count)
        assert.equal(amounts[0][0], count)
        const bands = (await byId('stat-distribution').locator('li b').allTextContents()).map(Number)
        assert.equal(
          bands.reduce((a, b) => a + b, 0),
          count,
        )
      }
      assert.ok(
        counts[0] > 0 && counts[0] <= counts[1] && counts[1] <= counts[2] && counts[3] === counts[0],
      )
      const [download] = await Promise.all([page.waitForEvent('download'), button('导出 CSV').click()])
      const csv = await readFile(await download.path(), 'utf8')
      assert.match(csv, /指标,简历评价/)
      assert.equal(csv.split('\n').filter((row) => row.startsWith('趋势,')).length, 7)
      assert.ok(csv.includes('指标,简历评价,' + counts[0] + ',') && !csv.includes('林清禾'))
      await page.locator('#bell').click()
      await page.getByRole('link', { name: /简历待定/ }).click()
      await expect(page.getByLabel('按状态筛选')).toHaveValue('pending')
      await page.goto(home.href)
      await recent.getByRole('link', { name: '查看全部' }).click()
      await page.getByLabel('活动类型').selectOption('resume')
      await page.locator('a.row[href*="evaluation="]').first().click()
      await expect(page.locator('.score-total strong')).toBeVisible()
      await page.goto(home.href)
      await input.fill('我想看明天的天气')
      await input.press('Enter')
      await expect(byId('intent-fallback')).toBeVisible()
      const text = '招聘数据分析师，工作地点上海，月薪20K-30K，工作经验3年，学历本科。'
      await input.fill(text)
      await input.press('Enter')
      await expect(page.getByLabel('岗位需求')).toHaveValue(text)
      for (const name of ['解析需求', '生成 JD', '保存 JD']) await button(name).click()
      await expect(page).toHaveURL(/#\/recruitment\/jd\//)
      await page.goto(home.href)
      await page.reload()
      await expect(byId('stat-jobs')).toHaveText(String(original + 1))
      await expect(recent.locator('li').first()).toContainText('创建岗位')
      await page.locator('#account').click()
      page.once('dialog', (d) => d.accept())
      await Promise.all([page.waitForEvent('load'), button('重置演示').click()])
      await expect(byId('stat-jobs')).toHaveText(String(original))
      assert.deepEqual(errors, [])
      console.log(
        width,
        '通过 · 周期简历数',
        counts.join('/'),
        '岗位联动',
        original,
        '→',
        original + 1,
        '· 漏斗、分档、导出、待办、活动、预填、刷新、重置，零 API',
      )
    } catch (e) {
      console.error(errors, page.url(), (await page.locator('body').innerText()).slice(0, 500))
      throw e
    } finally {
      await page.close()
    }
  }
} finally {
  await browser.close()
}
