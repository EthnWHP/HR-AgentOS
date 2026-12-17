<script setup lang="ts">
import { isShowcase } from '../platform'
import { computed, onMounted, ref } from 'vue'
import { X } from 'lucide-vue-next'
import { ApiError } from '../api'
import { mailApi, type Mailbox } from '../api/mailboxes'

const props = defineProps<{ item: Mailbox | null }>()
const emit = defineEmits<{ saved: [value: Mailbox]; close: [] }>()
const dialog = ref<HTMLDialogElement>()
const password = ref<HTMLInputElement>()
const saving = ref(false)
const error = ref('')

const protocols = ['imap', 'smtp'] as const
function initial() {
  const item = props.item
  return {
    email: item?.email ?? '',
    imap_host: item?.imap_host ?? '',
    imap_port: item?.imap_port ?? 993,
    imap_security: item?.imap_security ?? 'ssl',
    smtp_host: item?.smtp_host ?? '',
    smtp_port: item?.smtp_port ?? 465,
    smtp_security: item?.smtp_security ?? 'ssl',
    keywords: (item?.keywords ?? ['简历', '应聘', '求职']).join('，'),
    job_titles: item?.job_titles.join('，') ?? '',
    enabled: item?.enabled ?? true,
    auto_fetch: item?.auto_fetch ?? false,
    interval_minutes: item?.interval_minutes ?? 30,
    use_default: item?.use_default ?? false,
  }
}

const input = ref(initial())
const needsPassword = computed(() => {
  const item = props.item
  return (
    !item ||
    protocols.some(
      (key) =>
        input.value[`${key}_host`].trim() !== item[`${key}_host`] ||
        input.value[`${key}_port`] !== item[`${key}_port`] ||
        input.value[`${key}_security`] !== item[`${key}_security`],
    )
  )
})

onMounted(() => dialog.value!.showModal())

function reset() {
  input.value = initial()
  password.value!.value = ''
  error.value = ''
}

function terms(value: string) {
  return [
    ...new Set(
      value
        .split(/[，,、]/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  ]
}

async function save() {
  if (saving.value) return
  const job_titles = terms(input.value.job_titles)
  const keywords = terms(input.value.keywords)
  if (!job_titles.length || job_titles.length > 10 || keywords.length > 10) {
    error.value = '请填写 1 至 10 个岗位，主题关键词最多 10 个。'
    return
  }
  if ([...job_titles, ...keywords].some((term) => term.length > 100)) {
    error.value = '单个岗位或关键词不能超过 100 个字符。'
    return
  }
  if (needsPassword.value && !password.value!.value.trim()) {
    error.value = '请填写邮箱授权码或密码。'
    return
  }
  saving.value = true
  error.value = ''
  try {
    // 授权码不进入可回读的邮箱对象，原服务器未变且留空时不提交密码字段。
    const saved = await mailApi.save(
      {
        ...input.value,
        job_titles,
        keywords,
        ...(password.value!.value ? { password: password.value!.value } : {}),
      },
      props.item?.id,
    )
    emit('saved', saved)
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : '邮箱保存失败，请重试'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <dialog
    ref="dialog"
    aria-labelledby="mail-title"
    @cancel="saving && $event.preventDefault()"
    @close="emit('close')"
  >
    <form @submit.prevent="save">
      <header>
        <h2 id="mail-title">{{ item ? '编辑邮箱' : '新增邮箱' }}</h2>
        <button type="button" aria-label="关闭" :disabled="saving" @click="dialog?.close()">
          <X :size="18" />
        </button>
      </header>
      <fieldset :disabled="saving">
        <div class="columns">
          <label
            >邮箱地址
            <input
              type="email"
              name="email"
              v-model.trim="input.email"
              placeholder="hr@company.com"
              required
              :readonly="!!item"
              maxlength="254"
              autocomplete="off"
            />
          </label>
          <label
            >{{ isShowcase ? '示例授权码（勿填真实密码）' : '邮箱授权码或密码' }}
            <input
              type="password"
              name="password"
              ref="password"
              maxlength="512"
              :required="needsPassword"
              autocomplete="new-password"
              :placeholder="
                isShowcase
                  ? '仅填虚构示例，不保存授权码'
                  : needsPassword
                    ? '建议使用专用授权码'
                    : '留空沿用原授权码'
              "
            />
          </label>
        </div>
        <p v-if="item && needsPassword" class="warn">服务器连接设置已更改，请重新填写授权码。</p>
        <div class="servers" v-for="key in protocols" :key="key">
          <label>
            {{ key.toUpperCase() }} 服务器{{ key === 'smtp' ? '（选填）' : '' }}
            <input
              v-model.trim="input[`${key}_host`]"
              :name="key + '_host'"
              :required="key === 'imap'"
              maxlength="253"
              :placeholder="key + '.company.com'"
            />
          </label>
          <label
            >端口
            <input
              type="number"
              v-model.number="input[`${key}_port`]"
              :name="key + '_port'"
              min="1"
              max="65535"
              required
              :aria-label="key.toUpperCase() + ' 端口'"
            />
          </label>
          <label
            >加密方式
            <select
              v-model="input[`${key}_security`]"
              :name="key + '_security'"
              :aria-label="key.toUpperCase() + ' 加密方式'"
            >
              <option value="ssl">SSL / TLS</option>
              <option value="starttls">STARTTLS</option>
            </select>
          </label>
        </div>
        <p>只允许加密连接。这里的 SMTP 仅用于测试连接，智能助手的发件账号单独配置。</p>
        <div class="columns rules">
          <label
            >目标岗位
            <input
              name="job_titles"
              v-model="input.job_titles"
              placeholder="如 数据分析师，产品经理"
              required
            />
            <small>单个岗位固定使用，多个岗位按主题和简历匹配。</small>
          </label>
          <label
            >主题关键词（选填）
            <input name="keywords" v-model="input.keywords" placeholder="留空则不限制主题" />
            <small>匹配任一关键词即可。岗位和关键词用逗号分隔。</small>
          </label>
        </div>
        <label class="check">
          <input type="checkbox" name="use_default" v-model="input.use_default" />
          无本人岗位评分标准时，允许使用通用量表
        </label>
        <p>
          优先使用本人同名岗位的启用标准。没有可用标准且未勾选通用量表时，系统会保留附件，待补充标准后可重试评分。
        </p>
        <div class="schedule">
          <label class="check">
            <input
              type="checkbox"
              name="enabled"
              v-model="input.enabled"
              @change="!input.enabled && (input.auto_fetch = false)"
            />
            启用邮箱
          </label>
          <label class="check"
            ><input
              type="checkbox"
              name="auto_fetch"
              v-model="input.auto_fetch"
              :disabled="!input.enabled"
            />
            自动抓取</label
          >
          <label
            >抓取间隔（分钟）
            <input
              name="interval_minutes"
              type="number"
              min="1"
              max="1440"
              v-model.number="input.interval_minutes"
              required
            />
          </label>
        </div>
        <p v-if="input.auto_fetch && input.enabled" class="warn">
          自动抓取每轮最多扫描最近 10
          封，停机期间不补抓。附件将保存并评分，真实模式会将简历和岗位相关信息发送至模型服务，请确认已获授权。
        </p>
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <footer>
          <button type="button" class="link" @click="reset">重置</button>
          <button type="button" class="btn" @click="dialog?.close()">取消</button>
          <button class="btn primary" type="submit">{{ saving ? '保存中…' : '保存邮箱' }}</button>
        </footer>
      </fieldset>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  width: min(680px, 95%);
  max-height: 94dvh;
  padding: 22px 24px;
  color: var(--text);
  border: 0;
  border-radius: 14px;
}
dialog::backdrop {
  background: #1b264a55;
}
fieldset {
  margin: 0;
  border: none;
  padding: 0;
  min-width: 0;
}
header,
footer,
.schedule,
.check {
  display: flex;
  align-items: center;
  gap: 10px;
}
header {
  justify-content: space-between;
}
h2 {
  font-size: 19px;
}
.columns,
.servers {
  display: grid;
  gap: 14px;
  margin-top: 14px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.servers {
  grid-template-columns: minmax(0, 1fr) 100px 144px;
}
label {
  font-weight: 550;
  min-width: 0;
}
input,
select {
  font-weight: 400;
  margin-top: 6px;
  min-width: 0;
}
input[readonly] {
  background: var(--bg);
  color: var(--muted);
}
p:not(.error),
small {
  display: block;
  color: var(--muted);
  font-size: 13px;
  font-weight: 400;
  margin-top: 6px;
}
p.warn {
  color: #985110;
}
.rules {
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
.rules + label {
  margin-top: 15px;
}
.check {
  gap: 7px;
}
input[type='checkbox'] {
  width: 16px;
  height: 16px;
  flex: none;
  margin: 0;
  accent-color: var(--primary);
}
.schedule {
  gap: 12px 24px;
  margin: 16px 0 10px;
  flex-wrap: wrap;
}
.schedule label:last-child {
  margin-left: auto;
}
.schedule input[type='number'] {
  width: 92px;
  margin: 0;
}
.error {
  margin-top: 14px;
}
footer {
  justify-content: flex-end;
  border-top: 1px solid var(--line);
  padding-top: 16px;
  margin-top: 18px;
}
.link {
  margin-right: auto;
  color: var(--primary);
}
@media (max-width: 620px) {
  dialog {
    padding: 18px 14px;
  }
  .columns {
    grid-template-columns: minmax(0, 1fr);
  }
  .servers {
    grid-template-columns: minmax(0, 1fr) minmax(130px, 1fr);
  }
  .servers label:first-child {
    grid-column: 1/-1;
  }
  .schedule label:last-child {
    margin-left: 0;
  }
}
</style>
