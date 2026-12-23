<script setup lang="ts">
// The empty state (#253): "No mail yet" (with a next step) and
// "No matches" (with Clear filters) are different situations.

withDefaults(
  defineProps<{
    /** No data exists at all — suggest the next step. */
    noData?: boolean
    /** What to suggest when there is nothing yet. */
    nextStep?: string
    icon?: string
    /** Filters produced nothing; offer to clear them. */
    filtersActive?: boolean
  }>(),
  { noData: false, nextStep: '', icon: 'i-lucide-inbox', filtersActive: false },
)

const emit = defineEmits<{ clear: [] }>()
</script>

<template>
  <div class="flex flex-col items-center justify-center gap-3 p-8 text-center">
    <UIcon :name="filtersActive ? 'i-lucide-search-x' : icon" class="size-10 text-dimmed" />
    <template v-if="filtersActive">
      <p class="text-sm font-medium">No matches</p>
      <p class="text-sm text-muted">Nothing in the mail flow fits these filters.</p>
      <UButton size="sm" variant="outline" color="neutral" icon="i-lucide-x" @click="emit('clear')">
        Clear filters
      </UButton>
    </template>
    <template v-else>
      <p class="text-sm font-medium">No mail yet</p>
      <p v-if="nextStep" class="text-sm text-muted max-w-xs">{{ nextStep }}</p>
      <slot />
    </template>
  </div>
</template>
