<script setup lang="ts">
// First-run setup wizard (#241): create the first administrator (with
// the installer's one-time token when configured), register the first
// mail domain, confirm safe defaults, done. Lives outside the console
// shell — there is no session yet on a fresh install.

import { z } from 'zod'
import type { SetupDefaults, SetupStatus } from '~/lib/client/types.gen'
import {
  bootstrapApiV1AuthBootstrapPost,
  completeSetupApiV1SetupCompletePost,
  createDomainApiV1DomainsPost,
  setupStatusApiV1SetupStatusGet,
} from '~/lib/client/sdk.gen'

definePageMeta({ layout: 'blank' })
useHead({ title: 'Setup — MailGuardian' })

const toast = useToast()
const auth = useAuth()
const token = auth.token
const hostname = useRequestURL().hostname

const { data: status, pending, refresh } = await useAsyncData<SetupStatus | null>(
  'setup-status',
  async () => {
    const result = await setupStatusApiV1SetupStatusGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)
const loading = computed(() => pending.value || !status.value)

type Step = 'account' | 'signin' | 'domain' | 'defaults' | 'done'
const step = ref<Step>('account')
const error = ref<string | null>(null)
const pendingAction = ref<'account' | 'domain' | 'defaults' | null>(null)

watch(status, (current) => {
  if (!current) return
  if (current.setup_completed) {
    step.value = 'done'
  } else if (current.needs_bootstrap) {
    step.value = 'account'
  } else if (token.value) {
    // A headless `mgctl create-admin` session can finish the remaining
    // wizard steps (first domain + safe defaults) in the console.
    step.value = 'domain'
  } else {
    // An administrator exists from `mgctl create-admin`; they sign in
    // first and the sign-in redirect brings them back here.
    step.value = 'signin'
  }
}, { immediate: true })

const stepNumber = computed(() => {
  if (step.value === 'account') return 1
  if (step.value === 'domain') return 2
  return 3
})
const stepLabels = ['Administrator', 'First domain', 'Safe defaults']

// --- step 1: administrator -------------------------------------------------
const admin = reactive({
  bootstrap_token: '',
  email: '',
  name: '',
  password: '',
  confirm: '',
})
const accountSchema = computed(() => {
  const shape = {
    email: z.email('Enter your email address.'),
    name: z.string(),
    password: z.string().min(8, 'Use at least 8 characters.'),
    confirm: z.string(),
    ...(status.value?.requires_bootstrap_token
      ? { bootstrap_token: z.string().trim().min(1, 'Enter the setup token.') }
      : {}),
  }
  return z.object(shape).refine(v => v.password === v.confirm, {
    path: ['confirm'],
    error: 'The passwords do not match.',
  })
})
const accountForm = ref<FormApi | null>(null)

async function createAdmin() {
  pendingAction.value = 'account'
  error.value = null
  try {
    const result = await bootstrapApiV1AuthBootstrapPost({
      body: {
        email: admin.email,
        password: admin.password,
        ...(admin.name ? { name: admin.name } : {}),
        ...(status.value?.requires_bootstrap_token
          ? { bootstrap_token: admin.bootstrap_token.trim() }
          : {}),
      },
    })
    if (result.error || !result.data) throw result.error
    auth.token.value = result.data.token
    auth.user.value = result.data.user
    toast.add({ title: 'Administrator created', color: 'success' })
    step.value = 'domain'
  } catch (err: unknown) {
    const { fields, message } = apiFormErrors(err, 'Could not create the administrator')
    error.value = message
    if (fields.length) accountForm.value?.setErrors(fields)
  } finally {
    pendingAction.value = null
  }
}

// --- step 2: first domain --------------------------------------------------
const domain = reactive({ name: '' })
const domainSchema = z.object({ name: domainNameRule })
const domainForm = ref<FormApi | null>(null)

async function createFirstDomain() {
  pendingAction.value = 'domain'
  error.value = null
  try {
    const result = await createDomainApiV1DomainsPost({
      body: {
        name: domain.name,
        outbound_enabled: status.value?.defaults.outbound_enabled ?? false,
        allowed_outbound_ips: [],
      },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Domain added', color: 'success' })
    step.value = 'defaults'
  } catch (err: unknown) {
    const { fields, message } = apiFormErrors(err, 'Could not add the domain')
    error.value = message
    if (fields.length) domainForm.value?.setErrors(fields)
  } finally {
    pendingAction.value = null
  }
}

function skipDomain() {
  error.value = null
  step.value = 'defaults'
}

// --- step 3: safe defaults -------------------------------------------------
const defaults = reactive<SetupDefaults>({
  signals_enabled: true,
  geoip_enabled: false,
  outbound_enabled: false,
})

watch(status, (current) => {
  if (current?.defaults) Object.assign(defaults, current.defaults)
}, { immediate: true })

const defaultRows = computed(() => [
  {
    key: 'signals_enabled',
    label: 'Signal Engine',
    icon: 'i-lucide-activity',
    on: defaults.signals_enabled,
    description:
      'Local behavioral signals add quarantine weight on top of Rspamd’s verdict — they never deliver or reject on their own.',
  },
  {
    key: 'geoip_enabled',
    label: 'GeoIP enrichment',
    icon: 'i-lucide-globe-2',
    on: defaults.geoip_enabled,
    description:
      'Sender geography is off until you add a free MaxMind license key and the local GeoLite2 database.',
  },
  {
    key: 'outbound_enabled',
    label: 'Outbound mail',
    icon: 'i-lucide-send',
    on: defaults.outbound_enabled,
    description:
      'Outbound processing stays off for new domains until you configure relay IPs and allow it.',
  },
])

async function finishSetup() {
  pendingAction.value = 'defaults'
  error.value = null
  try {
    const result = await completeSetupApiV1SetupCompletePost({
      body: {
        defaults: {
          signals_enabled: defaults.signals_enabled,
          geoip_enabled: defaults.geoip_enabled,
          outbound_enabled: defaults.outbound_enabled,
        },
      },
    })
    if (result.error || !result.data) throw result.error
    await refresh()
    step.value = 'done'
    toast.add({ title: 'Setup complete', color: 'success' })
  } catch (err: unknown) {
    const { message } = apiFormErrors(err, 'Could not save the setup defaults')
    error.value = message
  } finally {
    pendingAction.value = null
  }
}

async function enterConsole() {
  if (token.value) {
    await navigateTo('/dashboard', { replace: true })
  } else {
    await navigateTo('/login', { replace: true })
  }
}
</script>

<template>
  <div class="flex min-h-dvh flex-col bg-default sm:items-center sm:justify-center sm:gap-5 sm:bg-elevated sm:p-8 sm:dark:bg-default">
    <main class="flex w-full flex-1 flex-col gap-8 bg-default px-6 pt-16 sm:max-w-[960px] sm:flex-none sm:rounded-2xl sm:border sm:border-default sm:p-12 sm:dark:bg-muted md:flex-row md:gap-12">
      <!-- Brand and progress panel -->
      <section class="flex flex-col gap-4 md:w-72 md:flex-none">
        <div class="flex items-center gap-3">
          <UIcon name="i-lucide-mail-check" class="size-8 text-primary" />
          <span class="text-xl font-bold text-highlighted">MailGuardian</span>
        </div>

        <h1 class="mt-4 text-3xl font-bold leading-tight text-highlighted">
          {{ step === 'done' ? 'You’re all set' : 'Welcome' }}
        </h1>
        <p class="break-all text-muted">
          {{ hostname }}
        </p>

        <ol v-if="step !== 'done' && step !== 'signin'" class="mt-4 space-y-2 text-sm" aria-label="Setup steps">
          <li
            v-for="(label, index) in stepLabels"
            :key="label"
            class="flex items-center gap-3"
            :class="index + 1 === stepNumber ? 'text-highlighted font-medium' : 'text-muted'"
            :aria-current="index + 1 === stepNumber ? 'step' : undefined"
          >
            <span
              class="flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold"
              :class="index + 1 < stepNumber
                ? 'bg-success/15 text-success'
                : index + 1 === stepNumber
                  ? 'bg-primary/15 text-primary'
                  : 'bg-elevated text-muted'"
            >
              <UIcon v-if="index + 1 < stepNumber" name="i-lucide-check" class="size-3.5" />
              <template v-else>{{ index + 1 }}</template>
            </span>
            {{ label }}
          </li>
        </ol>
      </section>

      <!-- Active step -->
      <section class="flex flex-1 flex-col justify-center gap-5">
        <UAlert
          v-if="error"
          role="alert"
          color="error"
          variant="subtle"
          icon="i-lucide-circle-alert"
          :title="error"
        />

        <div v-if="loading" class="flex items-center gap-2 text-muted">
          <UIcon name="i-lucide-loader-circle" class="size-5 animate-spin" />
          Loading setup status…
        </div>

        <!-- 1. Administrator -->
        <UForm
          v-else-if="step === 'account'"
          ref="accountForm"
          :schema="accountSchema"
          :state="admin"
          class="flex flex-col gap-5"
          @submit="createAdmin"
          @error="error = null"
        >
          <UFormField
            v-if="status?.requires_bootstrap_token"
            name="bootstrap_token"
            label="Setup token"
            hint="From /etc/mailguardian/backend.env (MG_BOOTSTRAP_TOKEN)"
          >
            <UInput
              v-model="admin.bootstrap_token"
              size="xl"
              class="w-full"
              autocomplete="off"
              autofocus
            />
          </UFormField>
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
            icon="i-lucide-user-round-plus"
            :loading="pendingAction === 'account'"
          >
            Create administrator
          </UButton>
        </UForm>

        <!-- Existing headless admin: sign in before finishing -->
        <div v-else-if="step === 'signin'" class="flex flex-col gap-5">
          <div>
            <h2 class="text-lg font-semibold text-highlighted">Sign in to finish setup</h2>
            <p class="text-sm text-muted">
              An administrator already exists. Sign in to add the first domain and confirm the
              safe defaults.
            </p>
          </div>
          <UButton
            :to="{ path: '/login', query: { redirect: '/setup' } }"
            block
            size="xl"
            icon="i-lucide-log-in"
          >
            Go to sign in
          </UButton>
        </div>

        <!-- 2. First domain -->
        <UForm
          v-else-if="step === 'domain'"
          ref="domainForm"
          :schema="domainSchema"
          :state="domain"
          class="flex flex-col gap-5"
          @submit="createFirstDomain"
          @error="error = null"
        >
          <div>
            <h2 class="text-lg font-semibold text-highlighted">Add your first mail domain</h2>
            <p class="text-sm text-muted">
              MailGuardian will process inbound mail for this domain. You can add more later.
            </p>
          </div>
          <UFormField name="name" label="Domain name" hint="e.g. example.org">
            <UInput
              v-model="domain.name"
              size="xl"
              class="w-full"
              autocomplete="off"
              placeholder="example.org"
              autofocus
            />
          </UFormField>
          <div class="flex flex-col-reverse gap-3 sm:flex-row sm:justify-between">
            <UButton
              variant="ghost"
              size="xl"
              color="neutral"
              :disabled="!!pendingAction"
              @click="skipDomain"
            >
              Skip for now
            </UButton>
            <UButton
              type="submit"
              size="xl"
              icon="i-lucide-globe"
              :loading="pendingAction === 'domain'"
            >
              Add domain and continue
            </UButton>
          </div>
        </UForm>

        <!-- 3. Safe defaults -->
        <div v-else-if="step === 'defaults'" class="flex flex-col gap-5">
          <div>
            <h2 class="text-lg font-semibold text-highlighted">Safe defaults</h2>
            <p class="text-sm text-muted">
              These conservative defaults are recorded in this instance’s versioned configuration.
              You can adjust policy later from the console.
            </p>
          </div>
          <ul class="space-y-3">
            <li
              v-for="row in defaultRows"
              :key="row.key"
              class="flex items-start gap-3 rounded-lg border border-default p-3"
            >
              <UIcon :name="row.icon" class="mt-0.5 size-5 shrink-0 text-primary" />
              <div class="min-w-0 flex-1">
                <div class="flex items-center justify-between gap-3">
                  <p class="font-medium text-highlighted">{{ row.label }}</p>
                  <UBadge :color="row.on ? 'success' : 'neutral'" variant="subtle">
                    {{ row.on ? 'On' : 'Off' }}
                  </UBadge>
                </div>
                <p class="mt-1 text-sm text-muted">{{ row.description }}</p>
              </div>
            </li>
          </ul>
          <div class="flex flex-col-reverse gap-3 sm:flex-row sm:justify-between">
            <UButton
              variant="ghost"
              size="xl"
              color="neutral"
              :disabled="!!pendingAction"
              @click="step = 'domain'"
            >
              Back
            </UButton>
            <UButton
              size="xl"
              icon="i-lucide-check"
              :loading="pendingAction === 'defaults'"
              @click="finishSetup"
            >
              Finish setup
            </UButton>
          </div>
        </div>

        <!-- Done / already complete -->
        <div v-else class="flex flex-col gap-5">
          <div class="flex items-center gap-3">
            <UIcon name="i-lucide-circle-check" class="size-8 text-success" />
            <div>
              <h2 class="text-lg font-semibold text-highlighted">
                {{ status?.setup_completed ? 'Setup is complete' : 'Setup is already complete' }}
              </h2>
              <p class="text-sm text-muted">
                Configuration v{{ status?.config_version ?? 1 }} is ready.
              </p>
            </div>
          </div>
          <p class="text-sm text-muted">
            Next steps: add domains and users, tune domain policy, and make sure TLS is in place
            before exposing the console.
          </p>
          <UButton
            size="xl"
            block
            icon="i-lucide-layout-dashboard"
            @click="enterConsole"
          >
            {{ token ? 'Open the console' : 'Go to sign in' }}
          </UButton>
        </div>
      </section>
    </main>

    <p class="px-6 pt-6 pb-8 text-sm text-muted sm:w-full sm:max-w-[960px] sm:p-0">
      Headless install? Use <code class="text-default">mgctl create-admin</code> instead.
    </p>
  </div>
</template>
