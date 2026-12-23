<script setup lang="ts">
import type { LearnStatsRead } from '~/types/api'

// The Bayes feedback loop at a glance (GLOSSARY: Learn): counts from
// the Rspamd controller, with a clear error state when it is unreachable.

const { data, error, pending, status } = await useAsyncData<LearnStatsRead>(
  'learn-stats',
  () => apiFetch<LearnStatsRead>('/api/v1/learn/stats'),
  { server: false, lazy: true },
)
</script>

<template>
  <UCard :ui="{ body: 'p-4' }">
    <div class="flex flex-wrap items-center gap-x-6 gap-y-2">
      <span class="text-sm font-semibold text-muted flex items-center gap-1.5">
        <UIcon name="i-lucide-graduation-cap" class="size-4" />
        Learning feedback
      </span>

      <span v-if="pending || status === 'idle'" class="text-sm text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-4 animate-spin inline" />
      </span>

      <template v-else-if="error">
        <span class="text-sm text-error flex items-center gap-1.5">
          <UIcon name="i-lucide-cloud-off" class="size-4" />
          Rspamd unreachable — learns will fail
        </span>
      </template>

      <template v-else-if="data">
        <span class="text-sm">
          <span class="font-semibold tabular-nums">{{ data.learned_total }}</span>
          <span class="text-muted"> learned</span>
        </span>
        <span class="text-sm">
          <span class="font-semibold text-error tabular-nums">
            {{ data.spam_revision ?? '—' }}
          </span>
          <span class="text-muted"> spam</span>
        </span>
        <span class="text-sm">
          <span class="font-semibold text-success tabular-nums">
            {{ data.ham_revision ?? '—' }}
          </span>
          <span class="text-muted"> ham</span>
        </span>
        <span v-if="data.rspamd_version" class="text-xs text-muted ml-auto">
          Rspamd {{ data.rspamd_version }}
        </span>
      </template>
    </div>
  </UCard>
</template>
