// Static offline browser checks. Never starts the application or contacts a model.
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { mkdirSync, existsSync, writeFileSync } from 'node:fs'
import assert from 'node:assert/strict'
const { chromium } = createRequire(new URL('../frontend/package.json', import.meta.url))('playwright')
const root = new URL('../showcase/', import.meta.url)
const file = (name) => fileURLToPath(new URL(name, root))
const preview = file('../.local-preview/images')
mkdirSync(preview, { recursive: true })
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'chrome' })
const errors = []
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(4000)
  page.on('pageerror', (err) => errors.push(err.message))
  page.on('requestfailed', (req) =>
    errors.push([req.url(), req.resourceType(), req.failure()?.errorText]),
  )
  // A visible heading can precede the logo and slide images. Finish loading before navigating away.
  const waitForImages = async () => {
    await page.waitForLoadState('load')
    await page.evaluate(() => Promise.all([...document.images].map((image) => image.decode())))
  }
  await page.route('**/*', (route) => {
    const url = route.request().url()
    if (url.startsWith(root.href) && !['xhr', 'fetch'].includes(route.request().resourceType()))
      return route.continue()
    errors.push(url)
    return route.abort()
  })
  for (const [width, height] of [
    [1440, 900],
    [390, 844],
    [1024, 768],
    [320, 660],
  ]) {
    await page.setViewportSize({ width, height })
    await page.goto(root.href + 'index.html')
    const links = await page.locator('a').evaluateAll((as) => as.map((a) => a.href))
    for (const link of links)
      if (!link.endsWith('.pdf')) assert.ok(existsSync(fileURLToPath(link)), link)
    assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth + 1), 'home ' + width)
    await page.screenshot({ path: preview + '/home-' + width + '.png', fullPage: width !== 1440 })
    await page.goto(root.href + 'guide/index.html#1')
    await page.waitForSelector('section.current')
    assert.equal(await page.locator('section').count(), 20)
    assert.equal(await page.locator('section aside').count(), 20)
    for (let i = 1; i <= 20; i++) {
      const slide = page.locator('section.current')
      const delta = await slide.evaluate((s) => [
        s.scrollWidth - s.clientWidth,
        s.scrollHeight - s.clientHeight,
        document.body.scrollWidth - innerWidth,
      ])
      if (Math.max(...delta) > 2) errors.push({ width, i, delta })
      assert.equal((await page.locator('output').innerText()).slice(0, 2), String(i).padStart(2, '0'))
      if ([1, 10, 16, 18].includes(i) && [1440, 390].includes(width))
        await page.screenshot({ path: preview + '/slide-' + width + '-' + i + '.png' })
      if (i < 20) await page.keyboard.press('ArrowRight')
    }
    await page.locator('#toc').click()
    await page.locator('.choice').nth(9).click()
    await page.locator('#talk').click()
    assert.match(await page.locator('dialog').innerText(), /模拟/)
    await page.keyboard.press('Escape')
    await page.locator('.current figure button').click()
    await page.waitForSelector('dialog.zoom img')
    await page.keyboard.press('Escape')
    if (await page.locator('#full').isVisible()) {
      await page.locator('#full').click()
      await page.waitForFunction(() => !!document.fullscreenElement)
      await page.locator('#full').click()
      await page.waitForFunction(() => !document.fullscreenElement)
    }
    console.log(width, '20 slides / contents / notes / zoom OK')
  }
  // Export the page descriptions alongside the preview images.
  const notes = await page.locator('section').evaluateAll((pages) =>
    pages.map((s, i) => {
      const title = s.dataset.title || s.querySelector('h2').textContent.trim()
      return (
        '## ' +
        String(i + 1).padStart(2, '0') +
        ' · ' +
        title +
        '\n\n' +
        s.querySelector('aside').textContent.trim().replace(/\s+/g, ' ')
      )
    }),
  )
  writeFileSync(
    file('../.local-preview/guide-notes.md'),
    '# HR-AgentOS · 产品导览说明\n\n' + notes.join('\n\n') + '\n',
  )
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.goto(root.href + 'guide/index.html#1')
  await page.emulateMedia({ media: 'print' })
  await page.evaluate(async () => {
    await document.fonts.ready
    await Promise.all([...document.images].map((img) => img.decode()))
  })
  const over = await page
    .locator('section')
    .evaluateAll((ss) => ss.map((s) => s.scrollHeight - s.clientHeight))
  if (Math.max(...over) > 2) errors.push({ print: over })
  await page.evaluate(() => {
    document.title = 'HR-AgentOS · 人力资源 AI 工作台 | 产品导览'
    document.activeElement?.blur()
  })
  await page.pdf({ path: file('HR-AgentOS.pdf'), preferCSSPageSize: true, printBackground: true })
  await page.emulateMedia({ media: 'screen' })
  await page.setViewportSize({ width: 1440, height: 960 })
  for (const [hash, title] of [
    ['/dashboard', '运营概览'],
    ['/agent', 'HR Agent'],
    ['/recruitment/interviews', '智能面试'],
    ['/knowledge/ask', '制度问答'],
    ['/exams/new', '试卷生成'],
  ]) {
    await page.goto(root.href + 'index.html')
    await page.locator('a[href="demo/index.html#' + hash + '"]').click()
    await page.waitForSelector('#sidebar')
    await page.waitForSelector('main h1')
    assert.equal(await page.locator('#crumb b').innerText(), title)
    assert.equal(await page.locator('.mode.preview').innerText(), '演示模式')
    if (hash === '/dashboard') {
      await page.getByTestId('stat-trend').waitFor()
      await page.screenshot({ path: preview + '/demo.png' })
    }
    await page.locator('#account').click()
    await page.getByText('产品导览', { exact: true }).click()
    await page.waitForSelector('section.current')
    await waitForImages()
  }
  await page.locator('a.try').click()
  await page.getByTestId('stat-trend').waitFor()
  await page.locator('#account').click()
  await page.getByText('返回产品首页', { exact: true }).click()
  await page.waitForSelector('a.primary')
  await waitForImages()
  await page.goto(root.href + 'demo/index.html#recruit')
  await page.waitForSelector('#sidebar')
  assert.equal(new URL(page.url()).hash, '#/agent')
  console.log('Five home links, return links and previous bookmarks OK')
  assert.deepEqual(errors, [])
  console.log('Local links, print layout and PDF OK')
} finally {
  await browser.close()
}
