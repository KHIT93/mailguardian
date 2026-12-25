<script setup lang="ts">
// Allow/block lists (#256): Allowed and Blocked tabs, an add-entry
// slideover limited by role (global admins may write the global list,
// domain admins only their domains, members read), inline validation,
// duplicate and cross-kind conflict warnings — and every deletion names
// the exact entry.

import type { DomainRead } from '~/types/api'
import type { ListEntryRead } from '~/lib/client/types.gen'
import { z } from 'zod'
import {
  createListEntryApiV1ListEntriesPost,
  deleteListEntryApiV1ListEntriesEntryUuidDelete,
  listEntriesApiV1ListEntriesGet,
} from '~/lib/client/sdk.gen'

useHead({ title: 'Allow/block lists — MailGuardian' })

const toast = useToast()
const { user, domains } = useAuth()

// --- tabs ------------------------------------------------------------------
const route = useRoute()
const router = useRouter()

const tab = computed(() => (route.query.tab === 'block' ? 'block' : 'allow'))

function setTab(value: string) {
  router.replace({ query: value === 'block' ? { tab: 'block' } : {} })
}

// --- the entries -----------------------------------------------------------
const { data: entries, pending, status, error, refresh } = await useAsyncData<ListEntryRead[] | null>(
  'list-entries',
  async () => {
    const result = await listEntriesApiV1ListEntriesGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)
const loading = computed(() => pending.value || status.value === 'idle')
const items = computed(() => (entries.value ?? []).filter(e => e.kind === tab.value))

// --- who can write, and where ---------------------------------------------
const isAdmin = computed(() => !!user.value?.is_admin)
const writableDomains = computed(() => domains.value.filter(d => d.is_admin))
const canWrite = computed(() => isAdmin.value || writableDomains.value.length > 0)

// Global admins pick from every domain; domain admins only theirs.
const { data: adminDomains } = await useAsyncData<DomainRead[] | null>(
  'all-domains-for-lists',
  async () => {
    if (!isAdmin.value) return []
    try {
      return await apiFetch<DomainRead[]>('/api/v1/domains')
    } catch {
      return []
    }
  },
  { server: false, lazy: true },
)
const allDomainList = computed(() => adminDomains.value ?? [])

const GLOBAL_SCOPE = 'global'

const scopeChoices = computed<{ label: string, value: string }[]>(() => {
  const choices: { label: string, value: string }[] = []
  if (isAdmin.value) {
    choices.push({ label: 'Every domain (global)', value: GLOBAL_SCOPE })
    for (const d of allDomainList.value) {
      choices.push({ label: d.name, value: d.uuid })
    }
  } else {
    for (const d of writableDomains.value) {
      choices.push({ label: d.domain_name, value: d.uuid })
    }
  }
  return choices
})

// --- add entry ------------------------------------------------------------
const addOpen = ref(false)
const saving = ref(false)
const form = reactive<{ entry_type: 'sender' | 'domain' | 'host', value: string, scope: string, note: string }>({
  entry_type: 'sender',
  value: '',
  scope: '',
  note: '',
})
const formError = ref<string | null>(null)
const conflict = ref<string | null>(null)

const SENDER_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/
const IP_RE = /^\d+\.\d+\.\d+\.\d+$/
const SENDER_MSG = 'A sender is a full email address, e.g. friend@example.net'
const DOMAIN_MSG = 'A domain is like example.net — the entry matches every address under it'
const HOST_MSG = 'A host is an IP address or a hostname, e.g. 203.0.113.7 or mail.example.net'

// One value rule per entry type — the schema follows the radio (#259).
const addSchema = computed(() => z.object({
  value: form.entry_type === 'sender'
    ? z.string().trim().toLowerCase().regex(SENDER_RE, SENDER_MSG)
    : form.entry_type === 'domain'
      ? z.string().trim().toLowerCase().regex(DOMAIN_NAME_RE, DOMAIN_MSG)
      : z.string().trim().toLowerCase().refine(
          v => IP_RE.test(v) || DOMAIN_NAME_RE.test(v),
          HOST_MSG,
        ),
}))

const addForm = ref<FormApi | null>(null)

function openAdd() {
  form.entry_type = 'sender'
  form.value = ''
  form.scope = isAdmin.value ? GLOBAL_SCOPE : (scopeChoices.value[0]?.value ?? GLOBAL_SCOPE)
  form.note = ''
  formError.value = null
  conflict.value = null
  conflictAcknowledged.value = false
  addOpen.value = true
}

// Duplicate + cross-kind warnings before the request goes out. The
// first submit surfaces the warning; only a second submit proceeds.
const conflictAcknowledged = ref(false)

watch(
  () => [form.value, form.entry_type, form.scope],
  () => {
    conflict.value = null
    conflictAcknowledged.value = false
  },
)

function checkConflicts() {
  conflict.value = null
  const value = form.value.trim().toLowerCase()
  if (!value) return
  const scope = form.scope === GLOBAL_SCOPE ? null : (form.scope || null)
  const sameSpot = (entries.value ?? []).find(
    e =>
      e.value === value
      && (e.domain_uuid ?? null) === scope
      && e.entry_type === form.entry_type,
  )
  if (sameSpot) {
    conflict.value =
      sameSpot.kind === tab.value
        ? `“${value}” is already on the ${tab.value === 'allow' ? 'allow' : 'block'} list.`
        : `“${value}” is on the ${sameSpot.kind === 'allow' ? 'allow' : 'block'} list — adding it here contradicts that entry.`
  }
}

// UForm's zod gate runs before this — by the time save() executes the
// value already matches its entry type.
async function save() {
  formError.value = null
  checkConflicts()
  if (conflict.value) {
    if (conflict.value.includes('already on the')) return
    if (!conflictAcknowledged.value) {
      // First submit surfaces the contradiction; the operator confirms.
      conflictAcknowledged.value = true
      return
    }
  }
  saving.value = true
  try {
    const result = await createListEntryApiV1ListEntriesPost({
      body: {
        kind: tab.value,
        entry_type: form.entry_type,
        value: form.value.trim().toLowerCase(),
        ...(form.scope && form.scope !== GLOBAL_SCOPE
          ? { domain_uuid: form.scope }
          : {}),
        ...(form.note.trim() ? { note: form.note.trim() } : {}),
      },
    })
    if (result.error) {
      const { fields, message } = apiFormErrors(result.error, 'Could not add the entry')
      formError.value = message
      if (fields.length) addForm.value?.setErrors(fields)
      return
    }
    toast.add({
      title: tab.value === 'allow' ? 'Allowed' : 'Blocked',
      description: form.value.trim().toLowerCase(),
      color: 'success',
    })
    addOpen.value = false
    conflictAcknowledged.value = false
    await refresh()
  } finally {
    saving.value = false
  }
}

// --- delete ---------------------------------------------------------------
const deleteTarget: Ref<ListEntryRead | null> = ref(null)
const deleting = ref(false)

async function removeEntry() {
  if (!deleteTarget.value) return
  deleting.value = true
  try {
    const result = await deleteListEntryApiV1ListEntriesEntryUuidDelete({
      path: { entry_uuid: deleteTarget.value.uuid },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Removed', description: deleteTarget.value.value, color: 'success' })
    deleteTarget.value = null
    await refresh()
  } catch {
    toast.add({ title: 'Remove failed', color: 'error' })
  } finally {
    deleting.value = false
  }
}

function typeLabel(entryType: string) {
  if (entryType === 'sender') return 'sender'
  if (entryType === 'domain') return 'domain'
  return 'host'
}

const columns = [
  { accessorKey: 'value', header: 'Value' },
  { accessorKey: 'entry_type', header: 'Matches', meta: { class: { th: 'w-24', td: 'w-24' } } },
  { accessorKey: 'scope', header: 'Applies to', meta: { class: { th: 'w-44', td: 'w-44' } } },
  { accessorKey: 'note', header: 'Note' },
  { accessorKey: 'actions', header: '', meta: { class: { th: 'w-12', td: 'w-12' } },
  },
]
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Allow/block lists</h1>
      <UButton
        v-if="canWrite"
        icon="i-lucide-plus"
        @click="openAdd"
      >
        Add {{ tab === 'allow' ? 'allowed' : 'blocked' }} entry
      </UButton>
    </div>

    <UTabs
      :model-value="tab"
      :items="[
        { label: 'Allowed', value: 'allow', icon: 'i-lucide-check' },
        { label: 'Blocked', value: 'block', icon: 'i-lucide-ban' },
      ]"
      :content="false"
      @update:model-value="(value: string | number) => setTab(String(value))"
    />

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <DataTable
        :key="tab"
        :data="items"
        :columns="columns"
        :total="items.length"
        :loading="loading"
        :error="error"
        error-what="the lists"
        :page-size="100"
        :empty-icon="tab === 'allow' ? 'i-lucide-check' : 'i-lucide-ban'"
        :empty-next-step="tab === 'allow'
          ? 'Nothing is exempt from blocking yet — allow a sender or domain you trust.'
          : 'Nothing is blocked yet — block a sender, domain or host that abuses you.'"
        :mobile="[
          { key: 'value', label: 'Value' },
          { key: 'scope', label: 'Applies to' },
          { key: 'actions', label: '' },
        ]"
        @retry="refresh()"
      >
        <template #value-cell="{ row }">
          <div class="text-sm truncate">{{ row.original.value }}</div>
        </template>

        <template #entry_type-cell="{ row }">
          <UBadge color="neutral" variant="subtle">
            {{ typeLabel(row.original.entry_type) }}
          </UBadge>
        </template>

        <template #scope-cell="{ row }">
          <UBadge
            v-if="row.original.domain_name"
            color="primary"
            variant="subtle"
            icon="i-lucide-building-2"
          >
            {{ row.original.domain_name }}
          </UBadge>
          <UBadge v-else color="neutral" variant="subtle" icon="i-lucide-globe">
            every domain
          </UBadge>
        </template>

        <template #note-cell="{ row }">
          <div class="text-sm text-muted truncate">{{ row.original.note || '—' }}</div>
        </template>

        <template #actions-cell="{ row }">
          <UButton
            v-if="canWrite"
            variant="ghost"
            color="error"
            icon="i-lucide-trash-2"
            :aria-label="`Remove ${row.original.value}`"
            @click.stop="deleteTarget = row.original"
          />
        </template>
      </DataTable>
    </UCard>

    <!-- Add entry -->
    <USlideover
      v-model:open="addOpen"
      :title="`Add an ${tab === 'allow' ? 'allowed' : 'blocked'} entry`"
      description="Rspamd enforces the lists live — no restarts."
    >
      <template #body>
        <UForm
          ref="addForm"
          :schema="addSchema"
          :state="form"
          class="space-y-5"
          @submit="save"
          @error="formError = null"
        >
          <UAlert
            v-if="formError"
            role="alert"
            color="error"
            variant="subtle"
            icon="i-lucide-circle-alert"
            :title="formError"
          />
          <UFormField name="entry_type" label="What is it?" required>
            <URadioGroup
              v-model="form.entry_type"
              :items="[
                { label: 'Sender — one email address', value: 'sender' },
                { label: 'Domain — every address under it', value: 'domain' },
                { label: 'Host — an IP address or hostname', value: 'host' },
              ]"
            />
          </UFormField>
          <UFormField name="value" label="Value" required>
            <UInput
              v-model="form.value"
              :placeholder="form.entry_type === 'sender'
                ? 'friend@example.net'
                : form.entry_type === 'domain' ? 'example.net' : '203.0.113.7'"
              size="xl"
              class="w-full"
            />
          </UFormField>
          <UFormField
            v-if="scopeChoices.length > 0"
            name="scope"
            label="Who does it apply to?"
            required
            :hint="isAdmin ? 'The global list affects every domain' : 'Your domains only'"
          >
            <USelect
              v-model="form.scope"
              :items="scopeChoices"
              class="w-full"
            />
          </UFormField>
          <UFormField name="note" label="Note (optional)" hint="Shown in the list — why is this here?">
            <UInput v-model="form.note" placeholder="e.g. trusted newsletter" class="w-full" />
          </UFormField>

          <UAlert
            v-if="conflict"
            icon="i-lucide-triangle-alert"
            :color="conflict.includes('already on the') ? 'warning' : 'error'"
            variant="subtle"
            :title="conflict"
            :description="conflict.includes('already on the')
              ? undefined
              : conflictAcknowledged
                ? 'Adding anyway — remove the contradicting entry if this was a mistake.'
                : 'Both entries would fight over the same mail. Click Add again to confirm.'"
          />
        </UForm>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 w-full">
          <UButton variant="ghost" color="neutral" @click="addOpen = false">Cancel</UButton>
          <UButton :loading="saving" icon="i-lucide-plus" @click="addForm?.submit()">
            Add {{ tab === 'allow' ? 'allowed' : 'blocked' }} entry
          </UButton>
        </div>
      </template>
    </USlideover>

    <ConfirmAction
      :open="deleteTarget !== null"
      :title="`Remove ${deleteTarget?.value || 'this entry'}?`"
      description="Mail from it stops being exempt (or blocked) as soon as the list re-renders."
      :confirm-label="`Remove ${deleteTarget?.value || 'entry'}`"
      :loading="deleting"
      @update:open="value => !value && (deleteTarget = null)"
      @confirm="removeEntry"
    />
  </div>
</template>
