<script setup lang="ts">
// User administration (#255): the table, create/edit slideovers, direct
// password sets and TOTP/passkey resets — each confirmation names the
// person it acts on — and domain assignment with the administrator
// flag right there.

import type { DomainRead } from '~/types/api'
import type { UserRead } from '~/lib/client/types.gen'
import { z } from 'zod'
import {
  addMemberApiV1DomainsDomainUuidMembersPost,
  createUserApiV1UsersPost,
  deactivateUserApiV1UsersUserUuidDelete,
  removeMemberApiV1DomainsDomainUuidMembersUserUuidDelete,
  listDomainsApiV1DomainsGet,
  listUserDomainsApiV1UsersUserUuidDomainsGet,
  listUsersApiV1UsersGet,
  resetPasskeysApiV1UsersUserUuidPasskeysDelete,
  resetTotpApiV1UsersUserUuidTotpDelete,
  updateUserApiV1UsersUserUuidPatch,
} from '~/lib/client/sdk.gen'

useHead({ title: 'Users — MailGuardian' })

const toast = useToast()

const { data: users, pending, status, error, refresh } = await useAsyncData<UserRead[] | null>(
  'users-list',
  async () => {
    const result = await listUsersApiV1UsersGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)
const loading = computed(() => pending.value || status.value === 'idle')
const items = computed<UserRead[]>(() => users.value ?? [])

// --- create ---------------------------------------------------------------
const createOpen = ref(false)
const creating = ref(false)
const newForm = reactive({ email: '', name: '', password: '', is_admin: false })
const createError = ref<string | null>(null)

const CreateUserSchema = z.object({
  email: z.email('Enter your email address.'),
  name: z.string(),
  password: z.string().min(8, 'The password needs at least 8 characters'),
})
const createForm = ref<FormApi | null>(null)

async function createUser() {
  createError.value = null
  creating.value = true
  try {
    const result = await createUserApiV1UsersPost({
      body: {
        email: newForm.email,
        password: newForm.password,
        ...(newForm.name ? { name: newForm.name } : {}),
        is_admin: newForm.is_admin,
      },
    })
    if (result.error) throw result.error
    toast.add({ title: 'User created', color: 'success' })
    createOpen.value = false
    newForm.email = ''
    newForm.name = ''
    newForm.password = ''
    newForm.is_admin = false
    await refresh()
  } catch (err: unknown) {
    const { fields, message } = apiFormErrors(err, 'Create failed')
    createError.value = message
    if (fields.length) createForm.value?.setErrors(fields)
  } finally {
    creating.value = false
  }
}

// --- edit -----------------------------------------------------------------
interface UserDomain {
  uuid: string
  domain_name: string
  is_admin: boolean
}

const editOpen = ref(false)
const editing: Ref<UserRead | null> = ref(null)
const editForm = reactive({ name: '', is_admin: false, is_active: true })
const userDomains = ref<UserDomain[]>([])
const savingEdit = ref(false)
const editError = ref<string | null>(null)

// all domains minus the user's current ones
const { data: allDomains } = await useAsyncData<DomainRead[] | null>(
  'all-domains-for-users',
  async () => {
    const result = await listDomainsApiV1DomainsGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)

const assignableDomains = computed(() => {
  const mine = new Set(userDomains.value.map(d => d.uuid))
  return (allDomains.value ?? []).filter(d => !mine.has(d.uuid))
})
const pickedDomain = ref('')
const pickedDomainAdmin = ref(false)
const assigning = ref(false)

async function openEdit(user: UserRead) {
  editing.value = user
  editForm.name = user.name || ''
  editForm.is_admin = user.is_admin
  editForm.is_active = user.is_active
  editError.value = null
  pickedDomain.value = ''
  pickedDomainAdmin.value = false
  editOpen.value = true
  const result = await listUserDomainsApiV1UsersUserUuidDomainsGet({
    path: { user_uuid: user.uuid },
  })
  if (!result.error && result.data) userDomains.value = result.data as UserDomain[]
}

async function saveEdit() {
  if (!editing.value) return
  editError.value = null
  savingEdit.value = true
  try {
    const result = await updateUserApiV1UsersUserUuidPatch({
      path: { user_uuid: editing.value.uuid },
      body: {
        name: editForm.name || null,
        is_admin: editForm.is_admin,
        is_active: editForm.is_active,
      },
    })
    if (result.error) throw result.error
    toast.add({ title: 'User saved', color: 'success' })
    editOpen.value = false
    await refresh()
  } catch (err: unknown) {
    editError.value = apiFormErrors(err, 'Save failed').message
  } finally {
    savingEdit.value = false
  }
}

async function assignDomain() {
  if (!editing.value || !pickedDomain.value) return
  assigning.value = true
  try {
    const result = await addMemberApiV1DomainsDomainUuidMembersPost({
      path: { domain_uuid: pickedDomain.value },
      body: { user_uuid: editing.value.uuid, is_admin: pickedDomainAdmin.value },
    })
    if (result.error) throw result.error
    const name = assignableDomains.value.find(d => d.uuid === pickedDomain.value)?.name
    userDomains.value.push({
      uuid: pickedDomain.value,
      domain_name: name || '',
      is_admin: pickedDomainAdmin.value,
    })
    pickedDomain.value = ''
    pickedDomainAdmin.value = false
    toast.add({ title: 'Domain assigned', color: 'success' })
  } catch (err: unknown) {
    const detail = (err as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Assignment failed', color: 'error' })
  } finally {
    assigning.value = false
  }
}

async function unassignDomain(domain: UserDomain) {
  if (!editing.value) return
  try {
    const result = await removeMemberApiV1DomainsDomainUuidMembersUserUuidDelete({
      path: { domain_uuid: domain.uuid, user_uuid: editing.value.uuid },
    })
    if (result.error) throw result.error
    userDomains.value = userDomains.value.filter(d => d.uuid !== domain.uuid)
    toast.add({ title: `Removed from ${domain.domain_name}`, color: 'success' })
  } catch {
    toast.add({ title: 'Remove failed', color: 'error' })
  }
}

async function toggleDomainAdmin(domain: UserDomain, is_admin: boolean) {
  if (!editing.value) return
  // memberships are set through the domain member endpoint
  try {
    await removeMemberApiV1DomainsDomainUuidMembersUserUuidDelete({
      path: { domain_uuid: domain.uuid, user_uuid: editing.value.uuid },
    })
    const result = await addMemberApiV1DomainsDomainUuidMembersPost({
      path: { domain_uuid: domain.uuid },
      body: { user_uuid: editing.value.uuid, is_admin },
    })
    if (result.error) throw result.error
    domain.is_admin = is_admin
  } catch {
    toast.add({ title: 'Could not change the flag', color: 'error' })
  }
}

// --- password / security resets -------------------------------------------
interface PasswordTarget { user: UserRead }
const passwordTarget: Ref<PasswordTarget | null> = ref(null)
const newPassword = ref('')
const settingPassword = ref(false)

async function setPassword() {
  if (!passwordTarget.value) return
  if (newPassword.value.length < 8) {
    toast.add({ title: 'The password needs at least 8 characters', color: 'error' })
    return
  }
  settingPassword.value = true
  try {
    const result = await updateUserApiV1UsersUserUuidPatch({
      path: { user_uuid: passwordTarget.value.user.uuid },
      body: { password: newPassword.value },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Password set', color: 'success' })
    passwordTarget.value = null
    newPassword.value = ''
  } catch {
    toast.add({ title: 'Could not set the password', color: 'error' })
  } finally {
    settingPassword.value = false
  }
}

const totpTarget: Ref<UserRead | null> = ref(null)
const resettingTotp = ref(false)

async function resetTotp() {
  if (!totpTarget.value) return
  resettingTotp.value = true
  try {
    const result = await resetTotpApiV1UsersUserUuidTotpDelete({
      path: { user_uuid: totpTarget.value.uuid },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Authenticator reset', color: 'success' })
    totpTarget.value = null
    await refresh()
  } catch {
    toast.add({ title: 'Reset failed', color: 'error' })
  } finally {
    resettingTotp.value = false
  }
}

const passkeyTarget: Ref<UserRead | null> = ref(null)
const resettingPasskeys = ref(false)

async function resetPasskeys() {
  if (!passkeyTarget.value) return
  resettingPasskeys.value = true
  try {
    const result = await resetPasskeysApiV1UsersUserUuidPasskeysDelete({
      path: { user_uuid: passkeyTarget.value.uuid },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Passkeys removed', color: 'success' })
    passkeyTarget.value = null
    await refresh()
  } catch {
    toast.add({ title: 'Reset failed', color: 'error' })
  } finally {
    resettingPasskeys.value = false
  }
}

const deactivateTarget: Ref<UserRead | null> = ref(null)
const deactivating = ref(false)

async function deactivate() {
  if (!deactivateTarget.value) return
  deactivating.value = true
  try {
    const result = await deactivateUserApiV1UsersUserUuidDelete({
      path: { user_uuid: deactivateTarget.value.uuid },
    })
    if (result.error) throw result.error
    toast.add({ title: 'User deactivated', color: 'success' })
    deactivateTarget.value = null
    await refresh()
  } catch (err: unknown) {
    const detail = (err as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Deactivate failed', color: 'error' })
  } finally {
    deactivating.value = false
  }
}

const who = (user: UserRead | null | undefined) => user?.name || user?.email || 'this user'

const columns = [
  { accessorKey: 'email', header: 'Email' },
  { accessorKey: 'name', header: 'Name', meta: { class: { th: 'w-40', td: 'w-40' } } },
  {
    accessorKey: 'role',
    header: 'Role',
    meta: { class: { th: 'w-32', td: 'w-32' } },
  },
  {
    accessorKey: 'security',
    header: 'Security',
    meta: { class: { th: 'w-32', td: 'w-32' } },
  },
  {
    accessorKey: 'actions',
    header: '',
    meta: { class: { th: 'w-20', td: 'w-20' } },
  },
]
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Users</h1>
      <UButton icon="i-lucide-plus" @click="createOpen = true">Add user</UButton>
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <DataTable
        :data="items"
        :columns="columns"
        :total="items.length"
        :loading="loading"
        :error="error"
        error-what="users"
        :page-size="100"
        empty-icon="i-lucide-users"
        empty-next-step="Invite operators here — everyone signed in can browse their domains' mail."
        :mobile="[
          { key: 'email', label: 'Email' },
          { key: 'role', label: 'Role' },
          { key: 'actions', label: '' },
        ]"
        @retry="refresh()"
      >
        <template #email-cell="{ row }">
          <div class="text-sm truncate" :class="row.original.is_active ? '' : 'text-muted line-through'">
            {{ row.original.email }}
          </div>
        </template>

        <template #name-cell="{ row }">
          <div class="text-sm truncate">{{ row.original.name || '—' }}</div>
        </template>

        <template #role-cell="{ row }">
          <UBadge
            v-if="row.original.is_admin"
            color="primary"
            variant="subtle"
            icon="i-lucide-shield-check"
          >
            administrator
          </UBadge>
          <UBadge v-else color="neutral" variant="subtle">user</UBadge>
        </template>

        <template #security-cell="{ row }">
          <div class="flex gap-1">
            <UTooltip text="Authenticator enabled">
              <UIcon
                :class="row.original.totp_enabled ? 'text-success' : 'text-muted'"
                name="i-lucide-smartphone"
              />
            </UTooltip>
            <UBadge v-if="!row.original.is_active" color="error" variant="subtle">inactive</UBadge>
          </div>
        </template>

        <template #actions-cell="{ row }">
          <UButton
            variant="ghost"
            color="neutral"
            icon="i-lucide-pencil"
            :aria-label="`Edit ${row.original.email}`"
            @click.stop="openEdit(row.original)"
          />
        </template>
      </DataTable>
    </UCard>

    <!-- Create -->
    <USlideover v-model:open="createOpen" title="Add a user" description="They sign in with this email and password.">
      <template #body>
        <UForm
          ref="createForm"
          :schema="CreateUserSchema"
          :state="newForm"
          class="space-y-5"
          @submit="createUser"
          @error="createError = null"
        >
          <UAlert
            v-if="createError"
            role="alert"
            color="error"
            variant="subtle"
            icon="i-lucide-circle-alert"
            :title="createError"
          />
          <UFormField name="email" label="Email" required>
            <UInput
              v-model="newForm.email"
              type="email"
              icon="i-lucide-mail"
              size="xl"
              class="w-full"
              autocomplete="off"
            />
          </UFormField>
          <UFormField name="name" label="Name (optional)">
            <UInput v-model="newForm.name" class="w-full" autocomplete="off" />
          </UFormField>
          <UFormField name="password" label="Password" required hint="At least 8 characters — share it securely">
            <UInput
              v-model="newForm.password"
              type="password"
              size="xl"
              class="w-full"
              autocomplete="new-password"
            />
          </UFormField>
          <UFormField name="is_admin" label="Global administrator" hint="Full console access, all domains">
            <USwitch v-model="newForm.is_admin" />
          </UFormField>
        </UForm>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 w-full">
          <UButton variant="ghost" color="neutral" @click="createOpen = false">Cancel</UButton>
          <UButton :loading="creating" icon="i-lucide-user-plus" @click="createForm?.submit()">Create user</UButton>
        </div>
      </template>
    </USlideover>

    <!-- Edit -->
    <USlideover
      v-model:open="editOpen"
      :title="`Edit ${who(editing)}`"
      :description="editing?.email"
    >
      <template #body>
        <div class="space-y-6">
          <div class="space-y-4">
            <p class="text-xs uppercase text-muted font-semibold">Profile</p>
            <UFormField label="Name">
              <UInput v-model="editForm.name" class="w-full" />
            </UFormField>
            <UFormField label="Global administrator" hint="Full console access, all domains">
              <USwitch v-model="editForm.is_admin" />
            </UFormField>
            <UFormField label="Active" hint="Deactivated users cannot sign in">
              <USwitch v-model="editForm.is_active" />
            </UFormField>
          </div>

          <div class="space-y-3 border-t border-default pt-4">
            <p class="text-xs uppercase text-muted font-semibold">Domains</p>
            <div v-if="userDomains.length" class="divide-y divide-default">
              <div v-for="domain in userDomains" :key="domain.uuid" class="flex items-center justify-between gap-2 py-2">
                <div class="min-w-0">
                  <p class="text-sm truncate">{{ domain.domain_name }}</p>
                  <UCheckbox
                    :model-value="domain.is_admin"
                    label="Domain administrator"
                    class="text-xs mt-0.5"
                    @update:model-value="value => toggleDomainAdmin(domain, !!value)"
                  />
                </div>
                <UButton
                  variant="ghost"
                  color="error"
                  icon="i-lucide-user-x"
                  :aria-label="`Remove from ${domain.domain_name}`"
                  @click="unassignDomain(domain)"
                />
              </div>
            </div>
            <p v-else class="text-sm text-muted">No domains assigned yet.</p>
            <div class="flex flex-wrap items-center gap-2">
              <USelect
                v-model="pickedDomain"
                :items="assignableDomains.map(d => ({ label: d.name, value: d.uuid }))"
                placeholder="Assign a domain…"
                class="w-48"
                :disabled="assignableDomains.length === 0"
              />
              <UCheckbox v-model="pickedDomainAdmin" label="as administrator" class="text-sm" />
              <UButton
                size="sm"
                icon="i-lucide-plus"
                :loading="assigning"
                :disabled="!pickedDomain"
                @click="assignDomain"
              >
                Assign
              </UButton>
            </div>
          </div>

          <div class="space-y-3 border-t border-default pt-4">
            <p class="text-xs uppercase text-muted font-semibold">Security</p>
            <div class="flex flex-wrap gap-2">
              <UButton
                size="sm"
                variant="outline"
                color="neutral"
                icon="i-lucide-key-round"
                @click="passwordTarget = { user: editing! }"
              >
                Set password
              </UButton>
              <UButton
                v-if="editing?.totp_enabled"
                size="sm"
                variant="outline"
                color="neutral"
                icon="i-lucide-smartphone"
                @click="totpTarget = editing"
              >
                Reset authenticator
              </UButton>
              <UButton
                size="sm"
                variant="outline"
                color="neutral"
                icon="i-lucide-fingerprint"
                @click="passkeyTarget = editing"
              >
                Remove passkeys
              </UButton>
            </div>
          </div>

          <UAlert
            v-if="editError"
            role="alert"
            color="error"
            variant="subtle"
            icon="i-lucide-circle-alert"
            :title="editError"
          />
        </div>
      </template>
      <template #footer>
        <div class="flex justify-between gap-2 w-full">
          <UButton
            v-if="editing?.is_active"
            color="error"
            variant="soft"
            icon="i-lucide-user-x"
            @click="deactivateTarget = editing"
          >
            Deactivate
          </UButton>
          <UButton :loading="savingEdit" icon="i-lucide-save" @click="saveEdit">Save user</UButton>
        </div>
      </template>
    </USlideover>

    <!-- Set password: names the person -->
    <ConfirmAction
      :open="passwordTarget !== null"
      :title="`Set a new password for ${who(passwordTarget?.user)}?`"
      description="They must use the new password on their next sign-in; existing sessions keep working."
      :confirm-label="`Set password for ${who(passwordTarget?.user)}`"
      confirm-icon="i-lucide-key-round"
      :loading="settingPassword"
      @update:open="value => !value && (passwordTarget = null)"
      @confirm="setPassword"
    >
      <UFormField label="New password" hint="At least 8 characters" class="pt-2">
        <UInput
          v-model="newPassword"
          type="password"
          class="w-full"
          autocomplete="new-password"
          :minlength="8"
        />
      </UFormField>
    </ConfirmAction>

    <ConfirmAction
      :open="totpTarget !== null"
      :title="`Reset the authenticator for ${who(totpTarget)}?`"
      description="Their authenticator enrollment and recovery codes are removed; they sign in with just the password until they enroll again."
      :confirm-label="`Reset authenticator for ${who(totpTarget)}`"
      confirm-icon="i-lucide-smartphone"
      :loading="resettingTotp"
      @update:open="value => !value && (totpTarget = null)"
      @confirm="resetTotp"
    />

    <ConfirmAction
      :open="passkeyTarget !== null"
      :title="`Remove all passkeys for ${who(passkeyTarget)}?`"
      description="They will not be able to sign in with those passkeys again."
      :confirm-label="`Remove passkeys for ${who(passkeyTarget)}`"
      confirm-icon="i-lucide-fingerprint"
      :loading="resettingPasskeys"
      @update:open="value => !value && (passkeyTarget = null)"
      @confirm="resetPasskeys"
    />

    <ConfirmAction
      :open="deactivateTarget !== null"
      :title="`Deactivate ${who(deactivateTarget)}?`"
      description="Their sessions stop working immediately; history is preserved. They cannot sign in until reactivated."
      :confirm-label="`Deactivate ${who(deactivateTarget)}`"
      confirm-icon="i-lucide-user-x"
      :loading="deactivating"
      @update:open="value => !value && (deactivateTarget = null)"
      @confirm="deactivate"
    />
  </div>
</template>
