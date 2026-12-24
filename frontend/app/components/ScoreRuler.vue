<script setup lang="ts">
// The score ruler (#253, the console's signature element): where this
// message's score sits between the metric's thresholds. The marker
// carries an icon so color never works alone.

import type { MetricThreshold } from '~/types/api'

const props = withDefaults(
  defineProps<{
    /** The message's Rspamd score; null means not scanned yet. */
    score?: number | null
    /** The metric's action thresholds (live from the controller). */
    thresholds?: MetricThreshold[] | null
    /** One-line variant for table rows. */
    compact?: boolean
    /** Hide the internal label (when the surrounding card already says it). */
    hideLabel?: boolean
  }>(),
  { score: null, thresholds: null, compact: false, hideLabel: false },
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

const maxValue = computed(() => {
  const last = marks.value[marks.value.length - 1]?.value ?? 15
  // Leave room to the right of the last threshold.
  return Math.max(last * 1.25, (props.score ?? 0) + 1)
})

function pct(value: number) {
  return Math.min(100, Math.max(0, (value / maxValue.value) * 100))
}

const scorePosition = computed(() =>
  props.score === null || props.score === undefined ? null : pct(props.score),
)

const markerIcon = computed(() => {
  if (props.score === null || props.score === undefined) return 'i-lucide-mail'
  const rejectAt = marks.value[marks.value.length - 1]?.value ?? 15
  const flagAt = marks.value[0]?.value ?? 6
  if (props.score >= rejectAt) return 'i-lucide-ban'
  if (props.score >= flagAt) return 'i-lucide-tag'
  return 'i-lucide-mail'
})

function markLabel(action: string) {
  if (action === 'add header') return 'Marked as spam'
  if (action === 'quarantine') return 'Quarantined'
  if (action === 'reject') return 'Rejected'
  return action
}

/**
 * Where a threshold label sits: on its own line, starting at its mark.
 * A mark far right would push its label past the card edge, so those
 * labels end at the mark instead (right-anchored) — one label per line
 * keeps tablet and desktop free of the overlaps a single shared row
 * produced.
 */
function thresholdLabelStyle(value: number) {
  const position = pct(value)
  if (position > 70) {
    return { right: `${Math.max(0, 100 - position)}%` }
  }
  return { left: `${position}%` }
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
          {{ score !== null ? score.toFixed(1) : 'not scanned' }}
        </span>
      </div>
      <div v-else class="text-lg font-bold tabular-nums text-right">
        {{ score !== null ? score.toFixed(1) : 'not scanned' }}
      </div>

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
      </div>

      <div class="relative h-5">
        <UIcon
          v-if="scorePosition !== null"
          :style="{ left: `${scorePosition}%` }"
          class="absolute -translate-x-1/2 size-4 text-primary"
          :name="markerIcon"
        />
      </div>

      <!-- One threshold per line, anchored to its mark: a single shared
           row overlaps on tablet and desktop card widths. -->
      <div class="hidden sm:block space-y-0.5">
        <div
          v-for="mark in marks"
          :key="mark.action"
          class="relative h-3.5"
        >
          <span
            class="absolute text-[11px] text-muted tabular-nums whitespace-nowrap"
            :style="thresholdLabelStyle(mark.value)"
          >
            {{ markLabel(mark.action) }} ≥ {{ mark.value }}
          </span>
        </div>
      </div>
      <p class="sm:hidden text-[11px] text-muted">
        {{ marks.map(m => `${markLabel(m.action)} ≥ ${m.value}`).join(' · ') }}
      </p>
    </div>
  </div>
</template>
