<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { loadHandoverReceipt, loadInstallationSummary } from '@/api/backend-service'

type Receipt = Record<string, unknown>

const props = defineProps<{ beacon: string }>()
const currentBeacon = ref(props.beacon)

watch(
  () => props.beacon,
  (value) => {
    if (value) currentBeacon.value = value
  },
)

const summary = ref<Record<string, unknown> | null>(null)
const receipt = ref<Receipt | null>(null)
const message = ref('')
const loading = ref(false)
const receiptId = ref('')

function text(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  return String(value)
}

async function loadSummary() {
  loading.value = true
  message.value = ''
  try {
    summary.value = await loadInstallationSummary(currentBeacon.value)
  } catch (error) {
    summary.value = null
    message.value = error instanceof Error ? error.message : '装机依据读取失败'
  } finally {
    loading.value = false
  }
}

async function lookupReceipt() {
  if (!receiptId.value.trim()) {
    message.value = '先填写交接编号'
    return
  }
  loading.value = true
  message.value = ''
  try {
    receipt.value = await loadHandoverReceipt(receiptId.value.trim())
    message.value = `交接 ${receipt.value['交接编号']} 已由服务端接收`
  } catch (error) {
    receipt.value = null
    message.value = error instanceof Error ? error.message : '尚未查到该换装回执'
  } finally {
    loading.value = false
  }
}

const current = () => (summary.value?.['当前装机'] ?? null) as Receipt | null
const power = () => (summary.value?.['电源状态'] ?? null) as Receipt | null
const readings = () => (summary.value?.['电压记录'] ?? []) as Receipt[]

const canContinue = computed(() => {
  const value = summary.value?.['可否继续电源核查']
  if (value === undefined) return '—'
  return value ? '可以继续' : '还不能继续'
})

const missingBasis = computed(
  () => power()?.['核查状态'] === '待依据',
)
</script>

<template>
  <section class="install-panel" data-testid="installation-panel">
    <header class="install-head">
      <div>
        <h3>航标 {{ currentBeacon || '—' }} 的装机依据</h3>
        <p class="page-desc">另一班可在这里确认服务端是否已能继续办理电源核查。</p>
      </div>
      <button class="btn" data-testid="load-summary" type="button" :disabled="loading" @click="loadSummary">
        {{ loading ? '读取中…' : '读取装机依据' }}
      </button>
    </header>

    <p v-if="message" class="error-text" data-testid="install-message">{{ message }}</p>

    <div v-if="summary" class="install-grid">
      <article class="install-card">
        <h4>当前装机</h4>
        <dl v-if="current()">
          <dt>电池</dt><dd>{{ text(current()!['电池编号']) }}</dd>
          <dt>换下</dt><dd>{{ text(current()!['换下电池']) }}</dd>
          <dt>装机时间</dt><dd>{{ text(current()!['换装时间']) }}</dd>
          <dt>装机状态</dt><dd>{{ text(current()!['装机状态']) }}</dd>
          <dt>交接状态</dt><dd>{{ text(current()!['交接状态']) }}</dd>
          <dt>现场装机联</dt><dd>{{ text(current()!['现场装机联']) }}</dd>
          <dt>旧电池回库</dt><dd>{{ text(current()!['旧电池回库点验']) }}</dd>
          <dt>回执完整</dt><dd>{{ text(current()!['回执完整']) }}</dd>
        </dl>
        <p v-else>还没有装机记录。</p>
        <p class="install-hint" data-testid="can-continue">
          可否继续电源核查：{{ canContinue }}
          <span v-if="missingBasis">（电源核查待装机依据，可回原申请接续）</span>
        </p>
      </article>

      <article class="install-card">
        <h4>电源待办</h4>
        <dl v-if="power()">
          <dt>当前电池</dt><dd>{{ text(power()!['当前电池']) }}</dd>
          <dt>采用装机状态</dt><dd>{{ text(power()!['采用装机状态']) }}</dd>
          <dt>核查状态</dt><dd>{{ text(power()!['核查状态']) }}</dd>
          <dt>受理时机</dt><dd>{{ text(power()!['受理时机']) }}</dd>
          <dt>待办状态</dt><dd>{{ text(power()!['待办状态']) }}</dd>
          <dt>换装结论</dt><dd>{{ text(power()!['换装结论']) }}</dd>
        </dl>
        <p v-else>该航标还没有电源待办。</p>
      </article>

      <article class="install-card wide">
        <h4>电压记录（按原电池编号与采样时刻可查回）</h4>
        <table class="data-table">
          <thead>
            <tr><th>电池</th><th>电压</th><th>采样时间</th><th>读数类型</th><th>采用状态</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in readings()" :key="String(row['id'])">
              <td>{{ text(row['电池编号']) }}</td>
              <td>{{ text(row['电池电压']) }}</td>
              <td>{{ text(row['采样时间']) }}</td>
              <td>{{ text(row['读数类型']) }}</td>
              <td>{{ text(row['采用状态']) }}</td>
            </tr>
            <tr v-if="!readings().length"><td colspan="5" class="empty-state">暂无电压记录</td></tr>
          </tbody>
        </table>
      </article>
    </div>

    <form class="receipt-bar" @submit.prevent="lookupReceipt">
      <label class="filter-item">
        <span>换装回执（交接编号）</span>
        <input v-model="receiptId" data-testid="receipt-id" placeholder="H-航标-电池-时间" />
      </label>
      <button class="btn" data-testid="lookup-receipt" type="submit" :disabled="loading">按交接编号找回执</button>
      <span v-if="receipt" class="receipt-note">
        {{ text(receipt['电池编号']) }} / {{ text(receipt['换装时间']) }} / {{ text(receipt['交接状态']) }}
      </span>
    </form>
  </section>
</template>
