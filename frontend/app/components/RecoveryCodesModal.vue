<script setup lang="ts">
// The recovery codes an enrollment issued: shown exactly once, with a
// copy-all affordance and an explicit "I saved them" acknowledgement.

const props = defineProps<{
  open: boolean
  codes: string[]
  /** Why they exist (first enrollment or regeneration). */
  reason?: 'totp' | 'regenerate'
}>()

const emit = defineEmits<{ 'update:open': [value: boolean], saved: [] }>()

const copied = ref(false)

async function copyAll() {
  try {
    await navigator.clipboard.writeText(props.codes.join('\n'))
    copied.value = true
  } catch {
    copied.value = false
  }
}
</script>

<template>
  <UModal
    :open="open"
    title="Recovery codes"
    description="These are shown only once. Save them somewhere safe."
    :dismissible="false"
    @update:open="value => !value && emit('update:open', false)"
  >
    <template #body>
      <div class="space-y-4">
        <p v-if="reason === 'totp'" class="text-sm text-muted">
          If you lose your authenticator, any one of these codes completes
          your sign-in once.
        </p>
        <div class="grid grid-cols-2 gap-2">
          <code
            v-for="code in codes"
            :key="code"
            class="block rounded-md border border-default bg-muted/25 px-2 py-1.5 text-center text-sm select-all"
          >{{ code }}</code>
        </div>
      </div>
    </template>
    <template #footer>
      <div class="flex justify-between gap-2 w-full">
        <UButton
          variant="outline"
          color="neutral"
          icon="i-lucide-clipboard-copy"
          :loading="false"
          @click="copyAll"
        >
          {{ copied ? 'Copied' : 'Copy all' }}
        </UButton>
        <UButton icon="i-lucide-check" @click="emit('saved')">
          I saved these codes
        </UButton>
      </div>
    </template>
  </UModal>
</template>
