<script setup lang="ts">
import { computed, ref } from 'vue'
import { RefreshCw } from 'lucide-vue-next'
import type { MailLog } from '../api/mailboxes'
import KnowledgePager from './KnowledgePager.vue'

const props = defineProps<{ logs: MailLog[]; disabled: boolean; error: string; loading: boolean }>()
defineEmits<{ refresh: [] }>()
const state = { running: '抓取中', success: '抓取成功', failed: '抓取失败', partial: '部分失败' }
const page = ref(1)
const size = 5
const shown = computed(() => props.logs.slice((page.value - 1) * size, page.value * size))
</script>

<template>
  <section class="card" aria-label="抓取日志">
    <header>
      <h2>抓取日志 <small>最近 50 条</small></h2>
      <button class="btn" :disabled="disabled" @click="$emit('refresh')">
        <RefreshCw :size="14" />刷新日志
      </button>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="loading" role="status">正在读取抓取日志…</p>
    <p v-else-if="!logs.length && !error">
      暂无抓取记录。手动抓取最多扫描最近 50 封，自动抓取每轮最多扫描 10 封。
    </p>
    <article v-for="log of shown" :key="log.id" data-testid="mail-log">
      <div class="summary">
        <b>{{ log.trigger === 'manual' ? '手动抓取' : '自动抓取' }}</b>
        <time>{{ new Date(log.created_at).toLocaleString('zh-CN', { hour12: false }) }}</time>
        <span :class="log.status">{{ state[log.status] }}</span>
      </div>
      <div class="numbers">
        <span
          >搜索命中 <b>{{ log.found }}</b></span
        >
        <span
          >实际扫描 <b>{{ log.scanned }}</b></span
        >
        <span
          >重复邮件 <b>{{ log.duplicates }}</b></span
        >
        <span
          >跳过 <b>{{ log.skipped }}</b></span
        >
        <span
          >保存附件 <b>{{ log.saved }}</b></span
        >
        <span
          >评分成功 <b>{{ log.evaluated }}</b></span
        >
        <span :class="{ failed: log.failed }"
          >失败 <b>{{ log.failed }}</b></span
        >
      </div>
      <p v-if="Object.keys(log.by_type).length" class="types">
        可处理附件
        <span v-for="(value, key) in log.by_type" :key="key">{{ key.toUpperCase() }} {{ value }}</span>
      </p>
      <p v-if="log.message" :class="{ failed: log.status === 'failed' || log.status === 'partial' }">
        {{ log.message }}
      </p>
    </article>
    <KnowledgePager
      label="日志"
      v-bind="{ page, size, total: logs.length, disabled }"
      @change="page = $event"
    />
  </section>
</template>

<style scoped>
.card {
  padding: 18px 22px;
  overflow-wrap: anywhere;
}
header,
.summary,
.numbers,
.types {
  display: flex;
  align-items: center;
  gap: 6px 14px;
  flex-wrap: wrap;
}
header {
  justify-content: space-between;
}
h2 {
  font-size: 18px;
}
small,
time,
p,
.numbers {
  font-size: 13px;
  color: var(--muted);
  font-weight: 400;
}
small {
  margin-left: 5px;
}
.btn {
  min-height: 34px;
  padding: 6px 10px;
  font-size: 13px;
}
article {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.summary span {
  font-size: 13px;
  color: var(--primary);
  margin-left: auto;
}
.numbers {
  gap: 6px 18px;
  background: var(--bg);
  margin-top: 10px;
  padding: 9px 12px;
  border-radius: 8px;
}
.numbers b {
  color: var(--text);
  margin-left: 2px;
}
p {
  margin-top: 8px;
}
.summary .success {
  color: #157256;
}
.summary .partial {
  color: #9b5306;
}
.failed,
.summary .failed,
.numbers .failed b {
  color: #aa2038;
}
@media (max-width: 560px) {
  .card {
    padding: 14px;
  }
  .numbers {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px 12px;
  }
  .numbers span {
    display: flex;
    justify-content: space-between;
  }
  .summary time {
    order: 3;
    width: 100%;
  }
}
</style>
