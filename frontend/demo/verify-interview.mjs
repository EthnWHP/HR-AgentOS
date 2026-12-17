// 仅在演示前端验证排期、转写、模拟会议和人工复核。所有测试在独立的浏览器上下文进行。
import assert from 'node:assert/strict'
import { chromium, expect } from '@playwright/test'

const url = new URL(process.env.DEMO_URL ?? 'http://127.0.0.1:4174/', import.meta.url)
if (url.protocol !== 'file:' && !['127.0.0.1', 'localhost'].includes(url.hostname))
  throw Error('仅支持本地静态演示')
url.hash = '/recruitment/interviews'
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })
try {
  for (const width of [1440, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 960 }, serviceWorkers: 'block' })
    const errors = []
    page.setDefaultTimeout(5500)
    await page.addInitScript(() => {
      Object.defineProperty(navigator, 'mediaDevices', {
        get() {
          throw new Error('演示不能访问麦克风')
        },
      })
    })
    page.on('dialog', (d) => d.accept())
    page.on('pageerror', (e) => errors.push(e.message))
    await page.route('**/*', (route) => {
      const request = route.request()
      const u = new URL(request.url())
      if (
        u.origin !== url.origin ||
        u.pathname.startsWith('/api/') ||
        ['xhr', 'fetch'].includes(request.resourceType())
      ) {
        errors.push(u.pathname)
        return route.abort()
      }
      return route.continue()
    })
    const button = (name) => page.getByRole('button', { name, exact: true })
    const click = (name) => button(name).click()
    const detail = page.locator('#interview-detail')
    const score = detail.locator('.total-score')
    const rows = page.locator('.record-list button.record')
    try {
      await page.goto(url.href)
      await expect(score).toHaveText('83.8')
      await expect(detail.locator('.qa-pair')).toHaveCount(8)
      await click('修订分数')
      const dialog = page.getByRole('dialog', { name: '修订面试评分' })
      await dialog.getByLabel('问答一致性修订分数').selectOption('3')
      await click('保存修订')
      await expect(dialog.getByRole('alert')).toContainText('请填写修订原因')
      const note = '复核复购率口径与跨店归属的依据。'
      await dialog.getByLabel('修订原因').fill(note)
      await click('保存修订')
      await expect(score).toHaveText('75')
      await page.reload()
      await expect(score).toHaveText('75')
      await detail.locator('.manual-history summary').click()
      await expect(detail.locator('.revision')).toContainText(note)
      await expect(rows.nth(1)).toContainText('数据分析师')
      await rows.nth(1).click()
      await click('校对逐字稿')
      await expect(page.locator('#transcript-draft')).toHaveValue(/复购率/)
      await click('确认并分析')
      await expect(score).toHaveText('83.8')
      await rows.nth(2).click()
      await expect(detail).toContainText('暂不计分')
      await expect(button('修订分数')).toBeDisabled()
      await rows.nth(3).click()
      await click('创建腾讯会议')
      await click('确认创建')
      await expect(detail.locator('[data-meeting-status]')).toHaveText('已预约')
      await click('同步会议状态')
      await expect(detail.locator('[data-operation-state]')).toHaveText('同步成功')
      await click('删除记录')
      await expect(button('确认删除')).toBeDisabled()
      await page.getByRole('radio', { name: '仅删除本地记录' }).check()
      await click('确认删除')
      await expect(score).toHaveText('75')
      const arrange = async () => {
        await click('安排面试')
        await page.locator('#schedule-candidate').selectOption({ index: 1 })
        await click('确认安排')
      }
      await arrange()
      await expect(detail.locator('[data-status]')).toHaveText('已安排')
      await arrange()
      await expect(page.getByRole('dialog', { name: '安排面试' }).getByRole('alert')).toContainText(
        '所选时段已有面试',
      )
      await page.keyboard.press('Escape')
      await click('调整排期')
      await click('45 分钟')
      await click('保存修改')
      await click('取消面试')
      await expect(detail.locator('[data-status]')).toHaveText('已取消')
      await click('上传材料')
      await click('粘贴文本')
      await page
        .locator('#material-text')
        .fill('面试官：请介绍最近的项目。\n候选人：合成录入隐私校验内容。')
      await page
        .getByRole('dialog', { name: '上传面试材料' })
        .getByRole('button', { name: '开始分析' })
        .click()
      await expect(detail).toContainText('暂不计分')
      assert.equal(
        await page.evaluate(() => JSON.stringify(sessionStorage).includes('合成录入隐私校验内容')),
        false,
      )
      await click('音视频转写')
      await click('浏览器录音')
      await page.getByLabel('已征得所有参与者同意录音和云端转写').check()
      await click('开始录音')
      await click('停止录音')
      await expect(page.getByText('模拟录音已结束', { exact: false })).toBeVisible()
      await click('开始转写')
      await expect(page.locator('#transcript-draft')).toHaveValue(/面试官/)
      await click('丢弃草稿')
      assert.deepEqual(errors, [])
      console.log(
        width,
        '通过 · 83.8 → 75 与刷新、草稿、短稿待定、模拟会议、删除、排期冲突与改期取消，无 API 或外部请求',
      )
    } catch (error) {
      console.error(errors, await page.locator('body').innerText())
      throw error
    } finally {
      await page.close()
    }
  }
} finally {
  await browser.close()
}
