<script setup lang="ts">
import type { TransportPage } from '~/types/api'
import type { BadgeColor } from '~/types/ui'

useHead({ title: 'Transport log — MailGuardian' })

const queueId = ref('')
const event = ref('')
const offset = ref(0)
const limit = 50

const query = computed(() => ({
  ...(queueId.value ? { queue_id: queueId.value } : {}),
  ...(event.value ? { event: event.value } : {}),
  limit,
  offset: offset.value,
}))

const { data: page, pending, status, refresh } = await useAsyncData<TransportPage>(
  'transport-log',
  () => apiFetch<TransportPage>('/api/v1/transport-log', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const loading = computed(() => pending.value || status.value === 'idle')

watchDebounced(queueId, () => (offset.value = 0), { debounce: 300 })

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

function eventColor(name: string): BadgeColor {
  if (['bounced', 'deferred', 'reject'].some(w => name.includes(w))) return 'error'
  if (['released', 'sent', 'delivered'].some(w => name.includes(w))) return 'success'
  return 'neutral'
}

const hasPrev = computed(() => offset.value > 0)
const hasNext = computed(() => !!page.value && offset.value + limit < page.value.total)
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Transport log</h1>
      <UInput
        v-model="queueId"
        placeholder="Postfix queue id…"
        icon="i-lucide-hash"
        class="w-56 font-mono"
      />
      <UInput
        v-model="event"
        placeholder="Event (sent, deferred…)"
        icon="i-lucide-filter"
        class="w-56"
      />
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <div v-if="loading" class="p-8 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
      </div>

      <div v-else-if="!page || page.items.length === 0" class="p-8 text-center text-muted">
        No relay attempts recorded yet.
      </div>

      <div v-else class="divide-y divide-default">
        <div
          class="hidden sm:grid grid-cols-12 gap-2 px-4 py-2 text-xs font-semibold text-muted uppercase"
        >
          <div class="col-span-2">When</div>
          <div class="col-span-2">Event</div>
          <div class="col-span-2">Queue</div>
          <div class="col-span-5">Detail</div>
          <div class="col-span-1 text-right">Message</div>
        </div>
        <div
          v-for="entry in page.items"
          :key="entry.occurred_at + (entry.postfix_queue_id || '') + entry.event"
          class="grid grid-cols-12 gap-2 px-4 py-2.5 hover:bg-elevated transition-colors items-center"
        >
          <div class="col-span-4 sm:col-span-2 text-sm text-muted truncate">
            {{ fmtDate(entry.occurred_at) }}
          </div>
          <div class="col-span-8 sm:col-span-2">
            <UBadge :color="eventColor(entry.event)" variant="subtle">
              {{ entry.event }}
            </UBadge>
          </div>
          <div class="col-span-6 sm:col-span-2 text-sm font-mono text-muted truncate">
            {{ entry.postfix_queue_id || '—' }}
          </div>
          <div class="col-span-6 sm:col-span-5 text-sm text-muted truncate">
            {{ entry.detail || '' }}
          </div>
          <div class="col-span-12 sm:col-span-1 text-right">
            <UButton
              v-if="entry.message_uuid"
              variant="ghost"
              color="neutral"
              icon="i-lucide-arrow-up-right"
              :to="`/messages/${entry.message_uuid}`"
              aria-label="Open message"
            />
            <span v-else class="text-muted text-sm">—</span>
          </div>
        </div>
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
