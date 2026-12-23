<script setup lang="ts">
const { token, user, logout } = useAuth()

const config = useRuntimeConfig()
if (token.value) {
  const { data: me } = await useFetch<{ user: { id: number; email: string; is_admin: boolean } }>(
    '/api/v1/auth/me',
    {
      baseURL: config.public.apiBase,
      headers: { Authorization: `Bearer ${token.value}` },
      server: false,
      lazy: true,
    },
  )
  watchEffect(() => {
    if (me.value) user.value = me.value.user
  })
}

const colorMode = useColorMode()

function toggleColorMode() {
  colorMode.preference = colorMode.value === 'dark' ? 'light' : 'dark'
}
</script>

<template>
  <div class="min-h-screen bg-default text-default">
    <header class="border-b border-default bg-default sticky top-0 z-10">
      <UContainer class="flex items-center justify-between h-14">
        <NuxtLink to="/" class="font-semibold flex items-center gap-2">
          <UIcon name="i-lucide-mail-check" class="size-5 text-primary" />
          MailGuardian
        </NuxtLink>
        <nav class="flex flex-wrap items-center gap-1">
          <UButton
            to="/dashboard"
            variant="ghost"
            color="neutral"
            icon="i-lucide-layout-dashboard"
          >
            Dashboard
          </UButton>
          <UButton to="/messages" variant="ghost" color="neutral" icon="i-lucide-inbox">
            Messages
          </UButton>
          <UButton
            to="/quarantine"
            variant="ghost"
            color="neutral"
            icon="i-lucide-shield-alert"
          >
            Quarantine
          </UButton>
          <UButton
            to="/reports"
            variant="ghost"
            color="neutral"
            icon="i-lucide-bar-chart-3"
          >
            Reports
          </UButton>
          <UButton
            to="/policies"
            variant="ghost"
            color="neutral"
            icon="i-lucide-sliders-horizontal"
          >
            Policies
          </UButton>
          <UButton
            to="/audit"
            variant="ghost"
            color="neutral"
            icon="i-lucide-scroll-text"
          >
            Audit
          </UButton>
          <UButton
            to="/transport"
            variant="ghost"
            color="neutral"
            icon="i-lucide-truck"
          >
            Transport
          </UButton>
          <UButton
            to="/symbols"
            variant="ghost"
            color="neutral"
            icon="i-lucide-list"
          >
            Symbols
          </UButton>
          <template v-if="token">
            <span class="text-muted text-sm hidden sm:inline mx-2">{{ user?.email }}</span>
            <UTooltip text="Toggle theme">
              <UButton
                variant="ghost"
                color="neutral"
                aria-label="Toggle light or dark theme"
                @click="toggleColorMode"
              >
                <UIcon name="i-lucide-moon" class="dark:hidden" />
                <UIcon name="i-lucide-sun" class="hidden dark:block" />
              </UButton>
            </UTooltip>
            <UButton
              variant="ghost"
              color="neutral"
              icon="i-lucide-log-out"
              aria-label="Sign out"
              @click="logout"
            />
          </template>
          <UButton v-else to="/login" variant="ghost" color="neutral" icon="i-lucide-log-in">
            Sign in
          </UButton>
        </nav>
      </UContainer>
    </header>
    <UContainer class="py-6">
      <slot />
    </UContainer>
  </div>
</template>
