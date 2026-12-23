<script setup lang="ts">
import type { MessagePage } from '~/types/api'

useHead({ title: 'Messages — MailGuardian' })

const route = useRoute()
const verdict = ref<string>((route.query.verdict as string) || 'all')
const search = ref<string>((route.query.search as string) || '')
const domainUuid = ref<string>((route.query.domain_uuid as string) || '')
const offset = ref(0)
const limit = 25

const query = computed(() => ({
  ...(verdict.value !== 'all' ? { verdict: verdict.value } : {}),
  ...(search.value ? { search: search.value } : {}),
  ...(domainUuid.value ? { domain_uuid: domainUuid.value } : {}),
  limit,
  offset: offset.value,
}))

const { data: page, pending, status, refresh } = await useAsyncData<MessagePage>(
  'messages',
  () => apiFetch<MessagePage>('/api/v1/messages', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)

const { user } = useAuth()

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const loading = computed(() => pending.value || status.value === 'idle')

watchDebounced(search, () => (offset.value = 0), { debounce: 300 })

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

const hasPrev = computed(() => offset.value > 0)
const hasNext = computed(() => !!page.value && offset.value + limit < page.value.total)
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Messages</h1>
      <UBadge v-if="domainUuid" color="primary" variant="subtle">
        filtered domain
        <NuxtLink to="/messages" class="ml-1">
          <UIcon name="i-lucide-x" class="size-3.5 inline" />
        </NuxtLink>
      </UBadge>
      <USelect
        v-model="verdict"
        :items="[
          { label: 'All verdicts', value: 'all' },
          { label: 'Delivered', value: 'deliver' },
          { label: 'Marked as spam', value: 'add_header' },
          { label: 'Quarantined', value: 'quarantine' },
          { label: 'Rejected', value: 'reject' },
        ]"
        class="w-44"
        @update:model-value="offset = 0"
      />
      <UInput
        v-model="search"
        placeholder="Search sender or subject…"
        icon="i-lucide-search"
        class="w-64"
      />
    </div>

    <!-- Learning feedback is an admin-facing operational signal: the
         endpoint is admin-only, so members never see the strip. -->
    <LearnFeedback v-if="user?.is_admin" />

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <div v-if="loading" class="p-8 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
      </div>

      <div v-else-if="!page || page.items.length === 0" class="p-8 text-center text-muted">
        No messages registered yet.
      </div>

      <div v-else class="divide-y divide-default">
        <div class="hidden sm:grid grid-cols-12 gap-2 px-4 py-2 text-xs font-semibold text-muted uppercase">
          <div class="col-span-3">Received</div>
          <div class="col-span-3">Sender</div>
          <div class="col-span-3">Subject</div>
          <div class="col-span-2">Verdict</div>
          <div class="col-span-1 text-right">Score</div>
        </div>

        <NuxtLink
          v-for="m in page.items"
          :key="m.uuid"
          :to="`/messages/${m.uuid}`"
          class="grid grid-cols-12 gap-2 px-4 py-3 hover:bg-elevated transition-colors"
        >
          <div class="col-span-3 text-sm text-muted truncate">{{ fmtDate(m.received_at) }}</div>
          <div class="col-span-3 text-sm truncate">{{ m.sender }}</div>
          <div class="col-span-3 text-sm truncate">{{ m.subject || '—' }}</div>
          <div class="col-span-2 flex items-center gap-1">
            <VerdictBadge :verdict="m.verdict" />
            <UBadge
              v-if="m.allow_listed"
              color="success"
              variant="subtle"
              icon="i-lucide-check"
            >
              allow-listed
            </UBadge>
            <UBadge
              v-if="m.block_listed"
              color="error"
              variant="subtle"
              icon="i-lucide-ban"
            >
              block-listed
            </UBadge>
            <UBadge
              v-if="m.learned"
              :color="m.learned === 'spam' ? 'error' : 'success'"
              variant="subtle"
              class="ml-1"
            >
              learned {{ m.learned }}
            </UBadge>
          </div>
          <div class="col-span-1 text-sm text-right text-muted tabular-nums">
            {{ m.score !== null && m.score !== undefined ? m.score.toFixed(1) : '—' }}
          </div>
        </NuxtLink>
      </div>

      <div
        v-if="page && page.total > limit"
        class="flex items-center justify-between border-t border-default px-4 py-2 text-sm text-muted"
      >
        <span>{{ offset + 1 }}–{{ Math.min(offset + limit, page.total) }} of {{ page.total }}</span>
        <div class="flex gap-1">
          <UButton
            :disabled="!hasPrev"
            variant="ghost"
            color="neutral"
            icon="i-lucide-chevron-left"
            aria-label="Previous page"
            @click="offset = Math.max(0, offset - limit); refresh()"
          />
          <UButton
            :disabled="!hasNext"
            variant="ghost"
            color="neutral"
            icon="i-lucide-chevron-right"
            aria-label="Next page"
            @click="offset = offset + limit; refresh()"
          />
        </div>
      </div>
    </UCard>
  </div>
</template>
