<script setup lang="ts">
definePageMeta({ layout: 'blank' })
useHead({ title: 'Sign in — MailGuardian' })

const { login } = useAuth()
const email = ref('')
const password = ref('')
const totpCode = ref('')
const mfaRequired = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)

async function submit() {
  busy.value = true
  error.value = null
  const result = await login(email.value, password.value, totpCode.value || undefined)
  busy.value = false
  if (result.ok) {
    await navigateTo('/messages')
    return
  }
  if (result.mfaRequired) {
    mfaRequired.value = true
    return
  }
  error.value = result.error || 'Sign-in failed'
}
</script>

<template>
  <div class="min-h-screen bg-default text-default flex items-center justify-center p-4">
    <div class="w-full max-w-sm space-y-6">
      <div class="text-center space-y-2">
        <UIcon name="i-lucide-mail-check" class="size-10 text-primary" />
        <h1 class="text-2xl font-bold">MailGuardian</h1>
        <p class="text-muted text-sm">Sign in to the mail gateway console</p>
      </div>

      <UCard>
        <form class="space-y-4" @submit.prevent="submit">
          <UInput
            v-model="email"
            type="email"
            placeholder="Email"
            icon="i-lucide-mail"
            size="xl"
            class="w-full"
            autocomplete="username"
            required
          />
          <UInput
            v-model="password"
            type="password"
            placeholder="Password"
            icon="i-lucide-lock"
            size="xl"
            class="w-full"
            autocomplete="current-password"
            required
          />
          <UInput
            v-if="mfaRequired"
            v-model="totpCode"
            placeholder="Authenticator code (or recovery code)"
            icon="i-lucide-key-round"
            size="xl"
            class="w-full"
            autocomplete="one-time-code"
          />
          <UButton
            type="submit"
            block
            size="xl"
            :loading="busy"
            icon="i-lucide-log-in"
          >
            {{ mfaRequired ? 'Complete sign-in' : 'Sign in' }}
          </UButton>
          <p v-if="error" class="text-error text-sm text-center">{{ error }}</p>
        </form>
      </UCard>
    </div>
  </div>
</template>
