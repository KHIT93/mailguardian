<script setup lang="ts">
// The score ruler (#253, the console's signature element): where this
// message's score sits between the metric's thresholds. The marker
// carries an icon so color never works alone.
//
// Since #239 the ruler tells the two-score story: the big number and
// the marker sit at the *adjusted* score (Rspamd's own plus the Signal
// Engine's quarantine weight — what decided the enforced verdict),
// with Rspamd's own score as a quiet tick and the weight as an amber
// band between the two. Without signal weight it is just Rspamd's
// score, as before.

import type { MetricThreshold } from '~/types/api'

const props = withDefaults(
  defineProps<{
    /** The message's Rspamd score; null means not scanned yet. */
    score?: number | null
    /** The Signal Engine's applied weight (GLOSSARY: Quarantine Weight). */
    weight?: number
    /** The metric's action thresholds (live from the controller). */
    thresholds?: MetricThreshold[] | null
    /** One-line variant for table rows. */
    compact?: boolean
    /** Hide the internal label (when the surrounding card already says it). */
    hideLabel?: boolean
  }>(),
  { score: null, weight: 0, thresholds: null, compact: false, hideLabel: false },
)

// Classic Rspamd defaults; live thresholds are always preferred.
const fallback: MetricThreshold[] = [
  { action: 'add header', value: 6 },
  { action: 'quarantine', value: 9 },
  { action: 'reject', value: 15 },
]

const marks = computed(() =>
  (props.thresholds?.length ? props.thresholds : fallback)
    .filter(t => t.action !== 'greylist')
    .slice()
    .sort((a, b) => a.value - b.value),
)

const hasSignals = computed(() => props.weight > 0 && props.score !== null && props.score !== undefined)

// What decided the enforced verdict.
const adjusted = computed(() =>
  props.score === null || props.score === undefined
    ? null
    : props.score + props.weight,
)

const maxValue = computed(() => {
  const last = marks.value[marks.value.length - 1]?.value ?? 15
  // Leave room to the right of the last threshold.
  return Math.max(last * 1.25, (adjusted.value ?? 0) + 1)
})

function pct(value: number) {
  return Math.min(100, Math.max(0, (value / maxValue.value) * 100))
}

const scorePosition = computed(() =>
  adjusted.value === null ? null : pct(adjusted.value),
)

const rspamdPosition = computed(() =>
  hasSignals.value ? pct(props.score!) : null,
)

const markerIcon = computed(() => {
  if (adjusted.value === null) return 'i-lucide-mail'
  const rejectAt = marks.value[marks.value.length - 1]?.value ?? 15
  const flagAt = marks.value[0]?.value ?? 6
  if (adjusted.value >= rejectAt) return 'i-lucide-ban'
  if (adjusted.value >= flagAt) return 'i-lucide-tag'
  return 'i-lucide-mail'
})

function fmt(value: number) {
  return value.toFixed(1)
}

function markLabel(action: string) {
  if (action === 'add header') return 'Marked as spam'
  if (action === 'quarantine') return 'Quarantined'
  if (action === 'reject') return 'Rejected'
  return action
}
</script>

<template>
  <div class="w-full">
    <div v-if="compact" class="flex items-center gap-2">
      <div class="relative h-2 rounded-full bg-default overflow-hidden flex-1">
        <div
          v-for="mark in marks"
          :key="mark.action"
          class="absolute inset-y-0 w-px bg-inverted/20"
          :style="{ left: `${pct(mark.value)}%` }"
        />
      </div>
      <span class="text-sm tabular-nums font-semibold">
        {{ score !== null ? score.toFixed(1) : '—' }}
      </span>
    </div>

    <div v-else class="space-y-2">
      <div v-if="!hideLabel" class="flex items-baseline justify-between">
        <span class="text-xs uppercase text-muted font-semibold">Score</span>
        <span class="text-lg font-bold tabular-nums">
          {{ adjusted !== null ? fmt(adjusted) : 'not scanned' }}
        </span>
      </div>
      <div v-else class="text-right">
        <div class="text-lg font-bold tabular-nums">
          {{ adjusted !== null ? fmt(adjusted) : 'not scanned' }}
        </div>
      </div>
      <!-- The two-score story in words: Rspamd's own score and what the
           signals added. The quiet case stays a single number. -->
      <p v-if="hasSignals" class="text-xs text-muted text-right -mt-1 tabular-nums">
        Rspamd {{ fmt(score!) }} · signals +{{ weight % 1 ? weight.toFixed(1) : weight }}
      </p>

      <div class="relative h-3 rounded-full bg-default overflow-hidden">
        <div
          v-for="mark in marks"
          :key="mark.action"
          class="absolute inset-y-0 w-0.5 bg-muted"
          :style="{ left: `${pct(mark.value)}%` }"
        />
        <div
          v-if="scorePosition !== null"
          class="absolute inset-y-0 left-0 bg-primary/25 rounded-l-full"
          :style="{ width: `${scorePosition}%` }"
        />
        <!-- The signal band: how far the signals moved the score. -->
        <div
          v-if="hasSignals && rspamdPosition !== null && scorePosition !== null"
          class="absolute inset-y-0 bg-warning/50"
          :style="{ left: `${rspamdPosition}%`, width: `${scorePosition - rspamdPosition}%` }"
        />
      </div>

      <div class="relative h-5">
        <!-- Rspamd's own score: a quiet tick under the marker. -->
        <div
          v-if="rspamdPosition !== null"
          :style="{ left: `${rspamdPosition}%` }"
          class="absolute -translate-x-1/2 top-0.5 h-2.5 w-px bg-inverted/40"
        />
        <UIcon
          v-if="scorePosition !== null"
          :style="{ left: `${scorePosition}%` }"
          class="absolute -translate-x-1/2 size-4 text-primary"
          :name="markerIcon"
        />
      </div>

      <!-- The threshold legend as one left-aligned block: anchoring each
           line to its mark staggers them and reads ragged; the track
           above already shows where the marks sit. -->
      <div class="hidden sm:block space-y-0.5">
        <p
          v-for="mark in marks"
          :key="mark.action"
          class="text-[11px] text-muted tabular-nums whitespace-nowrap"
        >
          {{ markLabel(mark.action) }} ≥ {{ mark.value }}
        </p>
      </div>
      <p class="sm:hidden text-[11px] text-muted">
        {{ marks.map(m => `${markLabel(m.action)} ≥ ${m.value}`).join(' · ') }}
      </p>
    </div>
  </div>
</template>
