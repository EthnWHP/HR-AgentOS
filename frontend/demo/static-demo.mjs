// Online checks are limited to the published demo. Keep all test data in the browser.
const pages = 'https://ethnwhp.github.io/HR-AgentOS/demo/'
export function demoUrl() {
  const url = new URL(process.env.DEMO_URL || 'http://127.0.0.1:4174/', import.meta.url)
  const local = url.protocol === 'file:' || ['localhost', '127.0.0.1'].includes(url.hostname)
  if (!local && ![pages, pages + 'index.html'].includes(url.href.split('#')[0])) {
    throw new Error('仅支持本地演示或 HR-AgentOS 的 GitHub Pages 演示页')
  }
  return url
}

export async function restrictRequests(scope, url, errors) {
  scope.setDefaultNavigationTimeout(30000)
  await scope.route('**/*', (route) => {
    const req = route.request()
    const target = new URL(req.url())
    if (
      req.method() !== 'GET' ||
      target.origin !== url.origin ||
      target.pathname.includes('/api/') ||
      ['fetch', 'xhr', 'eventsource', 'ping'].includes(req.resourceType()) ||
      (url.href.startsWith(pages) && (!target.href.startsWith(pages) || target.search))
    ) {
      errors.push('非静态请求 ' + target.pathname)
      return route.abort()
    }
    return route.continue()
  })
}
