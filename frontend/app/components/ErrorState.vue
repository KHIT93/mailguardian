<script setup lang="ts">
// The error state (#253): say what failed, offer to try again.

defineProps<{
  /** What could not be loaded, in plain words. */
  what?: string
}>()

const emit = defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="flex flex-col items-center justify-center gap-3 p-8 text-center">
    <UIcon name="i-lucide-cloud-alert" class="size-10 text-error" />
    <p class="text-sm font-medium">
      {{ what ? `Could not load ${what}` : 'Something failed to load' }}
    </p>
    <p class="text-sm text-muted max-w-xs">
      The backend may be restarting, or the request was interrupted.
    </p>
    <UButton size="sm" variant="outline" color="neutral" icon="i-lucide-rotate-cw" @click="emit('retry')">
      Retry
    </UButton>
  </div>
</template>
