// 从真实工作台组件采集公开展示图。使用全新浏览器上下文，只允许本机演示静态文件。
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium, expect } from '@playwright/test'

const root = new URL(process.env.DEMO_URL || 'http://127.0.0.1:4174/', import.meta.url)
if (root.protocol !== 'file:' && !['127.0.0.1', 'localhost'].includes(root.hostname))
  throw new Error('仅允许采集本地合成演示')
const captures = new Map()
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })

async function scene(path, run) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 960 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const errors = []
  page.setDefaultTimeout(7500)
  page.on('pageerror', (error) => errors.push(error.message))
  await page.route('**/*', (r) => {
    const req = r.request()
    const url = new URL(req.url())
    if (
      url.origin !== root.origin ||
      url.pathname.startsWith('/api/') ||
      ['fetch', 'xhr'].includes(req.resourceType())
    ) {
      errors.push('非演示资源 ' + url.pathname)
      return r.abort()
    }
    return r.continue()
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const click = (name) => button(name).click()
  const open = async (path) => {
    await page.goto(root.href.split('#')[0] + '#' + path)
    await expect(page.locator('#account')).toHaveAttribute('title', '青禾体验官')
  }
  const capture = async (name) => {
    await page.mouse.move(1, 1)
    await page.evaluate(async () => {
      await document.fonts.ready
      document.activeElement?.blur()
      window.scrollTo({ top: 0, behavior: 'instant' })
    })
    await page.waitForTimeout(220)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 1440)
    await expect(page.locator('#sidebar')).toBeVisible()
    await expect(page.locator('.mode.preview')).toHaveText('演示模式')
    captures.set(name, await page.screenshot({ animations: 'disabled', caret: 'hide' }))
    console.log('✓', name)
  }
  try {
    await open(path)
    await run({ page, button, click, open, capture })
    assert.deepEqual(errors, [])
  } catch (error) {
    console.error(path, errors, (await page.locator('body').innerText()).slice(0, 480))
    throw error
  } finally {
    await page.close()
  }
}
try {
  await scene('/dashboard', async ({ page, capture }) => {
    await expect(page.getByTestId('stat-distribution')).toBeVisible()
    await capture('tour-dashboard')
  })
  await scene('/agent', async ({ page, click, capture }) => {
    const composer = page.getByLabel('输入消息', { exact: true })
    const card = page.getByTestId('agent-card')
    await click('生成 JD 和评分标准')
    await composer.press('Enter')
    await expect(card).toHaveAttribute('data-card-type', 'jd')
    await expect(composer).toBeEnabled()
    await capture('agent')
    await card.locator('[name="salary"]').fill('20K-30K')
    await expect(page.getByText('已保存填写内容', { exact: true })).toBeVisible()
    await page.getByTestId('agent-confirm').click()
    await expect(page.locator('[data-kind="scoring_criteria"]')).toBeVisible()
    await expect(composer).toBeEnabled()
    await capture('tour-agent')
    await click('新建对话')
    await composer.fill('请起草一封数据分析师岗位的面试邀请邮件给 candidate@example.com')
    await composer.press('Enter')
    await expect(card).toHaveAttribute('data-card-type', 'email')
    await expect(composer).toBeEnabled()
    await card.locator('[name="recipient_email"]').fill('candidate@example.com')
    await card.locator('[name="subject"]').fill('青禾科技 · 数据分析师面试邀请')
    await card
      .locator('[name="body"]')
      .fill(
        '林清禾您好！感谢您应聘青禾科技的数据分析师岗位。想邀请您参加一轮线上面试，交流您在复购率分析与异常订单排查中的项目经历。请回复下周可参加的时段，我们将另行确认时间和入会方式。\n\n青禾科技招聘团队',
      )
    await expect(page.getByText('已保存填写内容', { exact: true })).toBeVisible()
    await capture('mail')
  })
  await scene('/recruitment', async ({ page, click, open, capture }) => {
    await expect(page.getByText('数据分析师', { exact: true }).first()).toBeVisible()
    await capture('jobs')
    await open('/recruitment/new')
    for (const name of ['填入示例', '解析需求', '生成 JD', '保存 JD']) await click(name)
    await expect(page).toHaveURL(/recruitment\/jd\//)
    await capture('jd')
    for (const name of ['制定评分标准', '生成评分标准', '保存评分标准']) await click(name)
    await expect(page.locator('.summary')).toContainText('已启用 · v1')
    await capture('rubric')
  })
  await scene('/recruitment/resumes', async ({ page, button, open, capture }) => {
    await expect(page.locator('.score-total strong')).toHaveText('94')
    await capture('tour-resume')
    await open('/recruitment/interview-plans')
    await expect(button('安排面试')).toBeVisible()
    await capture('plan')
    await button('安排面试').click()
    await expect(page.locator('#schedule-candidate')).toBeVisible()
    await capture('schedule')
  })
  await scene('/recruitment/interviews', async ({ page, click, capture }) => {
    const score = page.locator('#interview-detail .total-score')
    const rows = page.locator('.record-list button.record')
    await expect(score).toHaveText('83.8')
    await capture('tour-interview')
    await click('修订分数')
    const dialog = page.getByRole('dialog', { name: '修订面试评分' })
    await dialog.getByLabel('问答一致性修订分数').selectOption('3')
    await dialog
      .getByLabel('修订原因')
      .fill('模拟复核复购率口径和跨店归属的两轮回答，调整一档并保留原分。')
    await click('保存修订')
    await expect(score).toHaveText('75')
    await page.reload()
    await expect(score).toHaveText('75')
    await page.locator('.manual-history summary').click()
    await expect(page.locator('.revision')).toBeVisible()
    await capture('review')
    await rows.nth(1).click()
    await click('校对逐字稿')
    await expect(page.locator('#transcript-draft')).toHaveValue(/复购率/)
    await capture('asr')
    await page.keyboard.press('Escape')
    await rows.nth(2).click()
    await expect(page.locator('#interview-detail')).toContainText('暂不计分')
    await capture('short')
  })
  await scene('/knowledge', async ({ page, button, capture }) => {
    await button('预览分块').first().click()
    await expect(page.locator('dialog[open] article').nth(1)).toContainText('七个工作日')
    await capture('chunks')
  })
  await scene('/knowledge/ask', async ({ page, button, capture }) => {
    const input = page.getByLabel('提问内容')
    const ask = async (text, n) => {
      await input.fill(text)
      await input.press('Enter')
      await expect(page.locator('article.answer')).toHaveCount(n)
      await expect(page.locator('article.answer .status').last()).toContainText('已保存')
    }
    await ask('试用期转正申请需要提前多久提交，最终由谁审批？', 1)
    await button('查看来源 1').first().click()
    await expect(page.locator('article.answer .excerpt')).toContainText('七个工作日')
    await capture('answer')
    await page.locator('article.answer details[open] summary').click()
    await ask('那需要附上哪些材料？', 2)
    await capture('tour-answer')
  })
  await scene('/exams/new', async ({ page, click, capture }) => {
    await page.getByLabel('试卷名称').fill('新员工入职与转正培训测验')
    await page.getByLabel('考试科目').fill('员工手册')
    await page.getByRole('checkbox', { name: /员工手册.md/ }).check()
    await page.getByLabel('出题需求').fill('请出单选、多选、判断、简答各 1 题，共 4 题，总分 100 分。')
    await click('解析需求')
    await expect(page.getByText('已回填题型、总题数和目标总分')).toBeVisible()
    await click('生成试卷')
    await expect(page.getByText('卷面 4 题 · 100 分')).toBeVisible()
    await capture('tour-exam')
  })
  await scene('/exams/results', async ({ page, capture }) => {
    await expect(page.locator('.detail .score strong')).toBeVisible()
    await capture('grade')
  })
  assert.equal(captures.size, 19)
  for (const [name, data] of captures) {
    await writeFile(new URL('../../guide/assets/' + name + '.png', import.meta.url), data)
  }
  console.log('完成 19 张真实页面截图，未访问业务接口或外部地址')
} finally {
  await browser.close()
}
