import { chromium, expect } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'

const url = new URL(process.env.DEMO_URL || 'http://127.0.0.1:4174/', import.meta.url)
if (url.protocol !== 'file:' && !['127.0.0.1', 'localhost'].includes(url.hostname))
  throw new Error('只测试本机演示')
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })
const resume = fileURLToPath(new URL('../../docs/examples/screening/resume.txt', import.meta.url))

async function run(width) {
  const page = await browser.newPage({ viewport: { width, height: 930 }, serviceWorkers: 'block' })
  const errors = []
  page.on('dialog', (d) => d.accept())
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/*', (r) => {
    const target = new URL(r.request().url())
    if (
      target.origin !== url.origin ||
      target.pathname.startsWith('/api/') ||
      ['xhr', 'fetch'].includes(r.request().resourceType())
    ) {
      errors.push(target.pathname)
      return r.abort()
    }
    return r.continue()
  })
  page.setDefaultTimeout(6000)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const click = async (name) => button(name).click()
  try {
    url.hash = '/recruitment/new'
    await page.goto(url.href)
    await click('填入示例')
    await click('解析需求')
    await expect(page.locator('#title')).toHaveValue('数据分析师')
    await expect(page.locator('#salary')).toHaveValue('20K-30K')
    await page.locator('#title').fill('数据分析师（华东）')
    await click('生成 JD')
    await expect(page.locator('article')).toContainText('SQL')
    await click('保存 JD')
    await click('制定评分标准')
    await click('生成评分标准')
    await expect(page.locator('.summary')).toContainText('总分 100 · 4 个维度')
    await click('保存评分标准')
    await expect(page.locator('.summary')).toContainText('已启用 · v1')
    await page.reload()
    await click('查看评分标准')
    await click('编辑')
    await page.locator('#body').fill('总分 80 分\n技能 40%\n教育 20%\n项目 20%')
    await click('保存评分标准')
    await expect(page.getByRole('alert')).toContainText('总分 80')
    await page.locator('#body').fill('总分 100 分\n技能 40%\n经验 30%\n教育 15%\n项目 15%')
    await click('保存评分标准')
    await expect(page.locator('.summary')).toContainText('已启用 · v2')
    await page.getByRole('link', { name: '岗位列表' }).click()
    await click('数据分析师（华东） 更多操作')
    await click('标记为已发布')
    await expect(page.locator('.result')).toContainText('已发布')
    await click('数据分析师（华东） 更多操作')
    await click('筛选此岗位的简历')
    await click('上传简历')
    await page.locator('input[type=file]').setInputFiles(resume)
    await click('开始评分')
    await expect(page.locator('.score-total strong')).toHaveText('94')
    await expect(page.locator('.metric')).toHaveCount(4)
    await click('查看评分标准')
    const detail = page.getByRole('dialog', { name: '评分依据' })
    await expect(detail).toContainText('40%')
    await detail.getByRole('button', { name: '关闭' }).click()
    const download = async (button) => {
      const [file] = await Promise.all([page.waitForEvent('download'), button.click()])
      return readFile(await file.path())
    }
    const text = await download(button('下载原件'))
    assert.equal(text.toString().trim(), (await readFile(resume, 'utf8')).trim())
    await page.getByLabel('全选本页').check()
    const zip = await download(page.getByRole('button', { name: /导出选中/ }))
    assert.equal(zip.readUInt32LE(0), 0x04034b50)
    assert.ok(zip.includes(text))
    await click('面试')
    await click('生成面试方案')
    await click('编辑方案')
    const plan = page.locator('#plan-body')
    const changed = (await plan.inputValue()) + '\n\n面试官备注：请核验项目的实际贡献。'
    await plan.fill(changed)
    await click('保存修改')
    await expect(button('编辑方案')).toBeEnabled()
    await page.reload()
    await click('编辑方案')
    await expect(plan).toHaveValue(changed)
    assert.deepEqual(errors, [])
    console.log(
      width,
      '招聘需求、JD、标准校验与版本、发布、上传、评分、原件与 ZIP 下载、面试方案编辑回读通过。零接口请求。',
    )
  } catch (e) {
    console.error(page.url(), errors, (await page.locator('body').innerText()).slice(-550))
    throw e
  } finally {
    await page.close()
  }
}
try {
  await run(1440)
  await run(390)
} finally {
  await browser.close()
}
