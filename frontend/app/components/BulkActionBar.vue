<script setup lang="ts">
// The bulk action bar (#253): appears when rows are selected, states
// the count, and clears with one click.

defineProps<{
  /** How many rows are selected. */
  count: number
  /** What is being acted on, e.g. "messages". */
  noun?: string
}>()

const emit = defineEmits<{ clear: [] }>()
</script>

<template>
  <div
    v-if="count > 0"
    class="sticky bottom-4 z-10 mx-auto max-w-3xl rounded-lg border border-default bg-elevated/95 backdrop-blur px-4 py-2.5 flex flex-wrap items-center gap-3 shadow-lg"
    role="toolbar"
    aria-label="Bulk actions"
  >
    <span class="text-sm font-semibold tabular-nums">
      {{ count }} {{ noun || 'selected' }}{{ count === 1 ? '' : 's' }} selected
    </span>
    <div class="flex flex-wrap items-center gap-2 flex-1">
      <slot />
    </div>
    <UButton
      variant="ghost"
      color="neutral"
      size="sm"
      icon="i-lucide-x"
      @click="emit('clear')"
    >
      Clear
    </UButton>
  </div>
</template>
