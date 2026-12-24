<script setup lang="ts">
import type { MetricRead, SymbolGroup } from '~/types/api'

useHead({ title: 'Rules — MailGuardian' })

const { data: groups, pending, status } = await useAsyncData<SymbolGroup[]>(
  'symbols',
  () => apiFetch<SymbolGroup[]>('/api/v1/symbols'),
  { server: false, lazy: true },
)

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const loading = computed(() => pending.value || status.value === 'idle')

const { data: metric } = await useAsyncData<MetricRead>(
  'metric',
  () => apiFetch<MetricRead>('/api/v1/symbols/thresholds'),
  { server: false, lazy: true },
)

const search = ref('')

interface FlatSymbol {
  group: string
  symbol: string
  weight: number
  description: string | null
}

const flat = computed<FlatSymbol[]>(() =>
  (groups.value || []).flatMap(g =>
    g.rules.map(r => ({ group: g.group, symbol: r.symbol, weight: r.weight, description: r.description })),
  ),
)

const filtered = computed(() => {
  const needle = search.value.trim().toLowerCase()
  if (!needle) return flat.value
  return flat.value.filter(
    s =>
      s.symbol.toLowerCase().includes(needle)
      || (s.description || '').toLowerCase().includes(needle)
      || s.group.toLowerCase().includes(needle),
  )
})

function weightColor(weight: number) {
  if (weight > 3) return 'error'
  if (weight > 0) return 'warning'
  if (weight < 0) return 'success'
  return 'neutral'
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Rules</h1>
      <UBadge v-if="flat.length" variant="subtle">{{ flat.length }} symbols</UBadge>
      <UButton
        to="/symbols/domain-policies"
        variant="outline"
        color="neutral"
        icon="i-lucide-sliders-horizontal"
      >
        Domain policies
      </UButton>
      <UInput
        v-model="search"
        placeholder="Search symbol, description or group…"
        icon="i-lucide-search"
        class="w-72"
      />
    </div>

    <UCard v-if="metric && metric.actions.length" :ui="{ body: 'p-4' }">
      <div class="flex flex-wrap items-center gap-x-6 gap-y-2">
        <span class="text-sm font-semibold text-muted flex items-center gap-1.5">
          <UIcon name="i-lucide-scale" class="size-4" /> Metric thresholds
        </span>
        <span v-for="a in metric.actions" :key="a.action" class="text-sm">
          {{ a.action }}:
          <span class="font-mono font-semibold">{{ a.value }}</span>
        </span>
      </div>
    </UCard>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <div v-if="loading" class="p-8 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
      </div>

      <div v-else-if="!groups" class="p-8 text-center text-muted space-y-2">
        <UIcon name="i-lucide-cloud-off" class="size-6 inline" />
        <p>Rspamd is unreachable. Check the controller service.</p>
      </div>

      <div v-else-if="filtered.length === 0" class="p-8 text-center text-muted">
        No symbols match “{{ search }}”.
      </div>

      <div v-else class="divide-y divide-default">
        <div
          class="hidden sm:grid grid-cols-12 gap-2 px-4 py-2 text-xs font-semibold text-muted uppercase"
        >
          <div class="col-span-3">Symbol</div>
          <div class="col-span-2">Group</div>
          <div class="col-span-5">Description</div>
          <div class="col-span-2 text-right">Weight</div>
        </div>
        <div
          v-for="s in filtered"
          :key="`${s.group}/${s.symbol}`"
          class="grid grid-cols-12 gap-2 px-4 py-2.5 hover:bg-elevated transition-colors"
        >
          <div class="col-span-6 sm:col-span-3 text-sm font-mono truncate">{{ s.symbol }}</div>
          <div class="col-span-6 sm:col-span-2 text-sm text-muted truncate">
            <UBadge color="neutral" variant="subtle">{{ s.group }}</UBadge>
          </div>
          <div class="col-span-12 sm:col-span-5 text-sm text-muted truncate">
            {{ s.description || '—' }}
          </div>
          <div class="col-span-12 sm:col-span-2 text-right">
            <UBadge :color="weightColor(s.weight)" variant="subtle">
              {{ s.weight > 0 ? '+' : '' }}{{ s.weight.toFixed(1) }}
            </UBadge>
          </div>
        </div>
      </div>
    </UCard>
  </div>
</template>
