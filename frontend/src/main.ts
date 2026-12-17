import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router } from './router'
import { useSession } from './stores/session'
import { api } from './api'
import './style.css'

const app = createApp(App)
app.use(createPinia())
const session = useSession()
api.onExpired(() => {
  session.clear()
  void router.replace('/login')
})
app.use(router)
app.mount('#app')
