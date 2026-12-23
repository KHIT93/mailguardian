<script setup lang="ts">
// Sign-in (#254): password then TOTP (UPinInput, number pad, autofill),
// recovery-code fallback, passkey sign-in — and a first-run screen that
// creates the initial administrator when the console is still empty.
// Failures never reveal whether an account exists.

import { startAuthentication } from '@simplewebauthn/browser'
import {
  bootstrapApiV1AuthBootstrapPost,
  firstRunApiV1AuthFirstRunGet,
  loginApiV1AuthLoginPost,
  passkeyLoginBeginApiV1AuthPasskeysLoginBeginPost,
  passkeyLoginFinishApiV1AuthPasskeysLoginFinishPost,
} from '~/lib/client/sdk.gen'

definePageMeta({ layout: 'blank' })
useHead({ title: 'Sign in — MailGuardian' })

const route = useRoute()
const toast = useToast()

// --- first-run detection ---------------------------------------------------
const { data: firstRun } = await useAsyncData<{ needs_bootstrap: boolean } | null>(
  'first-run-check',
  async () => {
    const result = await firstRunApiV1AuthFirstRunGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)
const needsBootstrap = computed(() => !!firstRun.value?.needs_bootstrap)

// --- the first-run "create admin" screen ----------------------------------
const adminEmail = ref('')
const adminName = ref('')
const adminPassword = ref('')
const adminConfirm = ref('')
const bootstrapping = ref(false)
const bootstrapError = ref<string | null>(null)

async function createAdmin() {
  if (adminPassword.value !== adminConfirm.value) {
    bootstrapError.value = 'The passwords do not match'
    return
  }
  bootstrapping.value = true
  bootstrapError.value = null
  try {
    const result = await bootstrapApiV1AuthBootstrapPost({
      body: {
        email: adminEmail.value,
        password: adminPassword.value,
        ...(adminName.value ? { name: adminName.value } : {}),
      },
    })
    if (result.error || !result.data) throw result.error
    useCookie<string | null>('mg_token').value = result.data.token
    toast.add({ title: 'Welcome to MailGuardian', color: 'success' })
    await navigateTo('/dashboard', { replace: true })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    bootstrapError.value = detail || 'Could not create the administrator'
  } finally {
    bootstrapping.value = false
  }
}

// --- password sign-in ------------------------------------------------------
const email = ref('')
const password = ref('')
const totpDigits = ref<(number | undefined)[]>([])
const totpCode = computed(() => totpDigits.value.map(d => d ?? '').join(''))
const useRecovery = ref(false)
const recoveryCode = ref('')
const mfaRequired = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)

async function submit() {
  busy.value = true
  error.value = null
  try {
    const result = await loginApiV1AuthLoginPost({
      body: {
        email: email.value,
        password: password.value,
        ...(!useRecovery.value && totpCode.value ? { totp_code: totpCode.value } : {}),
        ...(useRecovery.value && recoveryCode.value
          ? { recovery_code: recoveryCode.value }
          : {}),
      },
    })
    if (result.error) {
      const detail = (result.error as { detail?: { code?: string, message?: string } })
        ?.detail
      if (detail?.code === 'mfa_required') {
        mfaRequired.value = true
        return
      }
      error.value = detail?.message || 'Invalid email or password'
      return
    }
    await signInAs(result.data)
  } finally {
    busy.value = false
  }
}

// --- passkey sign-in -------------------------------------------------------
const passkeyBusy = ref(false)

async function passkeyLogin() {
  if (!email.value) {
    error.value = 'Enter your email first, then use the passkey button'
    return
  }
  passkeyBusy.value = true
  error.value = null
  try {
    const begin = await passkeyLoginBeginApiV1AuthPasskeysLoginBeginPost({
      body: { email: email.value },
    })
    if (begin.error || !begin.data) throw begin.error
    const credential = await startAuthentication({
      optionsJSON: begin.data as Parameters<typeof startAuthentication>[0]['optionsJSON'],
    })
    const finish = await passkeyLoginFinishApiV1AuthPasskeysLoginFinishPost({
      // The backend stores the ceremony result as free-form JSON.
      body: { credential: credential as unknown as { [key: string]: unknown } },
    })
    if (finish.error || !finish.data) throw finish.error
    await signInAs(finish.data)
  } catch (err: unknown) {
    const detail = (err as { data?: { detail?: string } })?.data?.detail
    // The backend answers identically for unknown accounts and
    // passkey-less ones — nothing here reveals which one failed.
    error.value = detail || 'Passkey sign-in failed'
  } finally {
    passkeyBusy.value = false
  }
}

// --- landing after sign-in -------------------------------------------------
async function signInAs(result: { token: string, user: { is_admin: boolean } }) {
  useCookie<string | null>('mg_token').value = result.token
  const redirect = route.query.redirect as string | undefined
  const target = redirect && redirect.startsWith('/')
    ? redirect
    : result.user.is_admin ? '/dashboard' : '/messages'
  await navigateTo(target, { replace: true })
}
</script>

<template>
  <div class="min-h-screen bg-default text-default flex items-center justify-center p-4">
    <div class="w-full max-w-sm space-y-6">

      <!-- First run: create the initial administrator -->
      <template v-if="needsBootstrap">
        <div class="text-center space-y-2">
          <UIcon name="i-lucide-mail-check" class="size-10 text-primary" />
          <h1 class="text-2xl font-bold">Welcome to MailGuardian</h1>
          <p class="text-muted text-sm">
            Create the first administrator. Everyone else is invited later.
          </p>
        </div>

        <UCard>
          <form class="space-y-4" @submit.prevent="createAdmin">
            <UFormField label="Email">
              <UInput
                v-model="adminEmail"
                type="email"
                icon="i-lucide-mail"
                size="xl"
                class="w-full"
                autocomplete="username"
                required
              />
            </UFormField>
            <UFormField label="Your name (optional)">
              <UInput v-model="adminName" size="xl" class="w-full" autocomplete="name" />
            </UFormField>
            <UFormField label="Password" hint="At least 8 characters">
              <UInput
                v-model="adminPassword"
                type="password"
                icon="i-lucide-lock"
                size="xl"
                class="w-full"
                autocomplete="new-password"
                :minlength="8"
                required
              />
            </UFormField>
            <UFormField label="Confirm password">
              <UInput
                v-model="adminConfirm"
                type="password"
                size="xl"
                class="w-full"
                autocomplete="new-password"
                required
              />
            </UFormField>
            <UButton type="submit" block size="xl" :loading="bootstrapping" icon="i-lucide-user-round-plus">
              Create administrator
            </UButton>
            <p v-if="bootstrapError" class="text-error text-sm text-center">{{ bootstrapError }}</p>
          </form>
        </UCard>
      </template>

      <!-- Sign-in -->
      <template v-else>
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
            <UButton
              block
              size="xl"
              variant="outline"
              color="neutral"
              icon="i-lucide-fingerprint"
              :loading="passkeyBusy"
              @click="passkeyLogin"
            >
              Sign in with a passkey
            </UButton>
            <p v-if="error" class="text-error text-sm text-center">{{ error }}</p>
          </form>
        </UCard>
      </template>
    </div>
  </div>
</template>
