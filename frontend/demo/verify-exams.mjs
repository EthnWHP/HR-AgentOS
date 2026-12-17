// 验证真实业务页和静态数据接口。剪贴板替身只截取分享地址，不拷贝到用户系统。
import { readFile } from 'node:fs/promises'
import { chromium, expect } from '@playwright/test'
import assert from 'node:assert/strict'

const url = new URL(process.env.DEMO_URL ?? 'http://127.0.0.1:4174/', import.meta.url)
if (url.protocol !== 'file:' && !['localhost', '127.0.0.1'].includes(url.hostname))
  throw new Error('只验证本地构建')
url.hash = '/exams'
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })

async function test(width) {
  const ctx = await browser.newContext({ viewport: { width, height: 958 }, serviceWorkers: 'block' })
  const errors = []
  ctx.on('page', (pg) => pg.on('pageerror', (e) => errors.push(e.message)))
  await ctx.route('**/*', (route) => {
    const target = new URL(route.request().url())
    if (
      target.origin !== url.origin ||
      target.pathname.startsWith('/api/') ||
      ['xhr', 'fetch'].includes(route.request().resourceType())
    ) {
      errors.push(target.pathname)
      return route.abort()
    }
    return route.continue()
  })
  await ctx.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (text) => {
          window.copiedLink = text
        },
      },
    })
  })
  const author = await ctx.newPage()
  const press = (page, name) => page.getByRole('button', { name, exact: true }).click()
  const link = (name) => author.getByRole('link', { name, exact: true }).click()
  const title = '转正制度 · 岗前测验'
  const student = '江晨'
  ctx.setDefaultTimeout(7000)
  try {
    await author.goto(url.href)
    await expect(author.getByText('新员工入职考核', { exact: true })).toBeVisible()
    await link('新建试卷')
    await author.getByLabel('试卷名称').fill(title)
    await author.getByLabel('考试科目').fill('员工手册')
    await author.getByRole('checkbox', { name: /员工手册.md/ }).check()
    await author.getByLabel('出题需求').fill('请出单选、多选、判断、简答各一题，总分 100 分。')
    await press(author, '解析需求')
    await expect(author.getByText('已回填题型、总题数和目标总分')).toBeVisible()
    await author.getByLabel('按题型指定数量').check()
    await author.getByLabel('单选题数量').fill('2')
    await expect(author.getByLabel('总题数')).toHaveValue('5')
    await press(author, '生成试卷')
    await expect(author.getByText('卷面 5 题 · 100 分')).toBeVisible()
    await expect(author.getByText('借用投影仪时，需提前多久预约？')).toBeVisible()
    await author.getByLabel('单选题数量').fill('1')
    author.once('dialog', (d) => d.accept())
    await press(author, '生成试卷')
    await expect(author.getByText('卷面 4 题 · 100 分')).toBeVisible()
    await press(author, '保存试卷')
    await expect(author.getByRole('button', { name: '复制链接' })).toBeVisible()
    await author.reload()
    await expect(author.getByLabel('试卷名称')).toHaveValue(title)
    await press(author, '编辑题目')
    await author.getByLabel('第 1 题题干').fill('谁对转正申请作出最终审批？')
    author.once('dialog', (d) => d.accept())
    await press(author, '保存试卷')
    await expect(author.getByText('谁对转正申请作出最终审批？')).toBeVisible()
    await press(author, '复制链接')
    const href = await author.evaluate(() => window.copiedLink)
    assert.match(href, /#\/exam-share\//)
    assert.equal(href.split('#')[0], url.href.split('#')[0])
    const guest = await ctx.newPage()
    await guest.goto(href)
    await expect(guest.getByText(/请使用虚构姓名和部门/)).toBeVisible()
    async function answer() {
      await guest.getByLabel('考生姓名').fill(student)
      await guest.getByLabel('部门名称').fill('运营部')
      await press(guest, '开始考试')
      await expect(guest.getByText(/谁对转正申请作出最终审批/)).toBeVisible()
      await guest.getByRole('radio', { name: /部门负责人/ }).check()
      await guest.getByRole('checkbox', { name: /试用期工作总结/ }).check()
      await guest.getByRole('radio', { name: '错误' }).check()
      await guest.locator('textarea').fill('七个工作日')
      await press(guest, '提交试卷')
      await press(guest, '确认提交')
    }
    await answer()
    // 分值分配 17、25、17、41，多选只选对 1 项得 12.5 分。
    await expect(guest.locator('.score strong')).toHaveText('87.5')
    await guest.reload()
    await answer()
    await expect(guest.getByText('无法重复交卷')).toBeVisible()
    await link('查看成绩')
    await author.getByLabel('考生姓名').fill(student)
    await press(author, '查询')
    await expect(author.locator('.detail')).toContainText(student)
    await expect(author.locator('.detail .score strong')).toHaveText('87.5')
    const [download] = await Promise.all([author.waitForEvent('download'), press(author, '导出 CSV')])
    const csv = await readFile(await download.path(), 'utf8')
    assert.ok(csv.startsWith('\uFEFF'))
    const rows = csv.trim().replaceAll('"', '').split(/\r?\n/)
    assert.equal(rows.length, 2)
    assert.deepEqual(rows[1].split(',').slice(4).map(Number), [100, 87.5, 17, 12.5, 17, 41])
    await link('试卷管理')
    author.once('dialog', (d) => d.accept())
    await author.locator('article', { hasText: title }).getByRole('button', { name: '删除试卷' }).click()
    await expect(author.getByText(/已删除试卷/)).toBeVisible()
    await guest.reload()
    await expect(guest.getByRole('alert')).toContainText('分享链接无效')
    await author.locator('.tools').getByRole('link', { name: '成绩管理' }).click()
    await expect(author.locator('.detail')).toContainText(student)
    author.once('dialog', (d) => d.accept())
    await press(author, '删除成绩')
    await expect(author.getByText('成绩已删除')).toBeVisible()
    assert.deepEqual(errors, [])
    console.log(width, '通过 · 解析/生成/编辑/跨页分享/多选半分 87.5/防重/成绩 CSV/删除试卷和答卷')
  } finally {
    await ctx.close()
  }
}
try {
  for (const width of [1440, 390]) await test(width)
} finally {
  await browser.close()
}
