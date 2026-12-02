<script setup lang="ts">
import { computed, ref } from 'vue'

import type { EntryRow, ModuleMeta } from '@/data/types'

const props = defineProps<{
  meta: ModuleMeta
  row: EntryRow
  action: string
  busy: boolean
}>()

const emit = defineEmits<{
  close: []
  submit: [values: Record<string, string>]
}>()

const fields = computed(() => {
  const configured = props.meta.actionFields?.[props.action]
  if (configured?.length) return configured
  return props.meta.fields.slice(0, 3)
})

// 能从当前记录带出的值先填好，维修员只补现场信息。
const values = ref<Record<string, string>>(
  Object.fromEntries(
    fields.value.map((field) => {
      const current = props.row[field]
      return [field, current === undefined || current === null ? '' : String(current)]
    }),
  ),
)

const showRowId = computed(() => props.meta.key === 'battery')

function submit() {
  emit('submit', { ...values.value })
}
</script>

<template>
  <div class="modal-backdrop" data-testid="action-modal">
    <form class="modal" @submit.prevent="submit">
      <h3>{{ action }} · {{ meta.entity }} {{ row.id }}</h3>
      <p class="page-desc">
        航标 {{ row['航标编号'] ?? '—' }}，电池 {{ row['电池编号'] ?? '—' }}。
        <span v-if="showRowId">办理对象是电池日志行，装机依据以服务端为准。</span>
      </p>
      <label v-for="field in fields" :key="field" class="create-field">
        <span>{{ field }}</span>
        <input v-model="values[field]" :data-testid="`action-field-${field}`" :placeholder="`填写${field}`" />
      </label>
      <div class="page-actions">
        <button class="btn" type="button" @click="emit('close')">取消</button>
        <button class="btn primary" data-testid="submit-action" type="submit" :disabled="busy">
          {{ busy ? '提交中…' : `确认${action}` }}
        </button>
      </div>
    </form>
  </div>
</template>
