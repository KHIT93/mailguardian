<script setup lang="ts">
import type {
  CountryStats,
  DomainStats,
  SymbolStats,
  VerdictBreakdown,
  VolumePoint,
} from '~/types/api'

useHead({ title: 'Reports — MailGuardian' })

const windowDays = ref(7)

const query = computed(() => ({ days: windowDays.value }))

const { data: volumes, pending, status } = await useAsyncData<VolumePoint[]>(
  'report-volumes',
  () => apiFetch<VolumePoint[]>('/api/v1/stats/volumes', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const loading = computed(() => pending.value || status.value === 'idle')
const { data: verdicts } = await useAsyncData<VerdictBreakdown[]>(
  'report-verdicts',
  () => apiFetch<VerdictBreakdown[]>('/api/v1/stats/verdicts', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)
const { data: symbols } = await useAsyncData<SymbolStats[]>(
  'report-symbols',
  () => apiFetch<SymbolStats[]>('/api/v1/stats/symbols', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)
const { data: domains } = await useAsyncData<DomainStats[]>(
  'report-domains',
  () => apiFetch<DomainStats[]>('/api/v1/stats/domains', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)
// Sender geography (#235): empty while local GeoIP is off — the card
// simply stays hidden instead of showing an empty frame.
const { data: countries } = await useAsyncData<CountryStats[]>(
  'report-countries',
  () => apiFetch<CountryStats[]>('/api/v1/stats/countries', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)

const volumeMax = computed(() =>
  Math.max(1, ...(volumes.value || []).map(p => p.total)),
)
const verdictTotal = computed(() =>
  (verdicts.value || []).reduce((sum, v) => sum + v.count, 0),
)
const symbolMax = computed(() =>
  Math.max(1, ...(symbols.value || []).map(s => s.count)),
)
const countryMax = computed(() =>
  Math.max(1, ...(countries.value || []).map(c => c.count)),
)

// Bar colors follow the verdict language (#251): neutral for clean mail,
// amber/violet/red for the exceptions.
const verdictBarColor: Record<string, string> = {
  deliver: 'bg-neutral',
  add_header: 'bg-warning',
  quarantine: 'bg-secondary',
  reject: 'bg-error',
}

function fmtDate(value: string) {
  return new Date(`${value}T00:00:00Z`).toLocaleDateString()
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Reports</h1>
      <USelect
        v-model="windowDays"
        :items="[
          { label: 'Last 7 days', value: 7 },
          { label: 'Last 30 days', value: 30 },
          { label: 'Last 90 days', value: 90 },
        ]"
        class="w-44"
      />
    </div>

    <!-- Volumes over time -->
    <UCard>
      <template #header>
        <span class="font-semibold text-sm">Volumes over time</span>
      </template>
      <div v-if="loading" class="h-32 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline mt-10" />
      </div>
      <div v-else class="space-y-3">
        <div class="flex items-end gap-1 h-32">
          <div
            v-for="point in volumes || []"
            :key="point.date"
            class="flex-1 rounded-t overflow-hidden flex flex-col justify-end"
            :style="{ height: `${Math.max(2, (point.total / volumeMax) * 100)}%` }"
            :title="`${point.date}: ${point.total} — ${point.quarantine} quarantined, ${point.reject} rejected, ${point.add_header} flagged, ${point.deliver} delivered`"
          >
            <div class="bg-error" :style="{ height: `${(point.reject / Math.max(1, point.total)) * 100}%` }" />
            <div class="bg-secondary" :style="{ height: `${(point.quarantine / Math.max(1, point.total)) * 100}%` }" />
            <div class="bg-warning" :style="{ height: `${(point.add_header / Math.max(1, point.total)) * 100}%` }" />
            <div class="bg-neutral flex-1" />
          </div>
        </div>
        <div class="flex flex-wrap gap-4 text-xs text-muted">
          <span class="flex items-center gap-1.5"><span class="size-2.5 rounded-full bg-neutral inline-block" /> Delivered</span>
          <span class="flex items-center gap-1.5"><span class="size-2.5 rounded-full bg-warning inline-block" /> Marked as spam</span>
          <span class="flex items-center gap-1.5"><span class="size-2.5 rounded-full bg-secondary inline-block" /> Quarantined</span>
          <span class="flex items-center gap-1.5"><span class="size-2.5 rounded-full bg-error inline-block" /> Rejected</span>
        </div>
      </div>
    </UCard>

    <div class="grid gap-4 lg:grid-cols-2">
      <!-- Verdict breakdown -->
      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Verdict breakdown</span>
        </template>
        <div v-if="verdictTotal === 0" class="py-8 text-center text-muted">
          No messages in this window.
        </div>
        <div v-else class="space-y-2">
          <div v-for="entry in verdicts || []" :key="entry.verdict || 'null'">
            <div class="flex items-center justify-between text-sm mb-1">
              <span>{{ verdictLabel(entry.verdict) }}</span>
              <span class="text-muted tabular-nums">
                {{ entry.count }} ({{ ((entry.count / verdictTotal) * 100).toFixed(1) }}%)
              </span>
            </div>
            <div class="h-2.5 rounded-full bg-default overflow-hidden">
              <div
                class="h-full rounded-full"
                :class="verdictBarColor[entry.verdict || ''] || 'bg-neutral'"
                :style="{ width: `${(entry.count / verdictTotal) * 100}%` }"
              />
            </div>
          </div>
        </div>
      </UCard>

      <!-- Verdict reasons: top symbols -->
      <UCard>
        <template #header>
          <span class="font-semibold text-sm">Verdict reasons — top symbols</span>
        </template>
        <div v-if="!symbols || symbols.length === 0" class="py-8 text-center text-muted">
          No symbol results in this window.
        </div>
        <div v-else class="divide-y divide-default">
          <div
            v-for="entry in symbols"
            :key="entry.symbol"
            class="flex items-center gap-3 py-2"
          >
            <div class="w-24 shrink-0">
              <div class="h-2.5 rounded-full bg-default overflow-hidden">
                <div
                  class="h-full rounded-full bg-primary"
                  :style="{ width: `${(entry.count / symbolMax) * 100}%` }"
                />
              </div>
            </div>
            <code class="text-sm flex-1 truncate">{{ entry.symbol }}</code>
            <span class="text-sm text-muted tabular-nums">{{ entry.count }}×</span>
            <UBadge
              :color="entry.total_score >= 0 ? 'error' : 'success'"
              variant="subtle"
              class="tabular-nums"
            >
              {{ entry.total_score >= 0 ? '+' : '' }}{{ entry.total_score.toFixed(1) }}
            </UBadge>
          </div>
        </div>
      </UCard>
    </div>

    <!-- Where mail came from (only when local GeoIP answers, #235) -->
    <UCard v-if="countries && countries.length > 0">
      <template #header>
        <span class="font-semibold text-sm">Where mail came from</span>
      </template>
      <div class="divide-y divide-default">
        <div
          v-for="entry in countries"
          :key="entry.country"
          class="flex items-center gap-3 py-2"
        >
          <div class="w-24 shrink-0">
            <div class="h-2.5 rounded-full bg-default overflow-hidden">
              <div
                class="h-full rounded-full bg-primary"
                :style="{ width: `${(entry.count / countryMax) * 100}%` }"
              />
            </div>
          </div>
          <span class="text-sm font-mono flex-1">{{ entry.country }}</span>
          <span class="text-sm text-muted tabular-nums">{{ entry.count }} messages</span>
        </div>
      </div>
    </UCard>

    <!-- Per-domain views -->
    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <template #header>
        <span class="font-semibold text-sm">Per-domain</span>
      </template>
      <div v-if="!domains || domains.length === 0" class="p-8 text-center text-muted">
        No mail domains configured.
      </div>
      <div v-else class="divide-y divide-default">
        <NuxtLink
          v-for="domain in domains"
          :key="domain.domain_uuid"
          :to="`/messages?domain_uuid=${domain.domain_uuid}`"
          class="grid grid-cols-12 gap-2 px-4 py-3 hover:bg-elevated transition-colors items-center"
        >
          <div class="col-span-6 sm:col-span-5 text-sm truncate">
            {{ domain.domain_name }}
          </div>
          <div class="col-span-3 sm:col-span-3 text-sm text-muted text-right tabular-nums">
            {{ domain.total }} messages
          </div>
          <div class="col-span-3 sm:col-span-3 text-right">
            <UBadge :color="domain.quarantined ? 'warning' : 'neutral'" variant="subtle">
              {{ domain.quarantined }} quarantined
            </UBadge>
          </div>
          <div class="col-span-12 sm:col-span-1 flex sm:justify-end">
            <UIcon name="i-lucide-arrow-up-right" class="size-4 text-muted" />
          </div>
        </NuxtLink>
      </div>
    </UCard>
  </div>
</template>
