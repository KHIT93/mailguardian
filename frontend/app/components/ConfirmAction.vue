<script setup lang="ts">
// Destructive confirmations state the count (#253): "Delete 14
// messages" — the operator sees exactly what they agreed to.

defineProps<{
  open: boolean
  title: string
  description?: string
  confirmLabel: string
  confirmIcon?: string
  loading?: boolean
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
  confirm: []
}>()

function close() {
  emit('update:open', false)
}
</script>

<template>
  <UModal
    :open="open"
    :title="title"
    @update:open="value => !value && close()"
  >
    <template #body>
      <p v-if="description" class="text-sm text-muted">{{ description }}</p>
      <slot />
    </template>
    <template #footer>
      <div class="flex justify-end gap-2 w-full">
        <UButton variant="ghost" color="neutral" @click="close">Cancel</UButton>
        <UButton
          color="error"
          :icon="confirmIcon || 'i-lucide-trash-2'"
          :loading="loading"
          @click="emit('confirm')"
        >
          {{ confirmLabel }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>
