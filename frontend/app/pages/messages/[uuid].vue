<script setup lang="ts">
import type { MessageDetail, MessagePreview, MessageRead, MetricThreshold } from '~/types/api'
import {
  createListEntryApiV1ListEntriesPost,
} from '~/lib/client/sdk.gen'

const route = useRoute()
const toast = useToast()
const messageId = route.params.uuid as string

const { data: detail, refresh } = await useAsyncData<MessageDetail>(
  `message-${messageId}`,
  () => apiFetch<MessageDetail>(`/api/v1/messages/${messageId}`),
  { server: false, lazy: true },
)
const { data: preview } = await useAsyncData<MessagePreview>(
  `message-preview-${messageId}`,
  () => apiFetch<MessagePreview>(`/api/v1/messages/${messageId}/preview`),
  { server: false, lazy: true },
)

// The live metric thresholds feed the score ruler; a failed fetch
// (unreachable controller, non-admin) falls back to the classic defaults.
const { data: thresholds } = await useAsyncData<MetricThreshold[] | null>(
  'metric-thresholds',
  async () => {
    try {
      return await apiFetch<MetricThreshold[]>('/api/v1/symbols/thresholds')
    } catch {
      return null
    }
  },
  { server: false, lazy: true },
)

const message = computed(() => detail.value?.message)
const originatingHop = computed(
  () => detail.value?.relay_path.find(hop => hop.is_originating) ?? null,
)

const busy = ref(false)

async function action(path: string, title: string) {
  busy.value = true
  try {
    const updated = await apiFetch<MessageRead>(`/api/v1/messages/${messageId}${path}`, {
      method: 'POST',
    })
    toast.add({ title, color: 'success' })
    if (updated) await refresh()
  } catch (error: unknown) {
    const detailMessage =
      (error as { data?: { detail?: string } })?.data?.detail || 'Action failed'
    toast.add({ title: detailMessage, color: 'error' })
  } finally {
    busy.value = false
  }
}

async function download() {
  try {
    const blob = await apiFetch<Blob>(`/api/v1/messages/${messageId}/download`, {
      responseType: 'blob',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${message.value?.uuid || 'message'}.eml`
    link.click()
    URL.revokeObjectURL(url)
  } catch {
    toast.add({ title: 'Download failed', color: 'error' })
  }
}

// --- allow / block the sender (GLOSSARY: Allow List / Block List) ---------
const { user } = useAuth()
const listBusy = ref(false)

async function listSender(kind: 'allow' | 'block') {
  const sender = message.value?.sender
  if (!sender) return
  listBusy.value = true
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
      description: `${sender} — the lists apply live`,
      color: 'success',
    })
    await refresh()
  } finally {
    listBusy.value = false
  }
}

function fmtDate(value: string | null) {
  return value ? new Date(value).toLocaleString() : '—'
}

const headersOpen = ref(false)
</script>

<template>
  <div v-if="message" class="space-y-6">
    <div class="flex items-center gap-3">
      <UButton
        to="/messages"
        icon="i-lucide-arrow-left"
        variant="ghost"
        color="neutral"
        aria-label="Back to messages"
      />
      <h1 class="text-xl font-bold flex-1 truncate">
        {{ message.subject || '(no subject)' }}
      </h1>
      <VerdictBadge :verdict="message.verdict" size="lg" />
    </div>

    <!-- The attribution line: when the signals moved the verdict, both
         voices are shown — Rspamd's own words beside what was enforced
         (one verdict language everywhere, #251). -->
    <p
      v-if="message.rspamd_verdict && message.rspamd_verdict !== message.verdict"
      class="text-sm text-muted flex items-center gap-1.5 flex-wrap -mt-3"
    >
      Rspamd said
      <VerdictBadge :verdict="message.rspamd_verdict" size="sm" />
      — the signals added
      <span class="text-warning font-semibold tabular-nums">
        +{{ message.signal_weight % 1 ? message.signal_weight.toFixed(1) : message.signal_weight }}
      </span>
      and it was {{ verdictLabel(message.verdict).toLowerCase() }}.
    </p>

    <!-- Retention (#268): how long this held message has left. -->
    <p
      v-if="message.expires_at"
      class="text-sm text-muted flex items-center gap-1.5 -mt-3"
    >
      <UIcon name="i-lucide-timer" class="size-4 text-warning shrink-0" />
      Held until {{ new Date(message.expires_at).toLocaleString() }} — after that,
      quarantine retention deletes it.
    </p>

    <!-- Actions -->
    <div class="flex flex-wrap gap-2">
      <UButton
        icon="i-lucide-ban"
        color="error"
        variant="soft"
        :disabled="message.learned === 'spam' || busy"
        @click="action('/mark-spam', 'Marked as spam (learned)')"
      >
        Mark spam
      </UButton>
      <UButton
        icon="i-lucide-check"
        color="success"
        variant="soft"
        :disabled="message.learned === 'ham' || busy"
        @click="action('/mark-ham', 'Marked as ham (learned)')"
      >
        Mark ham
      </UButton>
      <UButton
        v-if="user?.is_admin && message.sender"
        icon="i-lucide-user-round-check"
        color="neutral"
        variant="soft"
        :disabled="listBusy || message.allow_listed"
        @click="listSender('allow')"
      >
        Allow sender
      </UButton>
      <UButton
        v-if="user?.is_admin && message.sender"
        icon="i-lucide-user-round-x"
        color="neutral"
        variant="soft"
        :disabled="listBusy || message.block_listed"
        @click="listSender('block')"
      >
        Block sender
      </UButton>
      <UButton
        icon="i-lucide-download"
        color="neutral"
        variant="soft"
        :disabled="!message.stored"
        @click="download"
      >
        Download EML
      </UButton>
      <UButton
        v-if="message.verdict === 'quarantine' && !message.released_at"
        icon="i-lucide-mail-plus"
        color="warning"
        variant="soft"
        :disabled="busy"
        @click="action('/release', 'Released and re-scanned')"
      >
        Release
      </UButton>
      <UButton
        v-else-if="message.stored"
        icon="i-lucide-send"
        color="neutral"
        variant="soft"
        :disabled="busy"
        @click="action('/resend', 'Resent')"
      >
        Resend
      </UButton>
    </div>

    <!-- Meta -->
    <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <UCard>
        <p class="text-xs uppercase text-muted font-semibold mb-1">From</p>
        <p class="truncate">{{ message.sender || '—' }}</p>
        <p class="text-xs text-muted truncate mt-1 font-mono">
          {{ message.client_ip || '' }}<span v-if="message.client_ip && message.client_country"> · {{ message.client_country }}</span>
        </p>
      </UCard>
      <UCard>
        <p class="text-xs uppercase text-muted font-semibold mb-1">To</p>
        <p class="truncate">{{ message.recipients.join(', ') || '—' }}</p>
      </UCard>
      <UCard>
        <p class="text-xs uppercase text-muted font-semibold mb-1">Received</p>
        <p>{{ fmtDate(message.received_at) }}</p>
        <p class="text-xs text-muted mt-1">
          Queue <span class="font-mono">{{ message.postfix_queue_id || '—' }}</span>
        </p>
      </UCard>
      <UCard>
        <p class="text-xs uppercase text-muted font-semibold mb-1">Score</p>
        <ScoreRuler
          :score="message.score"
          :weight="message.signal_weight"
          :thresholds="thresholds || null"
          hide-label
        />
        <div class="flex flex-wrap gap-1 mt-1">
          <UBadge v-if="message.scanned" color="neutral" variant="subtle">scanned</UBadge>
          <UBadge v-if="message.allow_listed" color="success" variant="subtle">allow-listed</UBadge>
          <UBadge v-if="message.block_listed" color="error" variant="subtle">block-listed</UBadge>
          <UBadge v-if="message.learned" color="info" variant="subtle">learned {{ message.learned }}</UBadge>
          <UBadge v-if="message.released_at" color="warning" variant="subtle">released</UBadge>
        </div>
      </UCard>
    </div>

    <!-- Relay path: the parsed Received chain, origin first (#260) -->
    <section v-if="detail?.relay_path.length" class="space-y-2">
      <h2 class="text-lg font-semibold flex items-center gap-2 flex-wrap">
        <UIcon name="i-lucide-route" class="size-5" />
        Relay path
        <span class="text-muted text-sm font-normal">
          {{ detail.relay_path.length }} {{ detail.relay_path.length === 1 ? 'hop' : 'hops' }}
        </span>
        <UBadge
          v-if="detail.originating_ip"
          color="primary"
          variant="subtle"
          class="ml-auto font-mono"
        >
          originating IP {{ detail.originating_ip }}<template v-if="originatingHop?.country"> · {{ originatingHop.country }}</template>
        </UBadge>
      </h2>
      <div class="rounded-lg border border-default divide-y divide-default">
        <div
          v-for="hop in detail.relay_path"
          :key="hop.position"
          class="px-4 py-3 flex items-start gap-3"
          :class="hop.is_originating ? 'bg-primary/5' : ''"
        >
          <span class="text-xs font-mono text-muted w-5 text-right shrink-0 pt-0.5">
            {{ hop.position + 1 }}
          </span>
          <UIcon
            :name="hop.is_originating ? 'i-lucide-map-pin' : 'i-lucide-arrow-down'"
            class="size-4 mt-0.5 shrink-0"
            :class="hop.is_originating ? 'text-primary' : 'text-muted'"
          />
          <div class="min-w-0 flex-1 space-y-1">
            <div
              v-if="hop.from_host || hop.rdns || hop.by_host"
              class="flex items-baseline gap-2 flex-wrap text-sm"
            >
              <span class="font-semibold break-all">{{ hop.from_host || hop.rdns || 'unknown sender' }}</span>
              <UIcon name="i-lucide-arrow-right" class="size-3.5 text-muted self-center shrink-0" />
              <span class="break-all">{{ hop.by_host || 'unknown receiver' }}</span>
              <UBadge v-if="hop.is_originating" color="primary" variant="subtle" size="sm">
                originating IP
              </UBadge>
              <UBadge v-if="hop.ip && !hop.is_public" color="neutral" variant="subtle" size="sm">
                internal
              </UBadge>
            </div>
            <p v-if="hop.rdns && hop.rdns !== hop.from_host" class="text-xs text-muted">
              rDNS <span class="font-mono">{{ hop.rdns }}</span>
            </p>
            <div class="flex items-center gap-2 flex-wrap text-xs">
              <span v-if="hop.ip" class="font-mono">{{ hop.ip }}</span>
              <UBadge v-if="hop.country" color="primary" variant="subtle" size="sm">
                {{ hop.country }}
              </UBadge>
              <span class="text-muted">{{ fmtDate(hop.timestamp) }}</span>
            </div>
            <p
              v-if="!hop.from_host && !hop.rdns && !hop.by_host && !hop.ip && !hop.timestamp"
              class="text-sm text-muted italic"
            >
              Unparsed Received header
            </p>
          </div>
        </div>
      </div>
      <p class="text-xs text-muted flex items-start gap-1.5">
        <UIcon name="i-lucide-info" class="size-3.5 mt-0.5 shrink-0" />
        Origin-first order. The originating IP is the first public hop — a hint, not proof: Received headers are unauthenticated and can be forged.
      </p>
    </section>

    <!-- Signals: the differentiator, visible (#239) -->
    <SignalsPanel :signals="detail?.signals ?? []" :weight="message.signal_weight" />

    <!-- Symbols -->
    <section v-if="detail?.scan_reports.length" class="space-y-2">
      <h2 class="text-lg font-semibold flex items-center gap-2">
        <UIcon name="i-lucide-list-checks" class="size-5" />
        Symbols
        <span class="text-muted text-sm font-normal">
          ({{ detail.scan_reports.length }})
        </span>
      </h2>
      <div class="rounded-lg border border-default divide-y divide-default">
        <div
          v-for="report in detail.scan_reports"
          :key="report.symbol"
          class="flex items-baseline gap-3 px-4 py-2"
        >
          <code class="text-sm">{{ report.symbol }}</code>
          <span
            class="text-sm font-mono"
            :class="report.score > 0 ? 'text-error' : 'text-success'"
          >
            {{ report.score > 0 ? '+' : '' }}{{ report.score.toFixed(1) }}
          </span>
          <span class="text-sm text-muted truncate">{{ report.description || '' }}</span>
        </div>
      </div>
    </section>

    <!-- RBL -->
    <section v-if="detail?.rbl_reports.length" class="space-y-2">
      <h2 class="text-lg font-semibold flex items-center gap-2">
        <UIcon name="i-lucide-globe" class="size-5" />
        RBL results
      </h2>
      <div class="rounded-lg border border-default divide-y divide-default">
        <div v-for="rbl in detail.rbl_reports" :key="rbl.name" class="flex items-center gap-3 px-4 py-2">
          <code class="text-sm">{{ rbl.name }}</code>
          <UBadge :color="rbl.listed ? 'error' : 'success'" variant="subtle">
            {{ rbl.listed ? 'listed' : 'clear' }}
          </UBadge>
          <span class="text-sm text-muted truncate">{{ rbl.response || '' }}</span>
        </div>
      </div>
    </section>

    <!-- Preview -->
    <section v-if="preview?.html || preview?.text" class="space-y-2">
      <h2 class="text-lg font-semibold flex items-center gap-2">
        <UIcon name="i-lucide-eye" class="size-5" />
        Safe preview
      </h2>
      <iframe
        v-if="preview?.html"
        :srcdoc="preview.html"
        sandbox=""
        class="w-full h-96 rounded-lg border border-default bg-white"
        title="Message preview"
      />
      <pre
        v-else-if="preview?.text"
        class="p-4 rounded-lg border border-default whitespace-pre-wrap text-sm overflow-x-auto"
      >{{ preview.text }}</pre>
    </section>

    <!-- Headers -->
    <section class="space-y-2">
      <button
        class="text-lg font-semibold flex items-center gap-2 cursor-pointer"
        @click="headersOpen = !headersOpen"
      >
        <UIcon name="i-lucide-chevrons-down" class="size-5 transition-transform" :class="headersOpen ? 'rotate-180' : ''" />
        Headers
        <span class="text-muted text-sm font-normal">({{ detail?.headers.length || 0 }})</span>
      </button>
      <div v-if="headersOpen" class="rounded-lg border border-default divide-y divide-default">
        <div v-for="header in detail?.headers" :key="header.position" class="px-4 py-2">
          <span class="font-semibold text-sm">{{ header.name }}:</span>
          <span class="text-sm text-muted break-all font-mono">{{ header.value }}</span>
        </div>
      </div>
    </section>

    <!-- Transport log -->
    <section v-if="detail?.transport_log.length" class="space-y-2">
      <h2 class="text-lg font-semibold flex items-center gap-2">
        <UIcon name="i-lucide-truck" class="size-5" />
        Transport log
      </h2>
      <div class="rounded-lg border border-default divide-y divide-default">
        <div
          v-for="entry in detail.transport_log"
          :key="entry.occurred_at"
          class="flex items-baseline gap-3 px-4 py-2 text-sm"
        >
          <UBadge color="neutral" variant="subtle">{{ entry.event }}</UBadge>
          <span class="text-muted">{{ fmtDate(entry.occurred_at) }}</span>
          <span class="truncate">{{ entry.detail || '' }}</span>
        </div>
      </div>
    </section>
  </div>

  <div v-else class="p-8 text-center text-muted">
    <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
  </div>
</template>
