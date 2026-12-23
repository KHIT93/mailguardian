<script setup lang="ts">
import type { AuthUser } from '~/composables/useAuth'

definePageMeta({ layout: 'blank' })
useHead({ title: 'Sign in — MailGuardian' })

const route = useRoute()
const { login } = useAuth()
const email = ref('')
const password = ref('')
const totpDigits = ref<(number | undefined)[]>([])
const useRecovery = ref(false)
const recoveryCode = ref('')
const mfaRequired = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)

const totpCode = computed(() => totpDigits.value.map(d => d ?? '').join(''))

// Sign-in returns the operator to where they were heading; without a
// remembered target, admins start at the Overview, everyone else at
// their mail.
function afterLoginTarget(user: AuthUser | undefined, fallback: string) {
  return user?.is_admin ? '/dashboard' : fallback
}

async function submit() {
  busy.value = true
  error.value = null
  const result = await login(
    email.value,
    password.value,
    !useRecovery.value ? totpCode.value || undefined : undefined,
    useRecovery.value ? recoveryCode.value || undefined : undefined,
  )
  busy.value = false
  if (result.ok) {
    const redirect = route.query.redirect as string | undefined
    const target = redirect && redirect.startsWith('/')
      ? redirect
      : afterLoginTarget(result.user, '/messages')
    await navigateTo(target, { replace: true })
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
          <template v-if="mfaRequired">
            <template v-if="!useRecovery">
              <UFormField label="Authenticator code" hint="Lost access? Use a recovery code">
                <UPinInput
                  v-model="totpDigits"
                  :length="6"
                  type="number"
                  size="xl"
                  class="w-full"
                  otp
                  autocomplete="one-time-code"
                />
              </UFormField>
              <UButton
                variant="ghost"
                color="neutral"
                size="sm"
                icon="i-lucide-key-round"
                block
                type="button"
                @click="useRecovery = true"
              >
                Use a recovery code instead
              </UButton>
            </template>
            <template v-else>
              <UFormField label="Recovery code">
                <UInput
                  v-model="recoveryCode"
                  placeholder="xxxx-xxxx"
                  icon="i-lucide-key-round"
                  size="xl"
                  class="w-full"
                  autocomplete="one-time-code"
                />
              </UFormField>
              <UButton
                variant="ghost"
                color="neutral"
                size="sm"
                icon="i-lucide-rotate-ccw"
                block
                type="button"
                @click="useRecovery = false"
              >
                Back to the authenticator code
              </UButton>
            </template>
          </template>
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
