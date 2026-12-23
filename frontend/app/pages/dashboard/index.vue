<script setup lang="ts">
import type {
  HourPoint,
  QueueEntry,
  QueuePage,
  StatsSummary,
  SystemStatus,
  VerdictBreakdown,
  VolumePoint,
} from '~/types/api'

useHead({ title: 'Overview — MailGuardian' })

const toast = useToast()

const { data: system, pending: systemPending, status: systemStatus } = await useAsyncData<SystemStatus>(
  'dashboard-system',
  () => apiFetch<SystemStatus>('/api/v1/dashboard/system'),
  { server: false, lazy: true },
)

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const systemLoading = computed(() => systemPending.value || systemStatus.value === 'idle')

const { data: summary } = await useAsyncData<StatsSummary>(
  'dashboard-summary',
  () => apiFetch<StatsSummary>('/api/v1/stats/summary'),
  { server: false, lazy: true },
)

const { data: hourly } = await useAsyncData<HourPoint[]>(
  'dashboard-hourly',
  () => apiFetch<HourPoint[]>('/api/v1/stats/hourly', { query: { hours: 24 } }),
  { server: false, lazy: true },
)

const { data: volumes } = await useAsyncData<VolumePoint[]>(
  'dashboard-volumes',
  () => apiFetch<VolumePoint[]>('/api/v1/stats/volumes', { query: { days: 7 } }),
  { server: false, lazy: true },
)

const { data: queue, refresh: refreshQueue } = await useAsyncData<QueuePage>(
  'dashboard-queue',
  () => apiFetch<QueuePage>('/api/v1/dashboard/queue'),
  { server: false, lazy: true },
)

function serviceIcon(name: string) {
  if (name === 'rspamd') return 'i-lucide-radar'
  if (name === 'postfix') return 'i-lucide-send'
  if (name === 'redis') return 'i-lucide-database'
  if (name === 'clamav') return 'i-lucide-virus'
  return 'i-lucide-server'
}

function upColor(up: boolean | null) {
  return up === true ? 'success' : up === false ? 'error' : 'neutral'
}

// Problems first (#232 note): a down service outranks an up one in
// reading order, unknowns sit between.
const orderedServices = computed(() => {
  const rank = (up: boolean | null) => (up === false ? 0 : up === null ? 1 : 2)
  return [...(system.value?.services ?? [])].sort(
    (a, b) => rank(a.up) - rank(b.up),
  )
})

// The verdict breakdown rides beside the volumes; every count links to
// the filtered message list.
const { data: verdicts } = await useAsyncData<VerdictBreakdown[]>(
  'dashboard-verdicts',
  () => apiFetch<VerdictBreakdown[]>('/api/v1/stats/verdicts', { query: { days: 7 } }),
  { server: false, lazy: true },
)

const verdictTotal = computed(() =>
  (verdicts.value || []).reduce((sum, v) => sum + v.count, 0),
)

function fmtHour(iso: string) {
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit' })
}

const hourlyMax = computed(() =>
  Math.max(1, ...(hourly.value || []).map(p => p.total)),
)
const volumeMax = computed(() =>
  Math.max(1, ...(volumes.value || []).map(p => p.total)),
)

// First/last bucket labels for the chart axes. Indexing is unchecked in
// templates (noUncheckedIndexedAccess), so read the ends here.
const hourlyFirst = computed(() => hourly.value?.[0]?.hour ?? '')
const hourlyLast = computed(() => {
  const points = hourly.value ?? []
  return points[points.length - 1]?.hour ?? ''
})
const volumesFirst = computed(() => volumes.value?.[0]?.date ?? '')
const volumesLast = computed(() => {
  const points = volumes.value ?? []
  return points[points.length - 1]?.date ?? ''
})

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

function fmtSize(size: number) {
  if (size > 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  if (size > 1024) return `${(size / 1024).toFixed(1)} kB`
  return `${size} B`
}

// --- queue actions ---------------------------------------------------------
const confirmDelete = ref<QueueEntry | null>(null)
const deleting = ref(false)
const busyId = ref<string | null>(null)

async function act(entry: QueueEntry, action: 'hold' | 'release' | 'requeue') {
  busyId.value = entry.queue_id
  try {
    await apiFetch(`/api/v1/dashboard/queue/${entry.queue_id}/${action}`, {
      method: 'POST',
    })
    toast.add({ title: `Queue entry ${action}d`, color: 'success' })
    await refreshQueue()
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || `${action} failed`, color: 'error' })
  } finally {
    busyId.value = null
  }
}

async function deleteEntry() {
  if (!confirmDelete.value) return
  deleting.value = true
  try {
    await apiFetch(
      `/api/v1/dashboard/queue/${confirmDelete.value.queue_id}/delete`,
      { method: 'POST' },
    )
    toast.add({ title: 'Queue entry deleted', color: 'success' })
    confirmDelete.value = null
    await refreshQueue()
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Delete failed', color: 'error' })
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Dashboard</h1>
      <UButton
        icon="i-lucide-refresh-cw"
        variant="ghost"
        color="neutral"
        @click="refreshQueue()"
      >
        Refresh queue
      </UButton>
    </div>

    <!-- Services: problems first -->
    <div v-if="systemLoading" class="text-center text-muted py-4">
      <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
    </div>
    <div v-else class="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
      <UCard v-for="service in orderedServices" :key="service.name">
        <div class="flex items-start justify-between gap-2">
          <div class="flex items-center gap-2 min-w-0">
            <UIcon :name="serviceIcon(service.name)" class="size-5 text-primary shrink-0" />
            <span class="font-semibold capitalize truncate">{{ service.name }}</span>
          </div>
          <UBadge :color="upColor(service.up)" variant="subtle">
            {{ service.up === true ? 'up' : service.up === false ? 'down' : 'unknown' }}
          </UBadge>
        </div>
        <p class="text-xs text-muted mt-2 truncate">
          {{ service.version || service.detail || '—' }}
        </p>
      </UCard>
    </div>

    <!-- Load + summary: every number links to its filtered list -->
    <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <UCard>
        <p class="text-xs uppercase text-muted font-semibold mb-2">Load averages</p>
        <div class="flex gap-4">
          <span v-for="(value, key) in system?.load || {}" :key="key" class="text-sm">
            <span class="text-muted">{{ key }}m</span>
            <span class="font-semibold tabular-nums ml-1">{{ value.toFixed(2) }}</span>
          </span>
        </div>
      </UCard>
      <NuxtLink to="/messages" class="block rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
        <UCard :ui="{ body: 'h-full' }" class="h-full hover:border-accented transition-colors">
          <p class="text-xs uppercase text-muted font-semibold mb-2">Messages today</p>
          <p class="text-2xl font-bold tabular-nums">{{ summary?.messages_today ?? '—' }}</p>
          <p class="text-xs text-muted mt-1">{{ summary?.messages_total ?? 0 }} total</p>
        </UCard>
      </NuxtLink>
      <NuxtLink to="/quarantine" class="block rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
        <UCard :ui="{ body: 'h-full' }" class="h-full hover:border-accented transition-colors">
          <p class="text-xs uppercase text-muted font-semibold mb-2">Quarantined today</p>
          <p class="text-2xl font-bold text-warning tabular-nums">
            {{ summary?.quarantined_today ?? '—' }}
          </p>
          <p class="text-xs text-muted mt-1">{{ summary?.quarantined_total ?? 0 }} total</p>
        </UCard>
      </NuxtLink>
      <NuxtLink to="/messages?verdict=reject" class="block rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
        <UCard :ui="{ body: 'h-full' }" class="h-full hover:border-accented transition-colors">
          <p class="text-xs uppercase text-muted font-semibold mb-2">Rejected (all time)</p>
          <p class="text-2xl font-bold text-error tabular-nums">
            {{ summary?.block_listed_total ?? '—' }}
          </p>
          <p class="text-xs text-muted mt-1">
            {{ summary?.allow_listed_total ?? 0 }} allow-listed all-time
          </p>
        </UCard>
      </NuxtLink>
    </div>

    <!-- Verdict breakdown: each row links to the filtered list -->
    <UCard v-if="verdictTotal > 0">
      <template #header>
        <span class="font-semibold text-sm">Verdict breakdown (7 days)</span>
      </template>
      <div class="space-y-2">
        <NuxtLink
          v-for="entry in verdicts || []"
          :key="entry.verdict || 'null'"
          :to="entry.verdict ? `/messages?verdict=${entry.verdict}` : '/messages'"
          class="flex items-center justify-between text-sm group"
        >
          <span>{{ verdictLabel(entry.verdict) }}</span>
          <span class="text-muted tabular-nums">
            {{ entry.count }}
            <UIcon name="i-lucide-arrow-up-right" class="size-3.5 inline opacity-0 group-hover:opacity-100 transition-opacity" />
          </span>
        </NuxtLink>
      </div>
    </UCard>

    <!-- Processing charts -->
    <div class="grid gap-4 lg:grid-cols-2">
      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Messages per hour (24h)</span>
        </template>
        <div class="flex items-end gap-1 h-32">
          <div
            v-for="point in hourly || []"
            :key="point.hour"
            class="flex-1 bg-primary/70 rounded-t transition-all"
            :style="{ height: `${Math.max(2, (point.total / hourlyMax) * 100)}%` }"
            :title="`${new Date(point.hour).toLocaleString()}: ${point.total}`"
          />
        </div>
        <div class="flex justify-between text-xs text-muted mt-2">
          <span>{{ hourlyFirst ? fmtHour(hourlyFirst) : '' }}</span>
          <span>{{ hourlyLast ? fmtHour(hourlyLast) : '' }}</span>
        </div>
      </UCard>

      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Messages per day (7d)</span>
        </template>
        <div class="flex items-end gap-2 h-32">
          <div
            v-for="point in volumes || []"
            :key="point.date"
            class="flex-1 rounded-t overflow-hidden flex flex-col justify-end transition-all"
            :style="{ height: `${Math.max(2, (point.total / volumeMax) * 100)}%` }"
            :title="`${point.date}: ${point.total} (${point.quarantine} quarantined, ${point.reject} rejected)`"
          >
            <div class="bg-error h-[12%] min-h-[2px]" />
            <div class="bg-warning h-[12%] min-h-[2px]" />
            <div class="bg-primary/70 flex-1" />
          </div>
        </div>
        <div class="flex justify-between text-xs text-muted mt-2">
          <span>{{ volumesFirst }}</span>
          <span>{{ volumesLast }}</span>
        </div>
      </UCard>
    </div>

    <!-- Postfix queue -->
    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <template #header>
        <div class="flex items-center gap-2">
          <span class="font-semibold text-sm">Postfix queue</span>
          <UBadge v-if="queue" variant="subtle" :color="queue.items.length ? 'warning' : 'success'">
            {{ queue.items.length }}
          </UBadge>
        </div>
      </template>

      <div v-if="queue && !queue.available" class="p-8 text-center text-muted">
        postqueue is unavailable on this host.
      </div>

      <div v-else-if="queue && queue.items.length === 0" class="p-8 text-center text-muted">
        The mail queue is empty.
      </div>

      <div v-else class="divide-y divide-default">
        <div
          v-for="entry in queue?.items || []"
          :key="entry.queue_id"
          class="grid grid-cols-12 gap-2 px-4 py-3 hover:bg-elevated transition-colors items-center"
        >
          <div class="col-span-12 sm:col-span-2 text-sm font-mono truncate">
            {{ entry.queue_id }}
          </div>
          <div class="col-span-6 sm:col-span-1">
            <UBadge :color="entry.queue_name === 'hold' ? 'warning' : 'neutral'" variant="subtle">
              {{ entry.queue_name }}
            </UBadge>
          </div>
          <div class="col-span-6 sm:col-span-3 text-sm text-muted truncate">
            {{ fmtDate(entry.arrival_time) }} · {{ fmtSize(entry.message_size) }}
          </div>
          <div class="col-span-12 sm:col-span-3 text-sm truncate">
            {{ entry.sender }}
            <p class="text-xs text-muted truncate">
              → {{ entry.recipients.map(r => r.address).join(', ') }}
              <span v-if="entry.recipients[0]?.delay_reason" class="text-error">
                ({{ entry.recipients[0].delay_reason }})
              </span>
            </p>
          </div>
          <div class="col-span-12 sm:col-span-3 flex sm:justify-end gap-1">
            <UButton
              v-if="entry.queue_name === 'hold'"
              variant="ghost"
              color="neutral"
              icon="i-lucide-play"
              aria-label="Release from hold"
              :loading="busyId === entry.queue_id"
              @click="act(entry, 'release')"
            />
            <UButton
              v-else
              variant="ghost"
              color="neutral"
              icon="i-lucide-pause"
              aria-label="Hold"
              :loading="busyId === entry.queue_id"
              @click="act(entry, 'hold')"
            />
            <UButton
              variant="ghost"
              color="neutral"
              icon="i-lucide-rotate-ccw"
              aria-label="Requeue"
              :loading="busyId === entry.queue_id"
              @click="act(entry, 'requeue')"
            />
            <UButton
              variant="ghost"
              color="error"
              icon="i-lucide-trash-2"
              aria-label="Delete"
              @click="confirmDelete = entry"
            />
          </div>
        </div>
      </div>
    </UCard>

    <UModal
      :open="confirmDelete !== null"
      title="Delete queued message?"
      @update:open="(value: boolean) => !value && (confirmDelete = null)"
    >
      <template #body>
        <p class="text-sm text-muted">
          Queue entry <code>{{ confirmDelete?.queue_id }}</code> will be removed from
          the Postfix queue. This cannot be undone.
        </p>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 w-full">
          <UButton variant="ghost" color="neutral" @click="confirmDelete = null">
            Cancel
          </UButton>
          <UButton
            color="error"
            icon="i-lucide-trash-2"
            :loading="deleting"
            @click="deleteEntry"
          >
            Delete from queue
          </UButton>
        </div>
      </template>
    </UModal>
  </div>
</template>
