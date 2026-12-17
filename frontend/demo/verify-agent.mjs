// 使用实际 Agent 页面与浏览器内的模拟服务，不启动 FastAPI，也不访问个人邮箱。
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { chromium, expect } from '@playwright/test'

const url = new URL(process.env.DEMO_URL ?? 'http://127.0.0.1:4174/', import.meta.url)
if (url.protocol !== 'file:' && !['localhost', '127.0.0.1'].includes(url.hostname)) {
  throw new Error('只验收本机演示页')
}
url.hash = '/agent'
const sample = fileURLToPath(new URL('../../docs/examples/screening/resume.txt', import.meta.url))
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })

async function verify(width) {
  const page = await browser.newPage({ viewport: { width, height: 1000 }, serviceWorkers: 'block' })
  page.setDefaultTimeout(7500)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.route('**/*', (route) => {
    const request = route.request()
    const target = new URL(request.url())
    if (
      target.origin !== url.origin ||
      target.pathname.startsWith('/api/') ||
      ['fetch', 'xhr'].includes(request.resourceType())
    ) {
      errors.push('非静态请求 ' + target.pathname)
      return route.abort()
    }
    return route.continue()
  })
  const card = page.getByTestId('agent-card')
  const confirm = page.getByTestId('agent-confirm')
  const field = (name) => card.locator('[name="' + name + '"]')
  const composer = page.getByLabel('输入消息', { exact: true })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const artifact = (kind) => page.locator('[data-testid="agent-artifact"][data-kind="' + kind + '"]')
  const ready = async () => {
    await expect(composer).toBeEnabled()
    await expect(page.locator('main [role="alert"].error')).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width + 1,
    )
  }
  const send = async (text, kind) => {
    await composer.fill(text)
    await composer.press('Enter')
    if (kind) await expect(card).toHaveAttribute('data-card-type', kind)
    await ready()
  }
  const submit = async (kind) => {
    await confirm.click()
    await expect(artifact(kind)).toBeVisible()
    await expect(card).toHaveCount(0)
    await ready()
  }
  try {
    await page.goto(url.href)
    await button('生成 JD 和评分标准').click()
    await expect(composer).toHaveValue(/数据分析师/)
    await composer.press('End')
    await composer.press('Shift+Enter')
    await expect(composer).toHaveValue(/\n$/)
    await composer.press('Enter')
    await expect(card).toHaveAttribute('data-card-type', 'jd')
    await ready()
    await expect(field('job_title')).toHaveValue('数据分析师')
    await expect(field('salary')).toHaveValue('')
    await expect(confirm).toBeDisabled()
    await send('请问试用期转正由谁审批？')
    await expect(page.locator('.reply').last()).toContainText('部门负责人')
    await expect(field('salary')).toHaveValue('')
    await send('补充薪资 18K-28K')
    await expect(field('salary')).toHaveValue('18K-28K')
    await send('确认')
    await expect(artifact('jd')).toHaveCount(0)
    await field('salary').fill('20K-30K')
    await expect(page.getByText('已保存填写内容', { exact: true })).toBeVisible()
    await page.reload()
    await expect(field('salary')).toHaveValue('20K-30K')
    await submit('jd')
    await page.reload()
    await expect(artifact('scoring_criteria')).toBeVisible()
    await expect(page.locator('.reply').last()).toContainText('20K-30K')
    const jdHref = await artifact('jd').getAttribute('href')
    const jobId = jdHref.match(/\/recruitment\/jd\/([\w-]+)/)?.[1]
    assert.ok(jobId)
    await artifact('scoring_criteria').click()
    await expect(page.locator('.summary')).toContainText('已启用')
    await page.goBack()
    await expect(artifact('jd')).toBeVisible()
    await send('查看我的岗位列表')
    await expect(page.locator('.reply').last()).toContainText('数据分析师')
    await send('请帮我筛选刚才这个岗位的简历', 'resume')
    await expect(field('job_description_id')).toHaveValue(jobId)
    await expect(confirm).toBeDisabled()
    await field('file').setInputFiles(sample)
    await submit('resume_evaluation')
    const evalHref = await artifact('resume_evaluation').getAttribute('href')
    const evaluationId = evalHref.match(/evaluation=([\w-]+)/)?.[1]
    assert.ok(evaluationId)
    await artifact('resume_evaluation').click()
    await expect(page.locator('.metrics .source')).toContainText('岗位标准 v1')
    await page.goBack()
    await expect(artifact('resume_evaluation')).toBeVisible()
    await send('根据刚才的候选人生成面试方案', 'interview')
    await expect(field('resume_evaluation_id')).toHaveValue(evaluationId)
    await submit('interview_plan')
    await artifact('interview_plan').click()
    await expect(button('安排面试')).toBeVisible()
    await page.goBack()
    await expect(artifact('interview_plan')).toBeVisible()
    await button('新建对话').click()
    await expect(button('查询员工制度')).toBeVisible()
    await send('根据员工手册，试用期转正申请需要提前多久提交，最终由谁审批？')
    await expect(page.locator('.reply').last()).toContainText('部门负责人')
    await button('查看来源 1').first().click()
    await expect(page.locator('.source .excerpt').first()).toBeVisible()
    await send('请帮我出一套培训试卷，单选、多选、判断、简答各1题，共4题，总分100分。', 'exam')
    await expect(field('question_count')).toHaveValue('4')
    await expect(field('total_score')).toHaveValue('100')
    await expect(card.locator('[name="question_types"]:checked')).toHaveCount(4)
    const title = '新员工入职与转正培训测验'
    await field('title').fill(title)
    await field('subject').fill('员工手册')
    for (const choice of await field('question_types').all()) await choice.check()
    await field('question_count').fill('4')
    await field('total_score').fill('100')
    await field('document_ids').first().check()
    await submit('exam')
    await artifact('exam').click()
    await expect(page.getByLabel('试卷名称', { exact: true })).toHaveValue(title)
    await page.goBack()
    await expect(artifact('exam')).toBeVisible()
    await send('请起草一封数据分析师岗位的面试邀请邮件给 candidate@example.com', 'email')
    await field('recipient_email').fill('candidate@example.com')
    await field('subject').fill('面试邀请（演示）')
    await field('body').fill('林清禾您好，请回复本周适合面试的时间。')
    await expect(page.getByText('已保存填写内容', { exact: true })).toBeVisible()
    await send('确认发送')
    await expect(artifact('email_submission')).toHaveCount(0)
    await expect(field('subject')).toHaveValue('面试邀请（演示）')
    await page.reload()
    await expect(field('subject')).toHaveValue('面试邀请（演示）')
    await submit('email_submission')
    await page.reload()
    await expect(artifact('email_submission')).toBeVisible()
    await expect(artifact('email_submission')).toContainText('candidate@example.com')
    await expect(card).toHaveCount(0)
    await send('批量删除试卷', 'delete')
    await expect(confirm).toBeDisabled()
    await card.getByRole('checkbox', { name: new RegExp(title) }).check()
    await submit('deleted')
    await send('列出试卷')
    await expect(page.locator('.reply').last()).not.toContainText(title)
    assert.deepEqual(errors, [])
    console.log(
      width,
      'Agent 确认卡恢复、岗位与标准、简历与面试、制度引用、试卷、模拟发信通过，未访问业务接口',
    )
  } finally {
    await page.close()
  }
}
try {
  await verify(1440)
  await verify(390)
} finally {
  await browser.close()
}
