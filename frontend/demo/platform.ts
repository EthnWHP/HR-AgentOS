// No dependency on the real transport. Unsupported actions fail locally.
export { demoSend as requestBackend } from './transport'
export { resetPreview } from './core'
export const isShowcase = true
export const shareUrl = (token: string) =>
  location.href.split('#')[0] + '#/exam-share/' + encodeURIComponent(token)
