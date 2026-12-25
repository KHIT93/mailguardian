<script setup lang="ts">
// The Signals panel (#239) — the differentiator, visible: every signal
// the engine evaluated for this message, in prose, not just numbers.
// Fired signals carry their weight contribution in warning amber — the
// same exceptions palette as the verdict language; quiet ones say why
// they stayed quiet.

import type { MessageSignalRead } from '~/types/api'

const props = withDefaults(
  defineProps<{
    /** One row per signal, in evaluation order (dependencies first). */
    signals?: MessageSignalRead[]
    /** The weight that was actually applied (capped, floored at zero). */
    weight?: number
  }>(),
  { signals: () => [], weight: 0 },
)

const fired = computed(() => props.signals.filter(s => s.fired))

function fmtWeight(value: number) {
  return `+${value.toFixed(value % 1 ? 1 : 0)}`
}
</script>

<template>
  <section class="space-y-2">
    <h2 class="text-lg font-semibold flex items-center gap-2">
      <UIcon name="i-lucide-radar" class="size-5" />
      Signals
      <span class="text-muted text-sm font-normal">
        <template v-if="signals.length">{{ fired.length }} of {{ signals.length }} fired</template>
        <template v-else>none evaluated</template>
      </span>
      <UBadge
        v-if="weight > 0"
        color="warning"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        class="ml-auto"
      >
        added {{ fmtWeight(weight) }}
      </UBadge>
    </h2>

    <p v-if="!signals.length" class="text-sm text-muted">
      No signals were evaluated for this message — it predates the Signal
      Engine or the engine is off.
    </p>

    <!-- Prose over numbers: the explanation wraps and is never
         truncated — this panel is the product's demo of explainability. -->
    <div v-else class="rounded-lg border border-default divide-y divide-default">
      <div
        v-for="signal in signals"
        :key="signal.name"
        class="px-4 py-2.5 flex items-start gap-3"
        :class="signal.fired ? 'bg-warning/5' : ''"
      >
        <UIcon
          :name="signal.fired ? 'i-lucide-triangle-alert' : 'i-lucide-check'"
          class="size-4 mt-0.5 shrink-0"
          :class="signal.fired ? 'text-warning' : 'text-muted'"
          :aria-label="signal.fired ? 'fired' : 'did not fire'"
        />
        <div class="min-w-0 flex-1">
          <div class="flex items-baseline gap-2 flex-wrap">
            <span class="text-sm font-semibold">{{ signalLabel(signal.name) }}</span>
            <span
              v-if="signal.fired && signal.score_contribution"
              class="text-sm tabular-nums text-warning font-semibold"
            >{{ fmtWeight(signal.score_contribution) }}</span>
          </div>
          <p class="text-sm break-words">{{ signal.explanation || '—' }}</p>
        </div>
      </div>
    </div>
  </section>
</template>
