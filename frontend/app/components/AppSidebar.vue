<script setup lang="ts">
// The console sidebar: role-aware navigation (see #252), theme and
// session in the footer. Works on phones as a slideover automatically.

const { user, domains, isDomainAdmin, logout } = useAuth()
const colorMode = useColorMode()

function toggleColorMode() {
  colorMode.preference = colorMode.value === 'dark' ? 'light' : 'dark'
}

const links = computed(() => {
  const isAdmin = !!user.value?.is_admin
  const items: {
    label: string
    icon: string
    to: string
  }[] = []

  if (isAdmin) {
    items.push({ label: 'Overview', icon: 'i-lucide-layout-dashboard', to: '/dashboard' })
  }
  items.push(
    { label: 'Messages', icon: 'i-lucide-inbox', to: '/messages' },
    { label: 'Quarantine', icon: 'i-lucide-shield-alert', to: '/quarantine' },
  )
  if (isAdmin || isDomainAdmin.value) {
    items.push({ label: 'Reports', icon: 'i-lucide-bar-chart-3', to: '/reports' })
  }
  items.push({ label: 'Allow/block lists', icon: 'i-lucide-list-checks', to: '/policies' })
  if (isAdmin) {
    items.push(
      { label: 'Rules', icon: 'i-lucide-sliders-horizontal', to: '/symbols' },
      { label: 'Domains', icon: 'i-lucide-globe', to: '/domains' },
      { label: 'Users', icon: 'i-lucide-users', to: '/users' },
      { label: 'Nodes', icon: 'i-lucide-network', to: '/nodes' },
      { label: 'Mail log', icon: 'i-lucide-truck', to: '/transport' },
      { label: 'Notifications', icon: 'i-lucide-bell', to: '/notifications' },
      { label: 'Audit log', icon: 'i-lucide-scroll-text', to: '/audit' },
    )
  }
  items.push({ label: 'Account', icon: 'i-lucide-user-round', to: '/account' })
  return items
})
</script>

<template>
  <UDashboardSidebar collapsible>
    <template #header="{ collapsed }">
      <NuxtLink to="/" class="flex items-center gap-2 min-w-0">
        <UIcon name="i-lucide-mail-check" class="size-6 text-primary shrink-0" />
        <span v-if="!collapsed" class="font-semibold truncate">MailGuardian</span>
      </NuxtLink>
    </template>

    <template #default="{ collapsed }">
      <UNavigationMenu
        :collapsed="collapsed"
        orientation="vertical"
        :items="links"
      />
    </template>

    <template #footer="{ collapsed }">
      <div class="flex flex-col gap-1 w-full">
        <DomainSwitcher v-if="!collapsed" />
        <div class="flex items-center gap-1">
          <UTooltip text="Toggle light or dark theme">
            <UButton
              :square="collapsed"
              variant="ghost"
              color="neutral"
              aria-label="Toggle light or dark theme"
              @click="toggleColorMode"
            >
              <UIcon name="i-lucide-moon" class="dark:hidden" />
              <UIcon name="i-lucide-sun" class="hidden dark:block" />
            </UButton>
          </UTooltip>
          <UDropdownMenu
            v-if="user"
            :items="[[
              { label: user.email, disabled: true },
              { label: 'Account', icon: 'i-lucide-user-round', to: '/account' },
              { label: 'Sign out', icon: 'i-lucide-log-out', onSelect: logout },
            ]]"
          >
            <UButton
              variant="ghost"
              color="neutral"
              aria-label="Account menu"
              class="flex-1 min-w-0 justify-start"
            >
              <UIcon name="i-lucide-circle-user-round" class="shrink-0" />
              <span v-if="!collapsed" class="truncate">{{ user.email }}</span>
            </UButton>
          </UDropdownMenu>
          <UButton
            v-else
            to="/login"
            variant="ghost"
            color="neutral"
            icon="i-lucide-log-in"
            aria-label="Sign in"
          />
        </div>
        <p v-if="!collapsed && domains.length" class="text-xs text-muted truncate">
          {{ domains.length }} domain{{ domains.length === 1 ? '' : 's' }}
        </p>
      </div>
    </template>
  </UDashboardSidebar>
</template>
