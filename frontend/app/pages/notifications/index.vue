<script setup lang="ts">
// Notification delivery log (#264): every notification MailGuardian
// queued, sent, retried or gave up on — with its failure reasons.
// Filters and paging live in the URL, so a filtered view is shareable.

import type { NotificationAttemptRead } from '~/types/api'
import type { BadgeColor } from '~/types/ui'
import { listNotificationLogApiV1NotificationsLogGet } from '~/lib/client/sdk.gen'

useHead({ title: 'Notifications — MailGuardian' })

const PAGE_SIZE = 50

const { state: filters } = useQueryState({
  notification_class: 'all',
  status: 'all',
  recipient: '',
  page: '0',
})

const offset = computed(() => Number(filters.page || '0') * PAGE_SIZE)

const query = computed(() => ({
  ...(filters.notification_class !== 'all'
    ? { notification_class: filters.notification_class }
    : {}),
  ...(filters.status !== 'all' ? { attempt_status: filters.status } : {}),
  ...(filters.recipient ? { recipient: filters.recipient } : {}),
  limit: PAGE_SIZE,
  offset: offset.value,
}))

const { data: entries, pending, error, status, refresh } = await useAsyncData<
  NotificationAttemptRead[] | null
>('notification-log', async () => {
  const result = await listNotificationLogApiV1NotificationsLogGet({
    query: query.value,
  })
  if (result.error) throw result.error
  return result.data ?? null
}, { server: false, lazy: true, watch: [query] })

// `server: false` leaves status 'idle' during SSR; treat that as
// loading so server and client render the same spinner.
const loading = computed(() => pending.value || status.value === 'idle')

watchDebounced(
  () => filters.recipient,
  () => (filters.page = '0'),
  { debounce: 300 },
)

const KNOWN_CLASSES = [
  'security.account_change',
  'security.signin_alert',
  'system.alert',
  'node.offline',
  'quarantine.digest',
  'test.message',
]

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

function statusColor(entry: NotificationAttemptRead): BadgeColor {
  if (entry.status === 'sent') return 'success'
  if (entry.status === 'failed') return 'error'
  if (entry.status === 'pending') return 'warning'
  return 'neutral'
}

function classColor(entry: NotificationAttemptRead): BadgeColor {
  if (entry.notification_class.startsWith('security.')) return 'primary'
  if (entry.notification_class === 'system.alert' || entry.notification_class === 'node.offline') {
    return 'warning'
  }
  if (entry.notification_class === 'quarantine.digest') return 'secondary'
  return 'neutral'
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Notifications</h1>
      <USelect
        v-model="filters.notification_class"
        :items="[
          { label: 'All classes', value: 'all' },
          ...KNOWN_CLASSES.map(c => ({ label: c, value: c })),
        ]"
        class="w-56"
        @update:model-value="filters.page = '0'"
      />
      <USelect
        v-model="filters.status"
        :items="[
          { label: 'All statuses', value: 'all' },
          { label: 'Pending', value: 'pending' },
          { label: 'Sent', value: 'sent' },
          { label: 'Failed', value: 'failed' },
          { label: 'Superseded', value: 'superseded' },
        ]"
        class="w-44"
        @update:model-value="filters.page = '0'"
      />
      <UInput
        v-model="filters.recipient"
        icon="i-lucide-search"
        placeholder="Recipient"
        class="w-56"
      />
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <div v-if="loading" class="p-8 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
      </div>

      <div v-else-if="error" class="p-8 text-center text-muted">
        Could not load the notification log.
      </div>

      <div v-else-if="!entries || entries.length === 0" class="p-8 text-center text-muted">
        No notifications match the filters.
      </div>

      <div v-else class="divide-y divide-default">
        <div
          v-for="entry in entries"
          :key="entry.uuid"
          class="grid grid-cols-12 gap-x-2 gap-y-1 px-4 py-2.5 hover:bg-elevated transition-colors"
        >
          <div class="col-span-12 sm:col-span-2 text-sm text-muted truncate">
            {{ fmtDate(entry.created_at) }}
          </div>
          <div class="col-span-6 sm:col-span-3">
            <UBadge :color="classColor(entry)" variant="subtle">
              {{ entry.notification_class }}
            </UBadge>
          </div>
          <div class="col-span-6 sm:col-span-3 text-sm truncate font-mono text-xs self-center">
            {{ entry.recipient }}
          </div>
          <div class="col-span-4 sm:col-span-2">
            <UBadge :color="statusColor(entry)" variant="subtle">
              {{ entry.status }}
            </UBadge>
          </div>
          <div
            class="col-span-8 sm:col-span-2 text-sm text-muted text-right self-center truncate"
            :title="entry.last_error || undefined"
          >
            {{ entry.attempts }} attempt{{ entry.attempts === 1 ? '' : 's' }}
          </div>
          <div class="col-span-12 text-sm text-muted truncate" :title="entry.subject">
            {{ entry.subject }}
          </div>
          <div
            v-if="entry.last_error"
            class="col-span-12 text-sm text-error truncate"
            :title="entry.last_error"
          >
            {{ entry.last_error }}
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
            @click="filters.page = String(Math.max(0, offset - PAGE_SIZE) / PAGE_SIZE); refresh()"
          />
          <UButton
            :disabled="(entries?.length || 0) < PAGE_SIZE"
            variant="ghost"
            color="neutral"
            icon="i-lucide-chevron-right"
            aria-label="Next page"
            @click="filters.page = String((offset + PAGE_SIZE) / PAGE_SIZE); refresh()"
          />
        </div>
      </div>
    </UCard>
  </div>
</template>
