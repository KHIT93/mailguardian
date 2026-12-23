<script setup lang="ts">
// Domain switcher for people with several domains (#252): picks the
// domain list pages are filtered by. Global admins choose from all
// domains, members from theirs.

const { user, domains } = useAuth()

const available = ref<{ uuid: string; name: string }[]>([])

const isAdmin = computed(() => !!user.value?.is_admin)

// Admins may switch between every domain; everyone else only theirs.
watchEffect(async () => {
  if (!user.value) return
  if (isAdmin.value) {
    try {
      const all = await apiFetch<{ uuid: string; name: string }[]>('/api/v1/domains')
      available.value = all.map(d => ({ uuid: d.uuid, name: d.name }))
    } catch {
      available.value = []
    }
  } else {
    available.value = domains.value.map(d => ({ uuid: d.uuid, name: d.domain_name }))
  }
})

const selectedUuid = useCookie<string | null>('mg_domain_uuid', { maxAge: 60 * 60 * 24 * 7 })
const selected = computed(
  () => available.value.find(d => d.uuid === selectedUuid.value) || null,
)

const listPages = ['/messages', '/quarantine', '/reports']

function pick(uuid: string | null) {
  selectedUuid.value = uuid
  const route = useRoute()
  if (listPages.includes(route.path)) {
    // The filter moves into the URL so it is shareable and survives
    // reloads; pages read it back as their domain filter.
    navigateTo({
      path: route.path,
      query: { ...route.query, ...(uuid ? { domain_uuid: uuid } : { domain_uuid: undefined }) },
    })
  }
}
</script>

<template>
  <UDropdownMenu
    v-if="available.length > 1"
    :items="[[
      { label: 'All domains', icon: 'i-lucide-globe', onSelect: () => pick(null) },
      ...available.map(d => ({
        label: d.name,
        icon: d.uuid === selectedUuid ? 'i-lucide-check' : 'i-lucide-circle-dot',
        onSelect: () => pick(d.uuid),
      })),
    ]]"
  >
    <UButton
      variant="outline"
      color="neutral"
      icon="i-lucide-building-2"
      class="w-full justify-between"
      trailing-icon="i-lucide-chevrons-up-down"
    >
      <span class="truncate">{{ selected?.name || 'All domains' }}</span>
    </UButton>
  </UDropdownMenu>
</template>
