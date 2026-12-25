<script setup lang="ts">
// The split-view detail panel (#253): what happened to this message and
// what can I do — verdict, score ruler, the loudest symbols, and the
// operator actions, one click away from the full detail page.

import type { MessageDetail as ApiMessageDetail, MetricThreshold, MessageRead } from '~/types/api'
import {
  createListEntryApiV1ListEntriesPost,
  getMessageApiV1MessagesMessageUuidGet,
  markHamApiV1MessagesMessageUuidMarkHamPost,
  markSpamApiV1MessagesMessageUuidMarkSpamPost,
  releaseMessageApiV1MessagesMessageUuidReleasePost,
} from '~/lib/client/sdk.gen'

const props = defineProps<{
  uuid: string
  thresholds?: MetricThreshold[] | null
}>()

const emit = defineEmits<{ close: [] }>()
const toast = useToast()

const { data: detail, pending, status, refresh } = await useAsyncData<ApiMessageDetail | null>(
  `message-panel-${props.uuid}`,
  async () => {
    const result = await getMessageApiV1MessagesMessageUuidGet({
      path: { message_uuid: props.uuid },
    })
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true, watch: [() => props.uuid] },
)

const loading = computed(() => pending.value || status.value === 'idle')
const message = computed(() => detail.value?.message)

const busy = ref(false)

async function action(
  run: () => Promise<{ data?: MessageRead }>,
  title: string,
) {
  busy.value = true
  try {
    const result = await run()
    toast.add({ title, color: 'success' })
    if (result.data) await refresh()
  } catch {
    toast.add({ title: 'Action failed', color: 'error' })
  } finally {
    busy.value = false
  }
}

// --- allow / block the sender (admins create global entries) --------------
const { user } = useAuth()

async function listSender(kind: 'allow' | 'block') {
  const sender = message.value?.sender
  if (!sender) return
  busy.value = true
  try {
    const result = await createListEntryApiV1ListEntriesPost({
      body: { kind, entry_type: 'sender', value: sender },
    })
    if (result.error) {
      const detail = (result.error as { detail?: string })?.detail
      toast.add({ title: detail || 'Could not update the list', color: 'error' })
      return
    }
    toast.add({
      title: kind === 'allow' ? 'Allowed' : 'Blocked',
      description: sender,
      color: 'success',
    })
    await refresh()
  } finally {
    busy.value = false
  }
}

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

// The fired signals as plain names for the one-line summary (#239).
const firedSignalNames = computed(() =>
  (detail.value?.signals ?? [])
    .filter(s => s.fired)
    .map(s => signalLabel(s.name))
    .join(', '),
)
</script>

<template>
  <div class="space-y-4">
    <div v-if="loading" class="space-y-3">
      <USkeleton class="h-6 w-2/3 rounded-md" />
      <USkeleton class="h-4 w-full rounded-md" />
      <USkeleton class="h-4 w-3/4 rounded-md" />
      <USkeleton class="h-12 w-full rounded-md" />
    </div>

    <template v-else-if="message">
      <div class="flex items-start justify-between gap-2">
        <VerdictBadge :verdict="message.verdict" />
        <UBadge v-if="message.released_at" color="success" variant="subtle" icon="i-lucide-mail-plus">
          released
        </UBadge>
      </div>

      <p class="text-sm font-semibold break-words line-clamp-2">
        {{ message.subject || '(no subject)' }}
      </p>

      <ScoreRuler :score="message.score" :weight="message.signal_weight" :thresholds="thresholds" />

      <!-- The signals, one line when they moved something (#239): the
           weight plus the fired names; quiet stays quiet. -->
      <p
        v-if="(detail?.signals?.length ?? 0) && message.signal_weight > 0"
        class="text-sm flex items-center gap-1.5 flex-wrap"
      >
        <UIcon name="i-lucide-radar" class="size-4 text-warning shrink-0" />
        <span class="text-warning font-semibold tabular-nums">
          +{{ message.signal_weight % 1 ? message.signal_weight.toFixed(1) : message.signal_weight }}
        </span>
        <span class="text-muted truncate">
          {{ firedSignalNames }}
        </span>
      </p>

      <dl class="text-sm space-y-1.5">
        <div class="flex gap-2 min-w-0">
          <dt class="text-muted w-14 shrink-0">From</dt>
          <dd class="truncate">{{ message.sender || '—' }}</dd>
        </div>
        <div class="flex gap-2 min-w-0">
          <dt class="text-muted w-14 shrink-0">To</dt>
          <dd class="truncate">{{ message.recipients.join(', ') || '—' }}</dd>
        </div>
        <div class="flex gap-2 min-w-0">
          <dt class="text-muted w-14 shrink-0">Received</dt>
          <dd class="truncate">{{ fmtDate(message.received_at) }}</dd>
        </div>
        <div v-if="message.postfix_queue_id" class="flex gap-2 min-w-0">
          <dt class="text-muted w-14 shrink-0">Queue</dt>
          <dd class="truncate font-mono">{{ message.postfix_queue_id }}</dd>
        </div>
      </dl>

      <!-- The loudest symbols -->
      <div v-if="detail?.scan_reports.length" class="space-y-1">
        <p class="text-xs uppercase text-muted font-semibold">Top symbols</p>
        <div
          v-for="report in detail.scan_reports.slice(0, 4)"
          :key="report.symbol"
          class="flex items-baseline gap-2 text-sm"
        >
          <code class="truncate">{{ report.symbol }}</code>
          <span
            class="tabular-nums ml-auto shrink-0"
            :class="report.score > 0 ? 'text-error' : 'text-success'"
          >
            {{ report.score > 0 ? '+' : '' }}{{ report.score.toFixed(1) }}
          </span>
        </div>
      </div>

      <div class="flex flex-wrap gap-2 pt-1">
        <UButton
          size="sm"
          color="error"
          variant="soft"
          icon="i-lucide-ban"
          :disabled="message.learned === 'spam' || busy"
          @click="action(
            () => markSpamApiV1MessagesMessageUuidMarkSpamPost({ path: { message_uuid: uuid } }),
            'Marked as spam',
          )"
        >
          Mark spam
        </UButton>
        <UButton
          size="sm"
          color="success"
          variant="soft"
          icon="i-lucide-check"
          :disabled="message.learned === 'ham' || busy"
          @click="action(
            () => markHamApiV1MessagesMessageUuidMarkHamPost({ path: { message_uuid: uuid } }),
            'Marked as ham',
          )"
        >
          Mark ham
        </UButton>
        <UButton
          v-if="message.verdict === 'quarantine' && !message.released_at"
          size="sm"
          color="warning"
          variant="soft"
          icon="i-lucide-mail-plus"
          :disabled="busy"
          @click="action(
            () => releaseMessageApiV1MessagesMessageUuidReleasePost({ path: { message_uuid: uuid } }),
            'Released',
          )"
        >
          Release
        </UButton>
        <template v-if="user?.is_admin && message.sender">
          <UTooltip text="Add the sender to the global allow list">
            <UButton
              size="sm"
              variant="outline"
              color="neutral"
              icon="i-lucide-user-round-check"
              :disabled="busy || message.allow_listed"
              :aria-label="`Allow sender ${message.sender}`"
              @click="listSender('allow')"
            />
          </UTooltip>
          <UTooltip text="Add the sender to the global block list">
            <UButton
              size="sm"
              variant="outline"
              color="neutral"
              icon="i-lucide-user-round-x"
              :disabled="busy || message.block_listed"
              :aria-label="`Block sender ${message.sender}`"
              @click="listSender('block')"
            />
          </UTooltip>
        </template>
        <UButton
          size="sm"
          variant="outline"
          color="neutral"
          icon="i-lucide-arrow-up-right"
          :to="`/messages/${uuid}`"
        >
          Open detail
        </UButton>
      </div>
    </template>

    <div v-else class="p-4 text-center text-muted text-sm">
      Message not found.
      <UButton variant="ghost" color="neutral" size="sm" @click="emit('close')">
        Close
      </UButton>
    </div>
  </div>
</template>
