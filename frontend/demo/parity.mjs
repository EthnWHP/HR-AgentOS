// 在 frontend/ 执行 npm run build && npm run build:demo && node demo/parity.mjs。
// 正式构建使用隔离的浏览器，测试时仅替换传输。两个构建的页面都照常走自己的入口。
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { readFile, mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import { build } from 'vite'

const here = (path) => new URL(path, import.meta.url)
const report = here('../../.local-preview/parity/')
const pages = [
  ['工作台', '运营概览'],
  ['HR Agent', '智能助手'],
  ['JD 生成', '新建岗位'],
  ['岗位管理', '岗位列表'],
  ['简历筛选', '简历筛选'],
  ['面试方案', '面试方案'],
  ['智能面试', '面试记录'],
  ['试卷生成', '新建试卷'],
  ['考试管理', '培训考试'],
  ['成绩管理', '成绩管理'],
  ['制度问答', '制度问答'],
  ['知识库管理', '文档与知识库'],
  ['邮箱管理', '招聘邮箱'],
]
const results = []
const failures = []
const roots = { app: here('../dist/'), demo: here('../../showcase/demo/') }

// 只开放两个构建的入口和 JS/CSS。测试端口随机分配，绝不挂载源码或本地配置。
const server = createServer(async (req, res) => {
  const [, kind, asset] = /^\/(app|demo)\/(index\.html|assets\/[\w.-]+\.(?:js|css))$/.exec(req.url) || []
  if (!kind) return res.writeHead(404).end()
  try {
    const mime = { html: 'text/html', js: 'text/javascript', css: 'text/css' }
    const data = await readFile(new URL(asset, roots[kind]))
    res.writeHead(200, { 'Content-Type': mime[asset.split('.').pop()] + '; charset=utf-8' }).end(data)
  } catch {
    res.writeHead(404).end()
  }
})

async function injectedTransport() {
  const bundle = await build({
    configFile: false,
    envDir: false,
    logLevel: 'error',
    root: fileURLToPath(here('../')),
    build: {
      write: false,
      lib: { entry: fileURLToPath(here('transport.ts')), formats: ['iife'], name: 'ParityTransport' },
      rollupOptions: { output: { inlineDynamicImports: true } },
    },
  })
  const { output } = Array.isArray(bundle) ? bundle[0] : bundle
  return (
    output.find((item) => item.type === 'chunk' && item.isEntry).code +
    `
    window.fetch = (url, init) => {
      if (typeof url !== 'string' || !url.startsWith('/api/v1/')) throw Error(' unexpected request ')
      return ParityTransport.demoSend(url.slice(7), init)
    }`
  )
}

async function open(browser, origin, kind, transport, instant, fixtures = {}) {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 960 },
    reducedMotion: 'reduce',
    timezoneId: 'Asia/Shanghai',
    serviceWorkers: 'block',
  })
  page.setDefaultTimeout(6000)
  page.on('pageerror', (err) => failures.push([kind, err.message]))
  page.on('response', (resp) => {
    if (resp.status() >= 400) failures.push([kind, resp.url(), resp.status()])
  })
  await page.route('**/*', (route) => {
    const url = new URL(route.request().url())
    if (
      url.origin !== origin ||
      url.pathname.startsWith('/api/') ||
      ['fetch', 'xhr'].includes(route.request().resourceType())
    ) {
      failures.push([kind, url.pathname])
      return route.abort()
    }
    if (kind === 'app' && url.pathname.startsWith('/assets/'))
      return route.continue({ url: origin + '/app' + url.pathname })
    if (kind === 'app' && url.pathname === '/dashboard')
      return route.continue({ url: origin + '/app/index.html' })
    return route.continue()
  })
  await page.clock.setFixedTime(instant)
  // 两个隔离上下文固定时钟和随机源，以免种子数据及短 ID 不一致。
  await page.addInitScript({
    content: `
    (() => {
      let seed=3765
      Math.random=()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/4294967296)
      crypto.randomUUID=()=> 'xxxxxxxx-xxxx-4xxx-8xxx-xxxxxxxxxxxx'.replace(/x/g,()=>Math.floor(Math.random()*16).toString(16))
    })();
    ${kind === 'app' ? `Object.assign(sessionStorage,${JSON.stringify(fixtures.session)});Object.assign(localStorage,${JSON.stringify(fixtures.local)});` + transport : ''}`,
  })
  await page.goto(origin + (kind === 'app' ? '/dashboard' : '/demo/index.html#/dashboard'))
  await page.waitForSelector('#sidebar nav a')
  const nav = await page.locator('#sidebar nav a').allTextContents()
  assert.deepEqual(
    nav.map((t) => t.trim()),
    pages.map(([title]) => title),
  )
  return page
}

async function capture(page, index, key) {
  const [label, heading] = pages[index]
  await page.locator('#sidebar nav').getByRole('link', { name: label, exact: true }).click()
  await page.locator('main.workspace h1').first().filter({ hasText: heading }).waitFor()
  await page.mouse.move(0, 0)
  await page.evaluate(async () => {
    await document.fonts.ready
    await Promise.all(
      document
        .getAnimations()
        .filter((a) => a.playState === 'running' && Number.isFinite(a.effect?.getTiming().iterations))
        .map((a) => a.finished.catch(() => {})),
    )
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
  })
  const active = await page.locator('#sidebar nav [aria-current=page]').innerText()
  assert.equal(active.trim(), label)
  const controls = await page
    .locator('main.workspace :is(h1,h2,button,a,input,textarea,select):visible')
    .evaluateAll((elements) =>
      elements.map((el) => {
        const { x, y, width, height } = el.getBoundingClientRect()
        const title =
          el.getAttribute('aria-label') || (el.matches('button,a,h1,h2') ? el.innerText.trim() : el.id)
        return [el.tagName, title, el.matches(':disabled'), ...[x, y, width, height].map(Math.round)]
      }),
    )
  const alert = await page.locator('main.workspace [role=alert]:visible').allTextContents()
  if (alert.length) failures.push([label, key, alert])
  const png = await page.screenshot({
    path: fileURLToPath(new URL(key + '.png', report)),
    animations: 'disabled',
  })
  return { controls, image: png.toString('base64') }
}

async function compare(pair, canvasPage, index) {
  const slug = String(index + 1).padStart(2, '0')
  const [a, b] = await Promise.all(pair.map((p, i) => capture(p, index, slug + (i ? '-demo' : '-app'))))
  const diff = await canvasPage.evaluate(
    async (images) => {
      const width = 1440,
        height = 960
      const data = await Promise.all(
        images.map(async (src) => {
          const img = new Image()
          img.src = 'data:image/png;base64,' + src
          await img.decode()
          const canvas = document.createElement('canvas')
          canvas.width = width
          canvas.height = height
          const ctx = canvas.getContext('2d')
          ctx.drawImage(img, 0, 0)
          // 只排除顶栏右侧的模式标签和账号信息，工作区和侧栏都参与比较。
          ctx.clearRect(850, 0, width - 850, 66)
          return ctx.getImageData(0, 0, width, height).data
        }),
      )
      const l = new Uint32Array(data[0].buffer),
        r = new Uint32Array(data[1].buffer)
      let pixels = 0
      for (let i = 0; i < l.length; i++) if (l[i] !== r[i]) pixels++
      return pixels
    },
    [a.image, b.image],
  )
  const differences = a.controls.filter(
    (item, i) => JSON.stringify(item) !== JSON.stringify(b.controls[i]),
  )
  const title = pages[index][0]
  const identical = a.controls.length === b.controls.length && !differences.length
  if (!identical || diff > 0) failures.push([title, diff, differences.slice(0, 3)])
  results.push({ title, slug, diff, identical, controls: a.controls.length })
  console.log(title, '控件', a.controls.length, identical ? '相同' : '不同', '差异像素', diff)
}

await mkdir(report, { recursive: true })
const transport = await injectedTransport()
const browser = await chromium.launch({
  channel: process.env.PW_CHANNEL || 'chrome',
  args: ['--disable-gpu', '--disable-gpu-rasterization'],
})
try {
  await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
  const origin = 'http://127.0.0.1:' + server.address().port
  const instant = new Date()
  const canvas = await browser.newPage()
  // 复用同一批种子数据，避免两个浏览器上下文各自创建的时间、标识等差异。
  const demo = await open(browser, origin, 'demo', transport, instant)
  await demo.waitForSelector('.funnel')
  const fixtures = await demo.evaluate(() => ({
    session: { ...sessionStorage },
    local: { ...localStorage },
  }))
  const app = await open(browser, origin, 'app', transport, instant, fixtures)
  const pair = [app, demo]
  for (let i = 0; i < pages.length; i++) await compare(pair, canvas, i)
  await writeFile(
    new URL('index.html', report),
    `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>HR-AgentOS 双版本对照</title>
  <style>body{margin:4%;font:16px/1.7 system-ui;color:#142147;background:#f5f7fc} img{width:100%;border-radius:10px;box-shadow:0 5px 24px #17224d14}article{display:grid;grid-template-columns:1fr 1fr;gap:1.4vw}section{margin:4em 0}a{color:#4b50b8;text-decoration:none}h2{margin-bottom:0}</style>
  <h1>工作台页面对照</h1><p>左侧为正式构建在测试环境中注入同一组模拟接口，右侧为演示构建。桌面视口 1440 × 960，不比较右上角的模式和账号显示。点击截图查看大图。</p>
  ${results
    .map(
      (
        r,
      ) => `<section><h2>${r.slug}　${r.title}</h2><p>可见控件与标题 ${r.controls} 项 · ${r.identical ? '位置与标签一致' : '需核对'} · ${r.diff} 个像素不同</p><article>
  ${['app', 'demo'].map((k) => `<a href="${r.slug}-${k}.png">${k === 'app' ? '正式构建' : '演示构建'}<img src="${r.slug}-${k}.png"></a>`).join('')}</article></section>`,
    )
    .join('')}</html>`,
  )
  assert.deepEqual(failures, [])
} finally {
  await browser.close()
  server.close()
}
