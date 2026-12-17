<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, BriefcaseBusiness, Check, FileText, ListChecks, Sparkles } from 'lucide-vue-next'
import { api, ApiError } from '../api'
import { useSession } from '../stores/session'

const router = useRouter()
const session = useSession()
const register = ref(false)
const username = ref('')
const email = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

function toggle() {
  register.value = !register.value
  session.notice = ''
  password.value = ''
  error.value = ''
}

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  session.notice = ''
  try {
    if (register.value) {
      await api.register(username.value, email.value, password.value)
      register.value = false
    }
    await session.login(username.value, password.value)
    await router.replace('/dashboard')
  } catch (e) {
    error.value =
      e instanceof ApiError && e.code !== 'INVALID_INPUT' ? e.message : '请检查用户名、邮箱和密码格式'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login">
    <div class="shell">
      <section class="intro">
        <div class="brand">
          <span><BriefcaseBusiness :size="21" /></span>HR Agent
        </div>
        <div class="pitch">
          <h1>招聘工作台</h1>
          <p>撰写职位描述，制定评分标准，<br />对照简历筛选候选人，准备面试方案。</p>
        </div>
        <div class="illustration" aria-hidden="true">
          <div class="paper">
            <FileText :size="24" /> <b>职位描述</b> <i></i><i></i><i></i><i></i><i></i>
          </div>
          <div class="score">
            <b><ListChecks :size="20" />评分标准</b>
            <div v-for="item in ['技能匹配', '工作经验', '教育背景', '项目经验']" :key="item">
              <Check :size="15" />{{ item }}
            </div>
          </div>
          <Sparkles class="spark" :size="32" />
        </div>
      </section>
      <form @submit.prevent="submit">
        <h2>{{ register ? '创建账号' : '登录工作台' }}</h2>
        <p>{{ register ? '注册后将自动登录。' : '使用本地账号管理招聘流程与知识库。' }}</p>
        <label for="username">用户名</label>
        <input
          id="username"
          v-model.trim="username"
          autocomplete="username"
          placeholder="请输入用户名"
          required
          minlength="2"
          maxlength="48"
        />
        <small v-if="register">支持 2–48 位中英文、数字、点、短横线和下划线</small>
        <template v-if="register">
          <label for="email">邮箱</label>
          <input
            id="email"
            v-model.trim="email"
            type="email"
            autocomplete="email"
            placeholder="name@example.com"
            required
            maxlength="254"
          />
        </template>
        <label for="password">密码</label>
        <input
          id="password"
          v-model="password"
          type="password"
          required
          :minlength="register ? 8 : 1"
          maxlength="128"
          :autocomplete="register ? 'new-password' : 'current-password'"
          :placeholder="register ? '至少 8 位' : '请输入密码'"
        />
        <div v-if="error || session.notice" class="error" role="alert">
          {{ error || session.notice }}
        </div>
        <button class="btn primary" type="submit" :disabled="busy">
          {{ busy ? '请稍候…' : register ? '注册并登录' : '登录' }} <ArrowRight :size="17" />
        </button>
        <p class="switch">
          {{ register ? '已有账号？' : '首次使用？'
          }}<button type="button" :disabled="busy" @click="toggle">
            {{ register ? '返回登录' : '创建本地账号' }}
          </button>
        </p>
      </form>
    </div>
  </div>
</template>

<style scoped>
.login {
  min-height: 100svh;
  display: grid;
  place-items: center;
  padding: 36px 24px;
  background: linear-gradient(132deg, #f2f5fc, #f9faff);
}
.shell {
  display: grid;
  grid-template-columns: 1fr 1.02fr;
  max-width: 938px;
  width: 100%;
  background: white;
  border: 1px solid #dfe4f1;
  box-shadow: 0 24px 70px #29356510;
  border-radius: 22px;
  overflow: hidden;
}
.intro {
  display: flex;
  flex-direction: column;
  padding: 44px 50px;
  background: linear-gradient(145deg, #f1f2ff, #e2e5ff);
  position: relative;
  overflow: hidden;
}
.pitch {
  margin: 52px 0 36px;
}
h1 {
  font-size: 32px;
  letter-spacing: 1px;
  margin-bottom: 12px;
}
.pitch p {
  font-size: 16px;
  color: #536183;
  line-height: 1.85;
}
.illustration {
  position: relative;
  min-height: 218px;
  margin: auto auto 0;
  width: 312px;
  user-select: none;
}
.paper,
.score {
  position: absolute;
  background: white;
  border: 1px solid #d6daf5;
  border-radius: 14px;
  box-shadow: 0 13px 34px #4e48bd1c;
  padding: 20px;
}
.paper {
  left: 10px;
  top: 6px;
  width: 185px;
  transform: rotate(-8deg);
  height: 196px;
  color: #4f46e5;
}
.paper b {
  vertical-align: top;
  line-height: 24px;
  margin-left: 5px;
  color: var(--text);
}
.paper i {
  height: 7px;
  border-radius: 4px;
  display: block;
  margin-top: 14px;
  background: #e1e5f6;
}
.paper i:nth-of-type(even) {
  width: 72%;
}
.score {
  right: 4px;
  top: 41px;
  transform: rotate(6deg);
  width: 150px;
}
.score div,
.score b {
  display: flex;
  align-items: center;
  gap: 8px;
}
.score b {
  margin-bottom: 8px;
}
.score div {
  font-size: 12px;
  line-height: 2.1;
  color: #4a5771;
}
.score svg {
  color: #4f46e5;
}
.score div svg {
  color: #0f987f;
}
.spark {
  position: absolute;
  right: 20px;
  top: -10px;
  color: #7066e5;
}
form {
  align-self: center;
  padding: 52px 64px;
}
h2 {
  font-size: 25px;
  letter-spacing: 0.5px;
}
form p {
  margin-top: 6px;
  color: var(--muted);
}
label {
  display: block;
  margin: 22px 0 8px;
  font-weight: 550;
}
small {
  color: var(--muted);
}
input {
  height: 45px;
}
.error {
  margin-top: 12px;
}
form .btn {
  width: 100%;
  margin-top: 28px;
  height: 45px;
  font-size: 15px;
}
.switch {
  text-align: center;
  margin-top: 22px;
}
.switch button {
  color: var(--primary);
  font-weight: 600;
  margin-left: 4px;
}
@media (max-width: 920px) {
  form,
  .intro {
    padding: 36px;
  }
}
@media (max-width: 760px) {
  .shell {
    display: block;
    max-width: 448px;
  }
  .illustration,
  .pitch {
    display: none;
  }
  .intro {
    padding: 26px 28px;
  }
  form {
    padding: 28px;
  }
  .login {
    padding: 16px;
  }
}
</style>
