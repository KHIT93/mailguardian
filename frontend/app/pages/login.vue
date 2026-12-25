<script setup lang="ts">
// Sign-in (#254): password then TOTP (UPinInput, number pad, autofill),
// recovery-code fallback, passkey sign-in — and a first-run screen that
// creates the initial administrator when the console is still empty.
// Failures never reveal whether an account exists.
//
// Layout per the phase 2.1 UI review: a two-panel card (brand + form),
// the hostname as subtitle, show/hide password, and the passkey offered
// only where the browser can use one. Validation is declared as zod
// schemas (#259) — UForm speaks Standard Schema natively — and server
// failures arrive through the shared apiFormErrors adapter: 422s inline
// under the offending field, everything else as the alert above.

import type { FormError } from '@nuxt/ui'
import { startAuthentication } from '@simplewebauthn/browser'
import { z } from 'zod'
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
const hostname = useRequestURL().hostname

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

// --- shared UI state --------------------------------------------------------
// One busy flag across every action so buttons disable each other; one
// error line per screen, shown as an alert above the form.
type Action = 'bootstrap' | 'password' | 'code' | 'passkey'
const pending = ref<Action | null>(null)
const error = ref<string | null>(null)
const showPassword = ref(false)
const passkeySupported = ref<boolean | null>(null) // null until checked in the browser

onMounted(() => {
  // WebAuthn needs a secure context and a real hostname — bare IPs and
  // non-HTTPS origins make the browser refuse the ceremony outright.
  const isIpAddress = /^[\d.]+$/.test(hostname) || hostname.includes(':')
  passkeySupported.value = window.isSecureContext && 'PublicKeyCredential' in window && !isIpAddress
})

// --- the first-run "create admin" screen ----------------------------------
const admin = reactive({ email: '', name: '', password: '', confirm: '' })
const BootstrapSchema = z.object({
  email: z.email('Enter your email address.'),
  name: z.string(),
  password: z.string().min(8, 'Use at least 8 characters.'),
  confirm: z.string(),
}).refine(v => v.password === v.confirm, { path: ['confirm'], error: 'The passwords do not match.' })

async function createAdmin() {
  pending.value = 'bootstrap'
  error.value = null
  try {
    const result = await bootstrapApiV1AuthBootstrapPost({
      body: {
        email: admin.email,
        password: admin.password,
        ...(admin.name ? { name: admin.name } : {}),
      },
    })
    if (result.error || !result.data) throw result.error
    useCookie<string | null>('mg_token').value = result.data.token
    toast.add({ title: 'Welcome to MailGuardian', color: 'success' })
    await navigateTo('/dashboard', { replace: true })
  } catch (err: unknown) {
    const { fields, message } = apiFormErrors(err, 'Could not create the administrator')
    error.value = message
    if (fields.length) bootstrapForm.value?.setErrors(fields)
  } finally {
    pending.value = null
  }
}

// --- password sign-in ------------------------------------------------------
// One endpoint for both steps: the first call sends email + password, the
// backend answers `mfa_required`, and the second call resubmits both plus
// the TOTP or recovery code.
const state = reactive({ email: '', password: '' })
const PasswordSchema = z.object({
  email: z.email('Enter your email address.'),
  password: z.string().min(1, 'Enter your password.'),
})
const totpDigits = ref<(number | undefined)[]>([])
const totpCode = computed(() => totpDigits.value.map(d => d ?? '').join(''))
const useRecovery = ref(false)
const recoveryCode = ref('')
const mfaRequired = ref(false)

// The code step validates whichever input it is showing — two schemas
// beat one discriminated union for a two-line switch.
const codeState = computed(() => ({
  code: useRecovery.value ? recoveryCode.value : totpCode.value,
}))
const TotpSchema = z.object({
  code: z.string().regex(/^\d{6}$/, 'Enter the 6-digit code.'),
})
const RecoveryCodeSchema = z.object({
  code: z.string().trim().min(1, 'Enter a recovery code.'),
})
const codeSchema = computed(() => (useRecovery.value ? RecoveryCodeSchema : TotpSchema))

// The forms' exposed API — server-side 422s land inline through these.
type FormApi = { setErrors: (errors: FormError[]) => void }
const bootstrapForm = ref<FormApi | null>(null)
const passwordForm = ref<FormApi | null>(null)
const codeForm = ref<FormApi | null>(null)

async function submit() {
  pending.value = mfaRequired.value ? 'code' : 'password'
  error.value = null
  try {
    const result = await loginApiV1AuthLoginPost({
      body: {
        email: state.email,
        password: state.password,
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
      const { fields, message } = apiFormErrors(result.error, 'Invalid email or password')
      error.value = message
      if (fields.length) (mfaRequired.value ? codeForm.value : passwordForm.value)?.setErrors(fields)
      return
    }
    await signInAs(result.data)
  } finally {
    pending.value = null
  }
}

// --- passkey sign-in -------------------------------------------------------
async function passkeyLogin() {
  if (!state.email) {
    error.value = 'Enter your email first, then use the passkey button'
    return
  }
  pending.value = 'passkey'
  error.value = null
  try {
    const begin = await passkeyLoginBeginApiV1AuthPasskeysLoginBeginPost({
      body: { email: state.email },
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
    // The person dismissed the browser's passkey prompt — not an error.
    const name = (err as { name?: string })?.name
    if (name === 'NotAllowedError' || name === 'AbortError') return
    const { fields, message } = apiFormErrors(err, 'Passkey sign-in failed')
    // The backend answers identically for unknown accounts and
    // passkey-less ones — nothing here reveals which one failed.
    error.value = message
    if (fields.length) passwordForm.value?.setErrors(fields)
  } finally {
    pending.value = null
  }
}

// --- landing after sign-in -------------------------------------------------
async function signInAs(result: { token: string, user: { is_admin: boolean } }) {
  useCookie<string | null>('mg_token').value = result.token
  const redirect = route.query.redirect as string | undefined
  // Only follow paths inside this app — '//' would leave the origin.
  const target = redirect && redirect.startsWith('/') && !redirect.startsWith('//')
    ? redirect
    : result.user.is_admin ? '/dashboard' : '/messages'
  await navigateTo(target, { replace: true })
}

// --- step navigation -------------------------------------------------------
function backToPassword() {
  mfaRequired.value = false
  totpDigits.value = []
  recoveryCode.value = ''
  useRecovery.value = false
  error.value = null
}

function toggleRecovery() {
  useRecovery.value = !useRecovery.value
  totpDigits.value = []
  recoveryCode.value = ''
  error.value = null
}
</script>

<template>
  <div class="flex min-h-dvh flex-col bg-default sm:items-center sm:justify-center sm:gap-5 sm:bg-elevated sm:p-8 sm:dark:bg-default">
    <main class="flex w-full flex-1 flex-col gap-8 bg-default px-6 pt-16 sm:max-w-[920px] sm:flex-none sm:rounded-2xl sm:border sm:border-default sm:p-12 sm:dark:bg-muted md:flex-row md:gap-12">
      <!-- Brand panel -->
      <section class="flex flex-col gap-4 md:flex-1">
        <div class="flex items-center gap-3">
          <UIcon name="i-lucide-mail-check" class="size-8 text-primary" />
          <span class="text-xl font-bold text-highlighted">MailGuardian</span>
        </div>

        <h1 class="mt-4 text-4xl font-bold leading-tight text-highlighted md:text-[2.75rem]">
          {{ needsBootstrap ? 'Welcome' : mfaRequired ? 'Verify it’s you' : 'Sign in' }}
        </h1>
        <p v-if="!needsBootstrap" class="break-all text-lg text-muted">
          to {{ hostname }}
        </p>

        <p v-if="needsBootstrap" class="text-muted md:mt-auto">
          Create the first administrator. Everyone else is invited later.
        </p>
      </section>

      <!-- Form panel -->
      <section class="flex flex-col justify-center gap-5 md:flex-1">
        <UAlert v-if="error" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="error" />

        <!-- First run: create the initial administrator -->
        <UForm
          v-if="needsBootstrap"
          ref="bootstrapForm"
          :schema="BootstrapSchema"
          :state="admin"
          class="flex flex-col gap-5"
          @submit="createAdmin"
          @error="error = null"
        >
          <UFormField name="email" label="Email">
            <UInput v-model="admin.email" type="email" size="xl" class="w-full" autocomplete="username" />
          </UFormField>
          <UFormField name="name" label="Your name (optional)">
            <UInput v-model="admin.name" size="xl" class="w-full" autocomplete="name" />
          </UFormField>
          <UFormField name="password" label="Password" hint="At least 8 characters">
            <UInput v-model="admin.password" type="password" size="xl" class="w-full" autocomplete="new-password" />
          </UFormField>
          <UFormField name="confirm" label="Confirm password">
            <UInput v-model="admin.confirm" type="password" size="xl" class="w-full" autocomplete="new-password" />
          </UFormField>
          <UButton
            type="submit"
            block
            size="xl"
            :loading="pending === 'bootstrap'"
            icon="i-lucide-user-round-plus"
          >
            Create administrator
          </UButton>
        </UForm>

        <!-- Sign-in, password step -->
        <UForm
          v-else-if="!mfaRequired"
          key="password"
          ref="passwordForm"
          :state="state"
          :schema="PasswordSchema"
          class="flex flex-col gap-5"
          @submit="submit"
          @error="error = null"
        >
          <UFormField name="email" label="Email">
            <UInput v-model="state.email" type="email" size="xl" class="w-full" autocomplete="username" autofocus />
          </UFormField>

          <UFormField name="password" label="Password">
            <UInput
              v-model="state.password"
              :type="showPassword ? 'text' : 'password'"
              size="xl"
              class="w-full"
              autocomplete="current-password"
            >
              <template #trailing>
                <UButton
                  variant="link"
                  size="sm"
                  color="neutral"
                  :icon="showPassword ? 'i-lucide-eye-off' : 'i-lucide-eye'"
                  :aria-label="showPassword ? 'Hide password' : 'Show password'"
                  @click="showPassword = !showPassword"
                />
              </template>
            </UInput>
          </UFormField>

          <div class="mt-3 flex flex-col-reverse gap-3 sm:flex-row sm:items-center sm:justify-between">
            <UButton
              v-if="passkeySupported"
              variant="ghost"
              size="xl"
              icon="i-lucide-fingerprint"
              class="justify-center ring ring-accented sm:-ml-3 sm:ring-0"
              :loading="pending === 'passkey'"
              :disabled="!!pending"
              @click="passkeyLogin"
            >
              Use a passkey
            </UButton>
            <p v-else-if="passkeySupported === false" class="text-sm text-muted">
              Passkeys need HTTPS and a hostname.
            </p>
            <span v-else />

            <UButton type="submit" size="xl" icon="i-lucide-log-in" class="justify-center sm:px-8" :loading="pending === 'password'" :disabled="!!pending">
              Sign in
            </UButton>
          </div>
        </UForm>

        <!-- Sign-in, code step -->
        <UForm
          v-else
          key="code"
          ref="codeForm"
          :state="codeState"
          :schema="codeSchema"
          class="flex flex-col gap-5"
          @submit="submit"
          @error="error = null"
        >
          <UFormField v-if="!useRecovery" name="code" label="Code from your authenticator app">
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
          <UFormField v-else name="code" label="Recovery code">
            <UInput
              v-model="recoveryCode"
              placeholder="xxxx-xxxx"
              size="xl"
              class="w-full"
              autocomplete="off"
              autofocus
            />
          </UFormField>

          <UButton type="submit" size="xl" block icon="i-lucide-log-in" :loading="pending === 'code'" :disabled="!!pending">
            Verify
          </UButton>

          <div class="flex flex-wrap justify-between gap-2">
            <UButton variant="link" color="neutral" class="px-0" @click="backToPassword">
              Back
            </UButton>
            <UButton variant="link" class="px-0" @click="toggleRecovery">
              {{ useRecovery ? 'Use your authenticator app' : 'Use a recovery code' }}
            </UButton>
          </div>
        </UForm>
      </section>
    </main>

    <p class="px-6 pt-6 pb-8 text-sm text-muted sm:w-full sm:max-w-[920px] sm:p-0">
      Trouble signing in? Contact your mail administrator.
    </p>
  </div>
</template>
