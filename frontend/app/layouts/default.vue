<script setup lang="ts">
// The console shell (#252): dashboard group with sidebar + panel, the
// Ctrl/Cmd+K palette, and a navbar with the search trigger.

const { token, fetchMe } = useAuth()

if (token.value) {
  // The signed-in user and their domains drive the role-aware
  // navigation; SSR skips it (client fetch, no hydration mismatch).
  await useAsyncData('me', () => fetchMe(), { server: false, lazy: true })
}

// Ctrl/Cmd+K palette: pages by role, plus live message search — the
// backend matches sender, subject, recipient and queue id.
const { user, isDomainAdmin } = useAuth()

const pageGroups = computed(() => {
  const isAdmin = !!user.value?.is_admin
  const pages = [
    { label: 'Messages', icon: 'i-lucide-inbox', to: '/messages' },
    { label: 'Quarantine', icon: 'i-lucide-shield-alert', to: '/quarantine' },
    { label: 'Allow/block lists', icon: 'i-lucide-list-checks', to: '/policies' },
    { label: 'Account', icon: 'i-lucide-user-round', to: '/account' },
  ]
  if (isAdmin || isDomainAdmin.value) {
    pages.unshift({ label: 'Reports', icon: 'i-lucide-bar-chart-3', to: '/reports' })
  }
  if (isAdmin) {
    pages.unshift(
      { label: 'Overview', icon: 'i-lucide-layout-dashboard', to: '/dashboard' },
      { label: 'Rules', icon: 'i-lucide-sliders-horizontal', to: '/symbols' },
      { label: 'Domains', icon: 'i-lucide-globe', to: '/domains' },
      { label: 'Users', icon: 'i-lucide-users', to: '/users' },
      { label: 'Mail log', icon: 'i-lucide-truck', to: '/transport' },
      { label: 'Audit log', icon: 'i-lucide-scroll-text', to: '/audit' },
    )
  }
  return [
    {
      id: 'pages',
      label: 'Go to',
      items: pages,
    },
  ]
})

const messageGroups = [
  {
    id: 'messages',
    label: 'Messages',
    icon: 'i-lucide-inbox',
    search: async (query: string) => {
      if (!query || query.length < 2) return []
      try {
        const page = await apiFetch<{ items: { uuid: string; sender: string | null; subject: string | null }[] }>(
          '/api/v1/messages',
          { query: { search: query, limit: 8 } },
        )
        return page.items.map(m => ({
          label: m.subject || '(no subject)',
          suffix: m.sender || undefined,
          icon: 'i-lucide-mail',
          to: `/messages/${m.uuid}`,
        }))
      } catch {
        return []
      }
    },
  },
]

const searchGroups = computed(() => [...messageGroups, ...pageGroups.value])
</script>

<template>
  <UDashboardGroup>
    <!-- The keyboard comes first: the skip link leads the DOM. -->
    <a href="#main-content" class="skip-to-content text-sm font-semibold">Skip to content</a>
    <AppSidebar />

    <UDashboardPanel id="main" :min-size="60">
      <template #header>
        <UDashboardNavbar :ui="{ left: 'gap-3' }">
          <template #right>
            <UDashboardSearchButton collapsed />
          </template>
        </UDashboardNavbar>
      </template>

      <template #body>
        <!-- Content column: laptop density (5xl) widening in steps on big
             displays (#258) — the split view and tables get the room. -->
        <div id="main-content" tabindex="-1" class="p-4 sm:p-6 w-full max-w-5xl xl:max-w-6xl 2xl:max-w-7xl min-[2048px]:max-w-[1440px] mx-auto focus:outline-none">
          <slot />
        </div>
      </template>
    </UDashboardPanel>

    <UDashboardSearch
      :groups="searchGroups"
      placeholder="Search pages, senders, recipients, queue ids…"
    />
  </UDashboardGroup>
</template>
