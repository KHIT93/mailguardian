<script setup lang="ts">
// One domain (#255): settings on one side, members on the other.
// Adding a member picks from users not yet assigned; the domain
// administrator flag is right beside them.

import type { DomainRead } from '~/types/api'
import type { UserRead } from '~/lib/client/types.gen'
import {
  addMemberApiV1DomainsDomainUuidMembersPost,
  removeMemberApiV1DomainsDomainUuidMembersUserUuidDelete,
  getDomainApiV1DomainsDomainUuidGet,
  listMembersApiV1DomainsDomainUuidMembersGet,
  listUsersApiV1UsersGet,
  updateDomainApiV1DomainsDomainUuidPatch,
} from '~/lib/client/sdk.gen'

const route = useRoute()
const toast = useToast()
const domainUuid = route.params.uuid as string

useHead({ title: 'Domain — MailGuardian' })

const { data: domain, pending, status, error, refresh } = await useAsyncData<DomainRead | null>(
  `domain-${domainUuid}`,
  async () => {
    const result = await getDomainApiV1DomainsDomainUuidGet({
      path: { domain_uuid: domainUuid },
    })
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)
const loading = computed(() => pending.value || status.value === 'idle')

interface Member {
  user: UserRead
  is_admin: boolean
}
const { data: members, refresh: refreshMembers } = await useAsyncData<Member[] | null>(
  `domain-${domainUuid}-members`,
  async () => {
    const result = await listMembersApiV1DomainsDomainUuidMembersGet({
      path: { domain_uuid: domainUuid },
    })
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)

// --- settings -------------------------------------------------------------
const name = ref('')
const outboundEnabled = ref(false)
const relayIps = ref('')
watchEffect(() => {
  if (domain.value) {
    name.value = domain.value.name
    outboundEnabled.value = domain.value.outbound_enabled
    relayIps.value = domain.value.allowed_outbound_ips.join('\n')
  }
})
const saving = ref(false)
const settingsError = ref<string | null>(null)

async function saveSettings() {
  settingsError.value = null
  const ips = relayIps.value
    .split(/[\n,]/)
    .map(ip => ip.trim())
    .filter(Boolean)
  for (const ip of ips) {
    if (!/^\d+\.\d+\.\d+\.\d+$/.test(ip) && !ip.includes(':')) {
      settingsError.value = `“${ip}” is not an IP address`
      return
    }
  }
  saving.value = true
  try {
    const result = await updateDomainApiV1DomainsDomainUuidPatch({
      path: { domain_uuid: domainUuid },
      body: {
        outbound_enabled: outboundEnabled.value,
        allowed_outbound_ips: ips,
      },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Settings saved', color: 'success' })
    await refresh()
  } catch (err: unknown) {
    const detail = (err as { data?: { detail?: string } })?.data?.detail
    settingsError.value = detail || 'Save failed'
  } finally {
    saving.value = false
  }
}

// --- members --------------------------------------------------------------
const { data: users } = await useAsyncData<UserRead[] | null>(
  'all-users-for-membership',
  async () => {
    const result = await listUsersApiV1UsersGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)

const addableUsers = computed(() => {
  const memberEmails = new Set((members.value ?? []).map(m => m.user.email))
  return (users.value ?? []).filter(u => !memberEmails.has(u.email))
})
const pickedUser = ref('')
const pickedIsAdmin = ref(false)
const addingMember = ref(false)

async function addMember() {
  if (!pickedUser.value) return
  addingMember.value = true
  try {
    const result = await addMemberApiV1DomainsDomainUuidMembersPost({
      path: { domain_uuid: domainUuid },
      body: { user_uuid: pickedUser.value, is_admin: pickedIsAdmin.value },
    })
    if (result.error) throw result.error
    pickedUser.value = ''
    pickedIsAdmin.value = false
    await refreshMembers()
    toast.add({ title: 'Member added', color: 'success' })
  } catch (err: unknown) {
    const detail = (err as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Could not add the member', color: 'error' })
  } finally {
    addingMember.value = false
  }
}

const removeTarget: Ref<{ user: UserRead, is_admin: boolean } | null> = ref(null)
const removingMember = ref(false)

async function removeMember() {
  if (!removeTarget.value) return
  removingMember.value = true
  try {
    const result = await removeMemberApiV1DomainsDomainUuidMembersUserUuidDelete({
      path: { domain_uuid: domainUuid, user_uuid: removeTarget.value.user.uuid },
    })
    if (result.error) throw result.error
    removeTarget.value = null
    await refreshMembers()
    toast.add({ title: 'Member removed', color: 'success' })
  } catch {
    toast.add({ title: 'Remove failed', color: 'error' })
  } finally {
    removingMember.value = false
  }
}

function fmtDate(value: string) {
  return new Date(value).toLocaleDateString()
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex items-center gap-3">
      <UButton
        to="/domains"
        icon="i-lucide-arrow-left"
        variant="ghost"
        color="neutral"
        aria-label="Back to domains"
      />
      <h1 class="text-xl font-bold flex-1 truncate">{{ domain?.name || 'Domain' }}</h1>
    </div>

    <div v-if="loading" class="space-y-3">
      <USkeleton class="h-8 w-64 rounded-md" />
      <USkeleton class="h-32 w-full rounded-lg" />
    </div>

    <ErrorState
      v-else-if="error || !domain"
      what="this domain"
      @retry="refresh()"
    />

    <div v-else class="grid gap-4 lg:grid-cols-2">
      <!-- Settings -->
      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Settings</span>
        </template>
        <div class="space-y-5">
          <UFormField label="Domain name" hint="Renaming affects how new mail is matched">
            <UInput v-model="name" class="w-full" icon="i-lucide-globe" />
          </UFormField>
          <UFormField label="Outbound processing" hint="Accept relayed mail from this domain's IPs">
            <USwitch v-model="outboundEnabled" />
          </UFormField>
          <UFormField
            v-if="outboundEnabled"
            label="Relay IPs"
            hint="One per line or comma-separated — only these may send outbound"
          >
            <UTextarea
              v-model="relayIps"
              :rows="3"
              class="w-full font-mono"
            />
          </UFormField>
          <p v-if="settingsError" class="text-error text-sm">{{ settingsError }}</p>
          <UButton :loading="saving" icon="i-lucide-save" @click="saveSettings">
            Save settings
          </UButton>
        </div>
      </UCard>

      <!-- Members -->
      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Members</span>
        </template>
        <div class="space-y-4">
          <div v-if="members?.length" class="divide-y divide-default">
            <div
              v-for="member in members"
              :key="member.user.uuid"
              class="flex items-center justify-between gap-3 py-2"
            >
              <div class="min-w-0">
                <p class="text-sm truncate">
                  {{ member.user.name || member.user.email }}
                  <span v-if="member.user.name" class="text-muted">· {{ member.user.email }}</span>
                </p>
                <UBadge
                  v-if="member.is_admin"
                  color="primary"
                  variant="subtle"
                  icon="i-lucide-shield-check"
                  class="mt-0.5"
                >
                  domain administrator
                </UBadge>
              </div>
              <UButton
                variant="ghost"
                color="error"
                icon="i-lucide-user-x"
                :aria-label="`Remove ${member.user.email} from this domain`"
                @click="removeTarget = member"
              />
            </div>
          </div>
          <p v-else class="text-sm text-muted">
            Nobody belongs to this domain yet — members see its mail, domain
            administrators also see its Reports.
          </p>

          <div class="space-y-2 border-t border-default pt-4">
            <p class="text-xs uppercase text-muted font-semibold">Add a member</p>
            <div class="flex flex-wrap items-center gap-2">
              <USelect
                v-model="pickedUser"
                :items="addableUsers.map(u => ({ label: u.name ? `${u.name} (${u.email})` : u.email, value: u.uuid }))"
                placeholder="Pick a user…"
                class="w-56"
                :disabled="addableUsers.length === 0"
              />
              <UCheckbox v-model="pickedIsAdmin" label="Domain administrator" class="text-sm" />
              <UButton
                icon="i-lucide-user-plus"
                :loading="addingMember"
                :disabled="!pickedUser"
                @click="addMember"
              >
                Add
              </UButton>
            </div>
            <p v-if="addableUsers.length === 0" class="text-xs text-muted">
              Every user is already a member — create more under Users.
            </p>
          </div>
        </div>
      </UCard>
    </div>

    <ConfirmAction
      :open="removeTarget !== null"
      :title="`Remove ${removeTarget?.user.email} from ${domain?.name}?`"
      description="They stop seeing this domain's mail; their other domains are unaffected."
      :confirm-label="`Remove ${removeTarget?.user.name || removeTarget?.user.email || 'member'}`"
      confirm-icon="i-lucide-user-x"
      :loading="removingMember"
      @update:open="value => !value && (removeTarget = null)"
      @confirm="removeMember"
    />
  </div>
</template>
