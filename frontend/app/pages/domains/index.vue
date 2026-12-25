<script setup lang="ts">
// Domain administration (#255): the table, the add/edit slideover with
// validation (name and relay IPs), and domain deletion that says what
// it does. The empty state names the next step.

import type { DomainRead } from '~/types/api'
import { z } from 'zod'
import {
  createDomainApiV1DomainsPost,
  deleteDomainApiV1DomainsDomainUuidDelete,
  listDomainsApiV1DomainsGet,
  updateDomainApiV1DomainsDomainUuidPatch,
} from '~/lib/client/sdk.gen'
useHead({ title: 'Domains — MailGuardian' })

const toast = useToast()

const { data: domains, pending, status, error, refresh } = await useAsyncData<DomainRead[] | null>(
  'domains-list',
  async () => {
    const result = await listDomainsApiV1DomainsGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)

const loading = computed(() => pending.value || status.value === 'idle')
const items = computed<DomainRead[]>(() => domains.value ?? [])

// --- add / edit slideover -------------------------------------------------
const editOpen = ref(false)
const editing: Ref<DomainRead | null> = ref(null)
const saving = ref(false)
const form = reactive({ name: '', outbound_enabled: false, relayIps: '' })
const formError = ref<string | null>(null)

// Declared rules (#259): a real domain name, and — only while the
// relay list is visible — every entry a valid relay IP.
const domainSchema = computed(() => z.object({
  name: domainNameRule,
  ...(form.outbound_enabled ? { relayIps: relayIpsRule } : {}),
}))
const editForm = ref<FormApi | null>(null)

function openCreate() {
  editing.value = null
  form.name = ''
  form.outbound_enabled = false
  form.relayIps = ''
  formError.value = null
  editOpen.value = true
}

function openEdit(domain: DomainRead) {
  editing.value = domain
  form.name = domain.name
  form.outbound_enabled = domain.outbound_enabled
  form.relayIps = domain.allowed_outbound_ips.join('\n')
  formError.value = null
  editOpen.value = true
}

// UForm's zod gate runs before this — name and relay IPs are already
// valid when save() executes.
async function save() {
  formError.value = null
  const name = form.name.trim().toLowerCase()
  const ips = form.relayIps
    .split(/[\n,]/)
    .map(ip => ip.trim())
    .filter(Boolean)
  saving.value = true
  try {
    const payload = {
      name,
      outbound_enabled: form.outbound_enabled,
      allowed_outbound_ips: ips,
    }
    const result = editing.value
      ? await updateDomainApiV1DomainsDomainUuidPatch({
          path: { domain_uuid: editing.value.uuid },
          body: payload,
        })
      : await createDomainApiV1DomainsPost({ body: payload })
    if (result.error) throw result.error
    toast.add({
      title: editing.value ? 'Domain saved' : 'Domain added',
      color: 'success',
    })
    editOpen.value = false
    await refresh()
  } catch (err: unknown) {
    const { fields, message } = apiFormErrors(err, 'Save failed')
    formError.value = message
    if (fields.length) editForm.value?.setErrors(fields)
  } finally {
    saving.value = false
  }
}

// --- delete ---------------------------------------------------------------
const deleteTarget: Ref<DomainRead | null> = ref(null)
const deleting = ref(false)

async function removeDomain() {
  if (!deleteTarget.value) return
  deleting.value = true
  try {
    const result = await deleteDomainApiV1DomainsDomainUuidDelete({
      path: { domain_uuid: deleteTarget.value.uuid },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Domain deleted', color: 'success' })
    deleteTarget.value = null
    await refresh()
  } catch {
    toast.add({ title: 'Delete failed', color: 'error' })
  } finally {
    deleting.value = false
  }
}

const columns = [
  { accessorKey: 'name', header: 'Domain' },
  {
    accessorKey: 'outbound_enabled',
    header: 'Outbound',
    meta: { class: { th: 'w-28', td: 'w-28' } },
  },
  {
    accessorKey: 'allowed_outbound_ips',
    header: 'Relay IPs',
    meta: { class: { th: 'w-48', td: 'w-48' } },
  },
  {
    accessorKey: 'actions',
    header: '',
    meta: { class: { th: 'w-24', td: 'w-24' } },
  },
]
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Domains</h1>
      <UButton icon="i-lucide-plus" @click="openCreate">Add domain</UButton>
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <DataTable
        :data="items"
        :columns="columns"
        :total="items.length"
        :loading="loading"
        :error="error"
        error-what="domains"
        :page-size="100"
        empty-icon="i-lucide-globe"
        empty-next-step="No domains yet. Add one to start receiving mail."
        :row-to="(row: DomainRead) => `/domains/${row.uuid}`"
        :mobile="[
          { key: 'name', label: 'Domain' },
          { key: 'outbound_enabled', label: 'Outbound' },
          { key: 'actions', label: '' },
        ]"
        @retry="refresh()"
      >
        <template #name-cell="{ row }">
          <NuxtLink :to="`/domains/${row.original.uuid}`" class="text-sm font-medium hover:underline">
            {{ row.original.name }}
          </NuxtLink>
        </template>

        <template #outbound_enabled-cell="{ row }">
          <UBadge
            :color="row.original.outbound_enabled ? 'success' : 'neutral'"
            variant="subtle"
            :icon="row.original.outbound_enabled ? 'i-lucide-send' : 'i-lucide-ban'"
          >
            {{ row.original.outbound_enabled ? 'enabled' : 'off' }}
          </UBadge>
        </template>

        <template #allowed_outbound_ips-cell="{ row }">
          <div class="text-sm text-muted truncate font-mono">
            {{ row.original.allowed_outbound_ips.length
              ? row.original.allowed_outbound_ips.join(', ')
              : '—' }}
          </div>
        </template>

        <template #actions-cell="{ row }">
          <div class="flex justify-end gap-1">
            <UButton
              variant="ghost"
              color="neutral"
              icon="i-lucide-pencil"
              :aria-label="`Edit ${row.original.name}`"
              @click.stop="openEdit(row.original)"
            />
            <UButton
              variant="ghost"
              color="error"
              icon="i-lucide-trash-2"
              :aria-label="`Delete ${row.original.name}`"
              @click.stop="deleteTarget = row.original"
            />
          </div>
        </template>
      </DataTable>
    </UCard>

    <!-- Add / edit -->
    <USlideover
      v-model:open="editOpen"
      :title="editing ? `Edit ${editing.name}` : 'Add a mail domain'"
      description="MailGuardian processes inbound mail for this domain."
    >
      <template #body>
        <UForm
          ref="editForm"
          :schema="domainSchema"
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
          <UFormField name="name" label="Domain name" required hint="Lowercase, at least two labels">
            <UInput
              v-model="form.name"
              placeholder="mail.example.org"
              icon="i-lucide-globe"
              size="xl"
              class="w-full"
            />
          </UFormField>
          <UFormField name="outbound_enabled" label="Outbound processing" hint="Accept relayed mail from this domain's IPs">
            <USwitch v-model="form.outbound_enabled" />
          </UFormField>
          <UFormField
            v-if="form.outbound_enabled"
            name="relayIps"
            label="Relay IPs"
            hint="One per line or comma-separated — only these may send outbound"
          >
            <UTextarea
              v-model="form.relayIps"
              placeholder="203.0.113.10&#10;198.51.100.7"
              :rows="3"
              class="w-full font-mono"
            />
          </UFormField>
        </UForm>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 w-full">
          <UButton variant="ghost" color="neutral" @click="editOpen = false">Cancel</UButton>
          <UButton :loading="saving" icon="i-lucide-save" @click="editForm?.submit()">
            {{ editing ? 'Save domain' : 'Add domain' }}
          </UButton>
        </div>
      </template>
    </USlideover>

    <ConfirmAction
      :open="deleteTarget !== null"
      :title="`Delete domain “${deleteTarget?.name}”?`"
      description="Memberships and domain-scoped list entries are removed; registered messages keep their history with the domain reference cleared."
      :confirm-label="`Delete ${deleteTarget?.name || 'domain'}`"
      :loading="deleting"
      @update:open="value => !value && (deleteTarget = null)"
      @confirm="removeDomain"
    />
  </div>
</template>
