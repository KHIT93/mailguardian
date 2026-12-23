<script setup lang="ts">
import type { AuditLogRead } from '~/types/api'
import type { BadgeColor } from '~/types/ui'

useHead({ title: 'Audit log — MailGuardian' })

const action = ref('all')
const targetType = ref('all')
const offset = ref(0)
const limit = 50

const query = computed(() => ({
  ...(action.value !== 'all' ? { action: action.value } : {}),
  ...(targetType.value !== 'all' ? { target_type: targetType.value } : {}),
  limit,
  offset: offset.value,
}))

const { data: entries, pending, status, refresh } = await useAsyncData<AuditLogRead[]>(
  'audit-log',
  () => apiFetch<AuditLogRead[]>('/api/v1/audit-log', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const loading = computed(() => pending.value || status.value === 'idle')

watchDebounced([action, targetType], () => {
  offset.value = 0
}, { debounce: 300 })

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

function badgeColor(entry: AuditLogRead): BadgeColor {
  if (entry.action === 'auth.lockout' || entry.action.endsWith('_failed')) return 'error'
  if (entry.action.startsWith('auth.login') || entry.action.startsWith('auth.passkey_login')) {
    return 'success'
  }
  if (entry.action.startsWith('message.')) return 'primary'
  if (entry.action.startsWith('list.') || entry.action.startsWith('domain.')) return 'warning'
  return 'neutral'
}

const knownActions = [
  'auth.login',
  'auth.login_failed',
  'auth.mfa_failed',
  'auth.lockout',
  'auth.passkey_login',
  'auth.passkey_login_failed',
  'message.released',
  'message.resent',
  'message.learned_spam',
  'message.learned_ham',
  'message.bulk_deleted',
  'list.entry_created',
  'list.entry_deleted',
  'domain.policy_updated',
  'domain.policy_deleted',
]
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Audit log</h1>
      <USelect
        v-model="action"
        :items="[
          { label: 'All actions', value: 'all' },
          ...knownActions.map(a => ({ label: a, value: a })),
        ]"
        class="w-56"
        @update:model-value="offset = 0"
      />
      <USelect
        v-model="targetType"
        :items="[
          { label: 'All targets', value: 'all' },
          { label: 'message', value: 'message' },
          { label: 'list_entry', value: 'list_entry' },
          { label: 'domain', value: 'domain' },
          { label: 'user', value: 'user' },
        ]"
        class="w-44"
        @update:model-value="offset = 0"
      />
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <div v-if="loading" class="p-8 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
      </div>

      <div v-else-if="!entries || entries.length === 0" class="p-8 text-center text-muted">
        No audit entries match the filters.
      </div>

      <div v-else class="divide-y divide-default">
        <div
          v-for="entry in entries"
          :key="entry.created_at + entry.action"
          class="grid grid-cols-12 gap-2 px-4 py-2.5 hover:bg-elevated transition-colors"
        >
          <div class="col-span-12 sm:col-span-3 text-sm text-muted truncate">
            {{ fmtDate(entry.created_at) }}
          </div>
          <div class="col-span-12 sm:col-span-4">
            <UBadge :color="badgeColor(entry)" variant="subtle">
              {{ entry.action }}
            </UBadge>
          </div>
          <div class="col-span-12 sm:col-span-3 text-sm text-muted truncate">
            <template v-if="entry.target_type">
              {{ entry.target_type }}
              <span v-if="entry.target_id" class="font-mono text-xs">
                {{ entry.target_id.slice(0, 13) }}
              </span>
            </template>
            <span v-else>—</span>
          </div>
          <div class="col-span-12 sm:col-span-2 text-sm text-muted text-right truncate">
            {{ entry.ip || '—' }}
          </div>
        </div>
      </div>

      <div class="flex items-center justify-between border-t border-default px-4 py-2">
        <span class="text-sm text-muted">{{ entries?.length || 0 }} shown</span>
        <div class="flex gap-1">
          <UButton
            :disabled="offset === 0"
            variant="ghost"
            color="neutral"
            icon="i-lucide-chevron-left"
            aria-label="Previous page"
            @click="offset = Math.max(0, offset - limit); refresh()"
          />
          <UButton
            :disabled="(entries?.length || 0) < limit"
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
