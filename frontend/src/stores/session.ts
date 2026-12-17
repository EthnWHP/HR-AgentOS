import { ref } from 'vue'
import { defineStore } from 'pinia'
import { api, ApiError } from '../api'

export const useSession = defineStore('session', () => {
  const username = ref('')
  const mode = ref<'demo' | 'live'>('demo')
  const notice = ref('')
  let initialized = false

  function clear() {
    username.value = ''
    initialized = true
  }
  async function identify() {
    const user = await api.me()
    mode.value = await api.mode()
    username.value = user.username
  }
  async function restore() {
    if (initialized) return
    initialized = true
    try {
      await api.refresh()
      await identify()
    } catch (error) {
      if (error instanceof ApiError && error.code !== 'REFRESH_INVALID') notice.value = error.message
      clear()
    }
  }
  async function login(name: string, password: string) {
    notice.value = ''
    await api.login(name, password)
    await identify()
  }
  async function logout() {
    try {
      await api.logout()
    } catch {
      notice.value = '本地会话已清除，服务端登出未确认。请联网后重新登录并登出。'
    } finally {
      clear()
    }
  }
  return { username, mode, notice, clear, restore, login, logout }
})
