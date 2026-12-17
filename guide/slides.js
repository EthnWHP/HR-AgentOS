const $ = (s) => document.querySelector(s)
const pages = [...document.querySelectorAll('main section')]
const pad = (n) => String(n).padStart(2, '0')
const title = (s) => s.dataset.title || s.querySelector('h2').textContent
const chapter = (i) =>
  ['产品定位', '业务场景', '技术架构', '评测与改进'][i < 5 ? 0 : i < 14 ? 1 : i < 17 ? 2 : 3]
const panel = $('#panel')
let page = 0
function openPanel(name, html, type = '') {
  panel.className = type
  panel.querySelector('b').textContent = name
  $('.content').innerHTML = html
  panel.showModal()
  $('.content').scrollTop = 0
}
pages.forEach((s, i) => {
  const ribbon = document.createElement('div')
  ribbon.className = 'ribbon'
  ribbon.innerHTML =
    '<span><img src="assets/mark.svg" alt="">HR-AgentOS</span><span>' +
    chapter(i) +
    '　/　' +
    pad(i + 1) +
    '</span>'
  s.prepend(ribbon)
  s.querySelectorAll('figure').forEach((f) => {
    const { image, caption } = f.dataset
    f.innerHTML =
      '<button aria-label="放大' +
      caption +
      '"><img alt="' +
      caption +
      '" src="assets/' +
      image +
      '.png"></button><figcaption data-print="' +
      caption +
      '">' +
      caption +
      '　↗</figcaption>'
    f.querySelector('button').onclick = () =>
      openPanel(caption + ' · 演示模式，合成数据', f.querySelector('button').innerHTML, 'zoom')
  })
})
function show(n) {
  page = Math.min(pages.length - 1, Math.max(0, Number.isInteger(n) ? n : 0))
  pages.forEach((s, i) => s.classList.toggle('current', i === page))
  $('#prev').disabled = page === 0
  $('#next').disabled = page === pages.length - 1
  $('output').textContent = pad(page + 1) + ' / ' + pages.length
  $('#bar i').style.width = ((page + 1) * 100) / pages.length + '%'
  $('#name').textContent = chapter(page) + '　·　' + title(pages[page])
  document.title = pad(page + 1) + '　' + title(pages[page]) + ' | HR-AgentOS'
  if (location.hash !== '#' + (page + 1)) history.replaceState(null, '', '#' + (page + 1))
  window.scrollTo(0, 0)
}
$('#next').onclick = () => show(page + 1)
$('#prev').onclick = () => show(page - 1)
$('#toc').onclick = () => {
  openPanel(
    '产品导览目录',
    pages
      .map(
        (s, i) =>
          '<button class="choice ' +
          (i === page ? 'chosen' : '') +
          '"><span>' +
          pad(i + 1) +
          '</span>' +
          title(s) +
          '</button>',
      )
      .join(''),
  )
  panel.querySelectorAll('.choice').forEach(
    (a, i) =>
      (a.onclick = () => {
        panel.close()
        show(i)
      }),
  )
  panel.querySelector('.chosen').scrollIntoView({ block: 'center' })
}
$('#talk').onclick = () =>
  openPanel(
    '页面说明　/　' + pad(page + 1),
    '<h3>' + title(pages[page]) + '</h3><p>' + pages[page].querySelector('aside').textContent + '</p>',
  )
panel.querySelector('button').onclick = () => panel.close()
panel.onclick = (e) => {
  if (e.target === panel) panel.close()
}
if (!document.fullscreenEnabled) $('#full').hidden = true
$('#full').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
  } catch {
    openPanel('全屏不可用', '请在独立浏览器窗口中打开产品导览。')
  }
}
document.onfullscreenchange = () =>
  ($('#full').textContent = document.fullscreenElement ? '退出全屏' : '全屏')
onkeydown = (e) => {
  if (panel.open || e.ctrlKey || e.metaKey || e.altKey) return
  const movement = {
    ArrowLeft: page - 1,
    PageUp: page - 1,
    ArrowRight: page + 1,
    PageDown: page + 1,
    Home: 0,
    End: pages.length - 1,
  }
  if (Object.hasOwn(movement, e.key)) {
    e.preventDefault()
    show(movement[e.key])
  }
}
let start
$('main').ontouchstart = (e) => (start = e.touches.length === 1 ? e.touches[0] : null)
$('main').ontouchend = (e) => {
  const touch = e.changedTouches[0]
  if (!start || !touch) return
  const dx = touch.clientX - start.clientX
  if (Math.abs(dx) > 65 && Math.abs(dx) > 2 * Math.abs(touch.clientY - start.clientY))
    show(page + (dx < 0 ? 1 : -1))
}
onhashchange = () => show(Number(location.hash.slice(1)) - 1)
onhashchange()
