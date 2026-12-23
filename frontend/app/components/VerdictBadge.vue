<script setup lang="ts">
// One badge for the verdict language (#251): plain words first, color and
// icon carry the same meaning so nothing relies on color alone.

const props = withDefaults(
  defineProps<{
    verdict?: string | null
    size?: 'xs' | 'sm' | 'md' | 'lg'
  }>(),
  { verdict: null, size: 'md' },
)

const style = computed(() => verdictStyle(props.verdict))
</script>

<template>
  <UBadge :color="style.color" :icon="style.icon" :size="size" variant="subtle">
    {{ style.label }}
  </UBadge>
</template>
