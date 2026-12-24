<script setup lang="ts">
import type { DomainPolicyRead, DomainRead, MetricRead } from '~/types/api'

useHead({ title: 'Domain policies — MailGuardian' })

const toast = useToast()

const { data: domains } = await useAsyncData<DomainRead[]>(
  'domains',
  () => apiFetch<DomainRead[]>('/api/v1/domains'),
  { server: false, lazy: true },
)
const { data: policies, refresh: refreshPolicies } = await useAsyncData<
  DomainPolicyRead[]
>('domain-policies', () => apiFetch<DomainPolicyRead[]>('/api/v1/domain-policies'), {
  server: false,
  lazy: true,
})
const { data: metric } = await useAsyncData<MetricRead>(
  'metric',
  () => apiFetch<MetricRead>('/api/v1/symbols/thresholds'),
  { server: false, lazy: true },
)

const policyByDomain = computed(() => {
  const map: Record<string, DomainPolicyRead> = {}
  for (const p of policies.value || []) map[p.domain_uuid] = p
  return map
})

const selectedUuid = ref<string | null>(null)
const selectedDomain = computed(() =>
  (domains.value || []).find(d => d.uuid === selectedUuid.value) || null,
)
const selectedPolicy = computed(
  () => (selectedUuid.value ? policyByDomain.value[selectedUuid.value] : undefined),
)

// The metric's global thresholds, shown as placeholders ("inherit").
const globalThreshold = computed<Record<string, number>>(() => {
  const map: Record<string, number> = {}
  for (const a of metric.value?.actions || []) map[a.action] = a.value
  return map
})

interface ThresholdField {
  key: 'reject_score' | 'add_header_score' | 'quarantine_score' | 'greylist_score'
  label: string
  rspamdAction: string
}

const thresholdFields: ThresholdField[] = [
  { key: 'greylist_score', label: 'Greylist', rspamdAction: 'greylist' },
  { key: 'add_header_score', label: 'Add header', rspamdAction: 'add header' },
  { key: 'quarantine_score', label: 'Quarantine', rspamdAction: 'quarantine' },
  { key: 'reject_score', label: 'Reject', rspamdAction: 'reject' },
]

const thresholds = ref<Record<string, string>>({})
const symbolRows = ref<{ symbol: string; weight: string }[]>([])
const busy = ref(false)

watch(
  selectedPolicy,
  (policy) => {
    thresholds.value = {}
    for (const field of thresholdFields) {
      const value = policy?.[field.key]
      thresholds.value[field.key] = value === null || value === undefined ? '' : String(value)
    }
    symbolRows.value = Object.entries(policy?.symbol_scores || {}).map(
      ([symbol, weight]) => ({ symbol, weight: String(weight) }),
    )
  },
  { immediate: true },
)

function addSymbolRow() {
  symbolRows.value.push({ symbol: '', weight: '' })
}

function removeSymbolRow(index: number) {
  symbolRows.value.splice(index, 1)
}

function parseThreshold(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const value = Number(trimmed)
  return Number.isFinite(value) ? value : null
}

async function save() {
  if (!selectedUuid.value) return
  busy.value = true
  try {
    const symbolScores: Record<string, number> = {}
    for (const row of symbolRows.value) {
      const symbol = row.symbol.trim()
      if (!symbol) continue
      symbolScores[symbol] = Number(row.weight) || 0
    }
    await apiFetch(`/api/v1/domain-policies/${selectedUuid.value}`, {
      method: 'PUT',
      body: {
        reject_score: parseThreshold(thresholds.value.reject_score || ''),
        add_header_score: parseThreshold(thresholds.value.add_header_score || ''),
        quarantine_score: parseThreshold(thresholds.value.quarantine_score || ''),
        greylist_score: parseThreshold(thresholds.value.greylist_score || ''),
        symbol_scores: symbolScores,
      },
    })
    toast.add({ title: 'Policy saved', color: 'success' })
    await refreshPolicies()
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Save failed', color: 'error' })
  } finally {
    busy.value = false
  }
}

async function clearPolicy() {
  if (!selectedUuid.value) return
  busy.value = true
  try {
    await apiFetch(`/api/v1/domain-policies/${selectedUuid.value}`, {
      method: 'DELETE',
    })
    toast.add({ title: 'Policy cleared; defaults apply', color: 'success' })
    await refreshPolicies()
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Clear failed', color: 'error' })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex items-center gap-3">
      <UButton
        to="/symbols"
        icon="i-lucide-arrow-left"
        variant="ghost"
        color="neutral"
        aria-label="Back to rules"
      />
      <h1 class="text-xl font-bold flex-1">Domain policies</h1>
      <UBadge v-if="policies" variant="subtle" color="primary">
        {{ policies.length }} tuned
      </UBadge>
    </div>

    <div class="grid gap-4 lg:grid-cols-3">
      <UCard :ui="{ body: 'p-0 sm:p-0' }" class="lg:col-span-1 h-fit">
        <div v-if="!domains || domains.length === 0" class="p-8 text-center text-muted">
          No mail domains configured yet.
        </div>
        <div v-else class="divide-y divide-default">
          <button
            v-for="d in domains"
            :key="d.uuid"
            class="w-full text-left px-4 py-3 hover:bg-elevated transition-colors flex items-center justify-between gap-2"
            :class="selectedUuid === d.uuid ? 'bg-elevated' : ''"
            @click="selectedUuid = d.uuid"
          >
            <span class="text-sm truncate">{{ d.name }}</span>
            <UIcon
              v-if="policyByDomain[d.uuid]"
              name="i-lucide-sliders-horizontal"
              class="size-4 text-primary shrink-0"
            />
          </button>
        </div>
      </UCard>

      <UCard class="lg:col-span-2">
        <div v-if="!selectedDomain" class="p-8 text-center text-muted">
          Select a domain to tune its Verdict thresholds and symbol weights.
        </div>

        <div v-else class="space-y-6">
          <div class="flex items-center justify-between gap-3">
            <div>
              <h2 class="font-semibold">{{ selectedDomain.name }}</h2>
              <p class="text-sm text-muted">
                Thresholds the domain inherits when left empty.
              </p>
            </div>
            <UButton
              v-if="selectedPolicy"
              variant="ghost"
              color="neutral"
              icon="i-lucide-rotate-ccw"
              :loading="busy"
              @click="clearPolicy"
            >
              Reset to defaults
            </UButton>
          </div>

          <div class="grid gap-4 sm:grid-cols-2">
            <div v-for="field in thresholdFields" :key="field.key">
              <UFormField :label="field.label">
                <UInput
                  v-model="thresholds[field.key]!"
                  type="number"
                  step="0.5"
                  :placeholder="String(globalThreshold[field.rspamdAction] ?? 'inherit')"
                />
              </UFormField>
            </div>
          </div>

          <div class="space-y-2">
            <div class="flex items-center justify-between">
              <h3 class="text-sm font-semibold flex items-center gap-1.5">
                <UIcon name="i-lucide-scale" class="size-4" /> Symbol weight overrides
              </h3>
              <UButton
                size="xs"
                variant="ghost"
                icon="i-lucide-plus"
                @click="addSymbolRow"
              >
                Add override
              </UButton>
            </div>
            <p v-if="symbolRows.length === 0" class="text-sm text-muted">
              No overrides — every symbol carries its global weight.
            </p>
            <div
              v-for="(row, index) in symbolRows"
              :key="index"
              class="flex items-center gap-2"
            >
              <UInput
                v-model="row.symbol"
                placeholder="SYMBOL_NAME"
                class="flex-1 font-mono"
              />
              <UInput
                v-model="row.weight"
                type="number"
                step="0.5"
                placeholder="weight"
                class="w-28"
              />
              <UButton
                variant="ghost"
                color="neutral"
                icon="i-lucide-x"
                aria-label="Remove override"
                @click="removeSymbolRow(index)"
              />
            </div>
          </div>

          <div class="flex justify-end">
            <UButton icon="i-lucide-save" :loading="busy" @click="save">
              Save policy
            </UButton>
          </div>
        </div>
      </UCard>
    </div>
  </div>
</template>
