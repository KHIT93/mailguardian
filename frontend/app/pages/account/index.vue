<script setup lang="ts">
// Account page (#252): identity, password change and memberships.
// The full security screens (TOTP, passkeys, recovery codes) are #254.

useHead({ title: 'Account — MailGuardian' })

const { user, domains, fetchMe, logout } = useAuth()
const toast = useToast()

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

// --- password --------------------------------------------------------------
const currentPassword = ref('')
const newPassword = ref('')
const savingPassword = ref(false)

async function changePassword() {
  savingPassword.value = true
  try {
    await apiFetch('/api/v1/auth/me', {
      method: 'PATCH',
      body: { current_password: currentPassword.value, new_password: newPassword.value },
    })
    currentPassword.value = ''
    newPassword.value = ''
    toast.add({ title: 'Password changed', color: 'success' })
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Change failed', color: 'error' })
  } finally {
    savingPassword.value = false
  }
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
          <UButton
            :loading="savingProfile"
            icon="i-lucide-save"
            @click="saveProfile"
          >
            Save profile
          </UButton>
        </div>
      </UCard>

      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Password</span>
        </template>
        <form class="space-y-4" @submit.prevent="changePassword">
          <UFormField label="Current password">
            <UInput
              v-model="currentPassword"
              type="password"
              class="w-full"
              autocomplete="current-password"
              required
            />
          </UFormField>
          <UFormField label="New password" hint="At least 8 characters">
            <UInput
              v-model="newPassword"
              type="password"
              class="w-full"
              autocomplete="new-password"
              :minlength="8"
              required
            />
          </UFormField>
          <UButton
            type="submit"
            :loading="savingPassword"
            icon="i-lucide-key-round"
          >
            Change password
          </UButton>
        </form>
      </UCard>
    </div>

    <UCard>
      <template #header>
        <span class="font-semibold text-sm">Domains</span>
      </template>
      <div v-if="domains.length" class="divide-y divide-default">
        <div
          v-for="domain in domains"
          :key="domain.uuid"
          class="flex items-center justify-between gap-3 py-2"
        >
          <span class="truncate">{{ domain.domain_name }}</span>
          <UBadge
            v-if="domain.is_admin"
            color="primary"
            variant="subtle"
            icon="i-lucide-shield-check"
          >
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
  </div>

  <div v-else class="p-8 text-center text-muted">
    <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
  </div>
</template>
