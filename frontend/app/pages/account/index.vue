<script setup lang="ts">
// Account (#254): identity, password, and the security screens —
// authenticator (TOTP) with QR enrollment, recovery codes shown once,
// and passkey management, with an honest explanation of when passkeys
// cannot work on this origin.

import { startRegistration } from '@simplewebauthn/browser'
import QRCode from 'qrcode'
import { z } from 'zod'
import {
  createApiTokenApiV1AuthApiTokensPost,
  deletePasskeyApiV1AuthPasskeysCredentialUuidDelete,
  listApiTokensApiV1AuthApiTokensGet,
  listPasskeysApiV1AuthPasskeysGet,
  passkeyRegisterBeginApiV1AuthPasskeysRegisterBeginPost,
  passkeyRegisterFinishApiV1AuthPasskeysRegisterFinishPost,
  regenerateRecoveryCodesApiV1AuthRecoveryCodesPost,
  revokeApiTokenApiV1AuthApiTokensTokenUuidDelete,
  totpDisableApiV1AuthTotpDisablePost,
  totpRegisterApiV1AuthTotpRegisterPost,
  totpVerifyApiV1AuthTotpVerifyPost,
} from '~/lib/client/sdk.gen'

useHead({ title: 'Account — MailGuardian' })

const toast = useToast()
const { user, domains, fetchMe, logout } = useAuth()

// --- profile --------------------------------------------------------------
const name = ref('')
watchEffect(() => {
  if (user.value) name.value = user.value.name || ''
})
const savingProfile = ref(false)

async function saveProfile() {
  savingProfile.value = true
  try {
    await apiFetch('/api/v1/auth/me', {
      method: 'PATCH',
      body: { name: name.value || null },
    })
    await fetchMe()
    toast.add({ title: 'Profile saved', color: 'success' })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Save failed', color: 'error' })
  } finally {
    savingProfile.value = false
  }
}

// --- quarantine digest (#269) ----------------------------------------------
const digestFrequency = ref('inherit')
const digestMetadata = ref('full')
watchEffect(() => {
  if (user.value) {
    digestFrequency.value = user.value.digest_frequency ?? 'inherit'
    digestMetadata.value = user.value.digest_metadata_level ?? 'full'
  }
})
const savingDigest = ref(false)

async function saveDigest() {
  savingDigest.value = true
  try {
    await apiFetch('/api/v1/auth/me', {
      method: 'PATCH',
      body: {
        digest_frequency: digestFrequency.value === 'inherit' ? null : digestFrequency.value,
        digest_metadata_level: digestMetadata.value,
      },
    })
    await fetchMe()
    toast.add({ title: 'Digest settings saved', color: 'success' })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Save failed', color: 'error' })
  } finally {
    savingDigest.value = false
  }
}

const testingDigest = ref(false)

async function testDigest() {
  testingDigest.value = true
  try {
    const result = await apiFetch<{ recipient: string, held: number }>(
      '/api/v1/notifications/digest/test',
      { method: 'POST' },
    )
    toast.add({
      title: `Test digest queued — ${result.held} held message${result.held === 1 ? '' : 's'}`,
      color: 'success',
    })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: { message?: string } | string } })?.data?.detail
    const message = typeof detail === 'string' ? detail : detail?.message
    toast.add({ title: message || 'Test digest failed', color: 'error' })
  } finally {
    testingDigest.value = false
  }
}

// --- password --------------------------------------------------------------
const passwords = reactive({ current: '', next: '' })
const savingPassword = ref(false)

const PasswordChangeSchema = z.object({
  current: z.string().min(1, 'Enter your current password.'),
  next: z.string().min(8, 'Use at least 8 characters.'),
})
const passwordForm = ref<FormApi | null>(null)

async function changePassword() {
  savingPassword.value = true
  try {
    await apiFetch('/api/v1/auth/me', {
      method: 'PATCH',
      body: { current_password: passwords.current, new_password: passwords.next },
    })
    passwords.current = ''
    passwords.next = ''
    toast.add({ title: 'Password changed', color: 'success' })
  } catch (error: unknown) {
    const { fields, message } = apiFormErrors(error, 'Change failed')
    if (fields.length) passwordForm.value?.setErrors(fields)
    else toast.add({ title: message ?? 'Change failed', color: 'error' })
  } finally {
    savingPassword.value = false
  }
}

// --- TOTP ------------------------------------------------------------------
const totpEnrolling = ref(false)
const totpSecret = ref('')
const totpUri = ref('')
const totpQr = ref('')
const totpDigits = ref<(number | undefined)[]>([])
const totpCode = computed(() => totpDigits.value.map(d => d ?? '').join(''))
const totpVerifying = ref(false)

// Recovery codes from the enrollment or a regeneration — shown once.
const recoveryOpen = ref(false)
const recoveryCodes = ref<string[]>([])
const recoveryReason = ref<'totp' | 'regenerate'>('totp')

async function startTotpEnrollment() {
  totpEnrolling.value = true
  totpSecret.value = ''
  totpQr.value = ''
  totpDigits.value = []
  try {
    const result = await totpRegisterApiV1AuthTotpRegisterPost()
    if (result.error || !result.data) throw result.error
    totpSecret.value = result.data.secret
    totpUri.value = result.data.otpauth_uri
    totpQr.value = await QRCode.toDataURL(result.data.otpauth_uri, {
      margin: 1,
      width: 220,
    })
  } catch {
    toast.add({ title: 'Could not start the enrollment', color: 'error' })
    totpEnrolling.value = false
  }
}

async function confirmTotp() {
  if (totpCode.value.length !== 6) return
  totpVerifying.value = true
  try {
    const result = await totpVerifyApiV1AuthTotpVerifyPost({
      body: { code: totpCode.value },
    })
    if (result.error || !result.data) throw result.error
    await fetchMe()
    totpEnrolling.value = false
    recoveryCodes.value = result.data.codes
    recoveryReason.value = 'totp'
    recoveryOpen.value = true
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'That code did not verify', color: 'error' })
  } finally {
    totpVerifying.value = false
  }
}

const totpDisabling = ref(false)
const disableDigits = ref<(number | undefined)[]>([])
const disableCode = computed(() => disableDigits.value.map(d => d ?? '').join(''))

async function disableTotp() {
  if (disableCode.value.length !== 6) return
  totpDisabling.value = true
  try {
    const result = await totpDisableApiV1AuthTotpDisablePost({
      body: { code: disableCode.value },
    })
    if (result.error) throw result.error
    await fetchMe()
    disableDigits.value = []
    toast.add({ title: 'Authenticator removed', color: 'success' })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'That code did not verify', color: 'error' })
  } finally {
    totpDisabling.value = false
  }
}

// --- recovery codes --------------------------------------------------------
const regenPassword = ref('')
const regenerating = ref(false)

async function regenerateCodes() {
  regenerating.value = true
  try {
    const result = await regenerateRecoveryCodesApiV1AuthRecoveryCodesPost({
      body: { password: regenPassword.value },
    })
    if (result.error || !result.data) throw result.error
    regenPassword.value = ''
    recoveryCodes.value = result.data.codes
    recoveryReason.value = 'regenerate'
    recoveryOpen.value = true
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Wrong password', color: 'error' })
  } finally {
    regenerating.value = false
  }
}

function codesSaved() {
  recoveryOpen.value = false
  recoveryCodes.value = []
  toast.add({ title: 'Codes saved', color: 'success' })
}

// --- passkeys --------------------------------------------------------------
interface PasskeyRow {
  uuid: string
  label: string | null
  created_at: string
  last_used_at: string | null
}

const passkeys = ref<PasskeyRow[]>([])

async function loadPasskeys() {
  const result = await listPasskeysApiV1AuthPasskeysGet()
  if (!result.error && result.data) passkeys.value = result.data as PasskeyRow[]
}

onMounted(loadPasskeys)

// Passkeys need a secure context and a hostname the Relying Party
// matches: no plain HTTP (except localhost), and no raw IP addresses.
const passkeysBlocked = computed(() => {
  if (!import.meta.client) return false
  const host = window.location.hostname
  const isIp = /^\d+\.\d+\.\d+\.\d+$/.test(host) || host.includes(':')
  return !window.isSecureContext || isIp
})

const passkeyLabel = ref('')
const passkeyBusy = ref(false)

async function addPasskey() {
  passkeyBusy.value = true
  try {
    const begin = await passkeyRegisterBeginApiV1AuthPasskeysRegisterBeginPost()
    if (begin.error || !begin.data) throw begin.error
    const credential = await startRegistration({
      optionsJSON: begin.data as Parameters<typeof startRegistration>[0]['optionsJSON'],
    })
    const finish = await passkeyRegisterFinishApiV1AuthPasskeysRegisterFinishPost({
      // The backend stores the ceremony result as free-form JSON.
      body: { credential: credential as unknown as { [key: string]: unknown }, label: passkeyLabel.value || null },
    })
    if (finish.error) throw finish.error
    passkeyLabel.value = ''
    await loadPasskeys()
    toast.add({ title: 'Passkey added', color: 'success' })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Passkey registration failed', color: 'error' })
  } finally {
    passkeyBusy.value = false
  }
}

const removeTarget = ref<PasskeyRow | null>(null)
const removingPasskey = ref(false)

async function removePasskey() {
  if (!removeTarget.value) return
  removingPasskey.value = true
  try {
    await deletePasskeyApiV1AuthPasskeysCredentialUuidDelete({
      path: { credential_uuid: removeTarget.value.uuid },
    })
    removeTarget.value = null
    await loadPasskeys()
    toast.add({ title: 'Passkey removed', color: 'success' })
  } catch {
    toast.add({ title: 'Remove failed', color: 'error' })
  } finally {
    removingPasskey.value = false
  }
}

// --- API tokens ------------------------------------------------------------
interface ApiTokenRow {
  uuid: string
  name: string
  created_at: string
  last_used_at: string | null
}

const apiTokens = ref<ApiTokenRow[]>([])
const createdToken = ref<{ name: string; token: string } | null>(null)
const tokenName = ref('')
const tokenBusy = ref(false)

async function loadApiTokens() {
  const result = await listApiTokensApiV1AuthApiTokensGet()
  if (!result.error && result.data) apiTokens.value = result.data as ApiTokenRow[]
}

onMounted(loadApiTokens)

async function addApiToken() {
  const name = tokenName.value.trim()
  if (!name) return
  tokenBusy.value = true
  try {
    const result = await createApiTokenApiV1AuthApiTokensPost({ body: { name } })
    if (result.error || !result.data) throw result.error
    createdToken.value = { name: result.data.name, token: result.data.token }
    tokenName.value = ''
    await loadApiTokens()
    toast.add({ title: 'API token created', color: 'success' })
  } catch (error: unknown) {
    const { message } = apiFormErrors(error, 'Create token failed')
    toast.add({ title: message || 'Create token failed', color: 'error' })
  } finally {
    tokenBusy.value = false
  }
}

const removeTokenTarget = ref<ApiTokenRow | null>(null)
const removingToken = ref(false)

async function removeApiToken() {
  if (!removeTokenTarget.value) return
  removingToken.value = true
  try {
    const result = await revokeApiTokenApiV1AuthApiTokensTokenUuidDelete({
      path: { token_uuid: removeTokenTarget.value.uuid },
    })
    if (result.error) throw result.error
    removeTokenTarget.value = null
    await loadApiTokens()
    toast.add({ title: 'API token revoked', color: 'success' })
  } catch (error: unknown) {
    const { message } = apiFormErrors(error, 'Revoke failed')
    toast.add({ title: message || 'Revoke failed', color: 'error' })
  } finally {
    removingToken.value = false
  }
}

function fmtDate(value: string | null) {
  return value ? new Date(value).toLocaleString() : '—'
}
</script>

<template>
  <div v-if="user" class="space-y-6">
    <h1 class="text-xl font-bold">Account</h1>

    <div class="grid gap-4 lg:grid-cols-2">
      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Profile</span>
        </template>
        <div class="space-y-4">
          <UFormField label="Email">
            <UInput :model-value="user.email" disabled class="w-full" icon="i-lucide-mail" />
          </UFormField>
          <UFormField label="Name" hint="Shown on audit entries">
            <UInput v-model="name" placeholder="Your name" class="w-full" />
          </UFormField>
          <UButton :loading="savingProfile" icon="i-lucide-save" @click="saveProfile">
            Save profile
          </UButton>
        </div>
      </UCard>

      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Quarantine digest</span>
        </template>
        <div class="space-y-4">
          <UFormField label="Frequency" hint="How often your held mail is mailed to you">
            <USelect
              v-model="digestFrequency"
              :items="[
                { label: 'Inherit the default', value: 'inherit' },
                { label: 'Daily', value: 'daily' },
                { label: 'Weekly', value: 'weekly' },
                { label: 'Off', value: 'off' },
              ]"
              class="w-full"
            />
          </UFormField>
          <UFormField label="Detail level" hint="How much of each message the digest shows">
            <USelect
              v-model="digestMetadata"
              :items="[
                { label: 'Full — sender and subject', value: 'full' },
                { label: 'Senders only', value: 'sender' },
                { label: 'Counts only', value: 'counts' },
              ]"
              class="w-full"
            />
          </UFormField>
          <div class="flex flex-wrap gap-2">
            <UButton :loading="savingDigest" icon="i-lucide-save" @click="saveDigest">
              Save digest settings
            </UButton>
            <UButton
              :loading="testingDigest"
              variant="outline"
              color="neutral"
              icon="i-lucide-send"
              @click="testDigest"
            >
              Send test digest
            </UButton>
          </div>
          <p class="text-xs text-muted">
            The digest sends only when an administrator has enabled it, and only when
            something new was held. Links open the console — releasing a message always
            asks you to sign in and confirm.
          </p>
        </div>
      </UCard>

      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Password</span>
        </template>
        <UForm
          ref="passwordForm"
          :schema="PasswordChangeSchema"
          :state="passwords"
          class="space-y-4"
          @submit="changePassword"
        >
          <UFormField name="current" label="Current password">
            <UInput
              v-model="passwords.current"
              type="password"
              class="w-full"
              autocomplete="current-password"
            />
          </UFormField>
          <UFormField name="next" label="New password" hint="At least 8 characters">
            <UInput
              v-model="passwords.next"
              type="password"
              class="w-full"
              autocomplete="new-password"
            />
          </UFormField>
          <UButton type="submit" :loading="savingPassword" icon="i-lucide-key-round">
            Change password
          </UButton>
        </UForm>
      </UCard>
    </div>

    <!-- Security: authenticator -->
    <UCard>
      <template #header>
        <div class="flex items-center justify-between gap-2">
          <span class="font-semibold text-sm">Two-factor authentication</span>
          <UBadge
            :color="user.totp_enabled ? 'success' : 'neutral'"
            variant="subtle"
            :icon="user.totp_enabled ? 'i-lucide-shield-check' : 'i-lucide-shield-off'"
          >
            {{ user.totp_enabled ? 'authenticator on' : 'off' }}
          </UBadge>
        </div>
      </template>

      <div v-if="!user.totp_enabled" class="space-y-4">
        <p class="text-sm text-muted">
          Sign-ins ask for a six-digit code from an authenticator app after the
          password. Recovery codes are issued once when you enable it.
        </p>
        <template v-if="!totpEnrolling">
          <UButton icon="i-lucide-smartphone" @click="startTotpEnrollment">
            Add an authenticator
          </UButton>
        </template>
        <template v-else>
          <div class="flex flex-col sm:flex-row gap-6 items-start">
            <img v-if="totpQr" :src="totpQr" alt="Authenticator QR code" class="rounded-lg border border-default">
            <div class="space-y-3 min-w-0">
              <p class="text-sm text-muted">Scan the code, or enter this secret by hand:</p>
              <code class="block rounded-md border border-default bg-muted/25 px-2 py-1.5 text-sm break-all select-all">{{ totpSecret }}</code>
              <UFormField label="Enter the six-digit code">
                <UPinInput
                  v-model="totpDigits"
                  :length="6"
                  type="number"
                  size="xl"
                  otp
                  autocomplete="one-time-code"
                />
              </UFormField>
              <div class="flex gap-2">
                <UButton
                  :loading="totpVerifying"
                  :disabled="totpCode.length !== 6"
                  icon="i-lucide-check"
                  @click="confirmTotp"
                >
                  Verify and enable
                </UButton>
                <UButton variant="ghost" color="neutral" @click="totpEnrolling = false">
                  Cancel
                </UButton>
              </div>
            </div>
          </div>
        </template>
      </div>

      <div v-else class="space-y-4">
        <p class="text-sm text-muted">
          A code from your authenticator completes each sign-in.
        </p>
        <UFormField label="Confirm a code to remove the authenticator">
          <div class="flex flex-wrap items-center gap-2">
            <UPinInput v-model="disableDigits" :length="6" type="number" size="xl" otp />
            <UButton
              color="error"
              variant="soft"
              icon="i-lucide-trash-2"
              :loading="totpDisabling"
              :disabled="disableCode.length !== 6"
              @click="disableTotp"
            >
              Remove
            </UButton>
          </div>
        </UFormField>
      </div>
    </UCard>

    <!-- Security: recovery codes -->
    <UCard>
      <template #header>
        <span class="font-semibold text-sm">Recovery codes</span>
      </template>
      <div v-if="user.totp_enabled" class="space-y-4">
        <p class="text-sm text-muted">
          Each code completes one sign-in when the authenticator is unavailable.
          Regenerating replaces every existing code — they are shown only once.
        </p>
        <div class="flex flex-wrap items-end gap-2">
          <UFormField label="Confirm your password">
            <UInput
              v-model="regenPassword"
              type="password"
              class="w-56"
              autocomplete="current-password"
            />
          </UFormField>
          <UButton
            variant="outline"
            color="neutral"
            icon="i-lucide-rotate-ccw"
            :loading="regenerating"
            :disabled="!regenPassword"
            @click="regenerateCodes"
          >
            Regenerate codes
          </UButton>
        </div>
      </div>
      <p v-else class="text-sm text-muted">
        Recovery codes are issued when you enable two-factor authentication.
      </p>
    </UCard>

    <!-- Security: passkeys -->
    <UCard>
      <template #header>
        <span class="font-semibold text-sm">Passkeys</span>
      </template>

      <UAlert
        v-if="passkeysBlocked"
        icon="i-lucide-info"
        color="info"
        variant="subtle"
        title="Passkeys cannot be used on this address"
        description="Passkeys require a secure context and a hostname the server knows: use HTTPS with a real domain name (localhost works for development). A raw IP address or plain HTTP cannot store credentials."
      />

      <template v-else>
        <div v-if="passkeys.length" class="divide-y divide-default mb-4">
          <div v-for="passkey in passkeys" :key="passkey.uuid" class="flex items-center justify-between gap-3 py-2">
            <div class="min-w-0">
              <p class="text-sm truncate">{{ passkey.label || 'Unnamed passkey' }}</p>
              <p class="text-xs text-muted">
                added {{ fmtDate(passkey.created_at) }}
                · last used {{ fmtDate(passkey.last_used_at) }}
              </p>
            </div>
            <UButton
              variant="ghost"
              color="error"
              icon="i-lucide-trash-2"
              :aria-label="`Remove passkey ${passkey.label || passkey.uuid}`"
              @click="removeTarget = passkey"
            />
          </div>
        </div>
        <p v-else class="text-sm text-muted mb-4">
          No passkeys yet. A passkey signs you in without the password —
          the browser or platform confirms it with a fingerprint, face or PIN.
        </p>
        <div class="flex flex-wrap items-end gap-2">
          <UFormField label="Name this device (optional)">
            <UInput v-model="passkeyLabel" placeholder="e.g. YubiKey 5, Laptop" class="w-56" />
          </UFormField>
          <UButton icon="i-lucide-fingerprint" :loading="passkeyBusy" @click="addPasskey">
            Add a passkey
          </UButton>
        </div>
      </template>
    </UCard>

    <!-- API tokens -->
    <UCard>
      <template #header>
        <span class="font-semibold text-sm">API tokens</span>
      </template>
      <p class="text-sm text-muted mb-4">
        Long-lived bearer tokens for the <code>mgctl</code> CLI and automation.
        They act as you and stay valid until revoked — keep them secret.
      </p>

      <div
        v-if="createdToken"
        class="rounded-lg border border-default bg-muted/25 p-3 mb-4 space-y-2"
      >
        <p class="text-sm font-medium">
          Token “{{ createdToken.name }}” created — copy it now, it will not be
          shown again.
        </p>
        <code class="block rounded-md border border-default bg-default px-2 py-1.5 text-sm break-all select-all">{{ createdToken.token }}</code>
        <UButton
          size="xs"
          variant="ghost"
          color="neutral"
          icon="i-lucide-x"
          @click="createdToken = null"
        >
          Dismiss
        </UButton>
      </div>

      <div v-if="apiTokens.length" class="divide-y divide-default mb-4">
        <div
          v-for="token in apiTokens"
          :key="token.uuid"
          class="flex items-center justify-between gap-3 py-2"
        >
          <div class="min-w-0">
            <p class="text-sm truncate">{{ token.name }}</p>
            <p class="text-xs text-muted">
              created {{ fmtDate(token.created_at) }}
              · last used {{ fmtDate(token.last_used_at) }}
            </p>
          </div>
          <UButton
            variant="ghost"
            color="error"
            icon="i-lucide-trash-2"
            :aria-label="`Revoke API token ${token.name}`"
            @click="removeTokenTarget = token"
          />
        </div>
      </div>
      <p v-else class="text-sm text-muted mb-4">No API tokens yet.</p>

      <div class="flex flex-wrap items-end gap-2">
        <UFormField label="Token name">
          <UInput
            v-model="tokenName"
            placeholder="e.g. laptop, ci"
            maxlength="100"
            class="w-56"
            @keyup.enter="addApiToken"
          />
        </UFormField>
        <UButton
          icon="i-lucide-key-round"
          :loading="tokenBusy"
          :disabled="!tokenName.trim()"
          @click="addApiToken"
        >
          Create token
        </UButton>
      </div>
    </UCard>

    <!-- Domains -->
    <UCard>
      <template #header>
        <span class="font-semibold text-sm">Domains</span>
      </template>
      <div v-if="domains.length" class="divide-y divide-default">
        <div v-for="domain in domains" :key="domain.uuid" class="flex items-center justify-between gap-3 py-2">
          <span class="truncate">{{ domain.domain_name }}</span>
          <UBadge v-if="domain.is_admin" color="primary" variant="subtle" icon="i-lucide-shield-check">
            domain administrator
          </UBadge>
        </div>
      </div>
      <p v-else class="text-sm text-muted py-2">
        You are not a member of any mail domain yet.
      </p>
    </UCard>

    <div class="flex justify-end">
      <UButton color="error" variant="soft" icon="i-lucide-log-out" @click="logout">
        Sign out
      </UButton>
    </div>

    <RecoveryCodesModal
      v-model:open="recoveryOpen"
      :codes="recoveryCodes"
      :reason="recoveryReason"
      @saved="codesSaved"
    />

    <ConfirmAction
      :open="removeTarget !== null"
      :title="`Remove passkey “${removeTarget?.label || 'Unnamed passkey'}”?`"
      description="You will not be able to sign in with it again."
      confirm-label="Remove passkey"
      confirm-icon="i-lucide-trash-2"
      :loading="removingPasskey"
      @update:open="value => !value && (removeTarget = null)"
      @confirm="removePasskey"
    />

    <ConfirmAction
      :open="removeTokenTarget !== null"
      :title="`Revoke API token “${removeTokenTarget?.name}”?`"
      description="Anything using this token stops authenticating immediately."
      confirm-label="Revoke token"
      confirm-icon="i-lucide-trash-2"
      :loading="removingToken"
      @update:open="value => !value && (removeTokenTarget = null)"
      @confirm="removeApiToken"
    />
  </div>

  <div v-else class="p-8 text-center text-muted">
    <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
  </div>
</template>
