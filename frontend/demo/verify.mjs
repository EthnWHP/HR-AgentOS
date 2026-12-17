// Use the compiled product by default, with no server or credentials required.
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const env = {
  ...process.env,
  DEMO_URL: process.env.DEMO_URL || new URL('../../showcase/demo/index.html', import.meta.url).href,
}
const failed = []
for (const name of ['interview', 'stats', 'recruit', 'knowledge', 'exams', 'mail', 'agent']) {
  console.log('▶', name)
  const script = fileURLToPath(new URL('./verify-' + name + '.mjs', import.meta.url))
  const result = spawnSync(process.execPath, [script], { env, stdio: 'inherit' })
  if (result.status !== 0) failed.push(name)
}
if (failed.length) throw new Error('失败的验收项：' + failed.join('、'))
console.log('全部 7 组桌面和移动交互验收通过')
