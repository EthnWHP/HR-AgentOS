// Production transport. The isolated demo build substitutes this module at build time.
export const isShowcase = false
export const requestBackend = (path: string, init: RequestInit) => fetch('/api/v1' + path, init)
export const shareUrl = (token: string) => location.origin + '/exam-share/' + encodeURIComponent(token)
export const resetPreview = () => {
  throw new Error('Not a showcase build')
}
