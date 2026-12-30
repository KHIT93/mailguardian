<script setup lang="ts">
// Quarantine (#253, closing the #229 note): reuses the messages table
// with the verdict pinned, groups rows by day, previews before release
// and deletes in bulk with a count-stating confirmation.

import type { MessagePage, MessageRead } from '~/types/api'
import {
  bulkDeleteMessagesApiV1MessagesBulkDeletePost,
  listMessagesApiV1MessagesGet,
  previewMessageApiV1MessagesMessageUuidPreviewGet,
  releaseMessageApiV1MessagesMessageUuidReleasePost,
} from '~/lib/client/sdk.gen'

useHead({ title: 'Quarantine — MailGuardian' })

const toast = useToast()
const route = useRoute()

const PAGE_SIZE = 25

// --- mobile: select mode and the filter slideover ---------------------------
const selectMode = ref(false)
const filterSlideoverOpen = ref(false)

// --- filters: URL state, verdict pinned to quarantine -----------------------
const { state: filters, active: filtersActive, reset: resetFilters } = useQueryState({
  search: '',
  domain_uuid: '',
  released: '0',
  page: '0',
})

watch(
  () => route.query.domain_uuid,
  value => {
    const next = typeof value === 'string' ? value : ''
    if (next !== filters.domain_uuid) {
      filters.domain_uuid = next
      filters.page = '0'
    }
  },
)

const offset = computed(() => Number(filters.page || '0') * PAGE_SIZE)
const showReleased = computed({
  get: () => filters.released !== '0',
  set: value => (filters.released = value ? '1' : '0'),
})

const query = computed(() => ({
  verdict: 'quarantine',
  ...(filters.released === '0' ? { released: false } : {}),
  ...(filters.search ? { search: filters.search } : {}),
  ...(filters.domain_uuid ? { domain_uuid: filters.domain_uuid } : {}),
  limit: PAGE_SIZE,
  offset: offset.value,
}))

const { data: page, pending, error, status, refresh } = await useAsyncData<MessagePage | null>(
  'quarantine-list',
  async () => {
    const result = await listMessagesApiV1MessagesGet({ query: query.value })
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true, watch: [query] },
)

const loading = computed(() => pending.value || status.value === 'idle')
const items = computed<MessageRead[]>(() => page.value?.items ?? [])

// --- grouping by day ------------------------------------------------------
function dayLabel(value: string) {
  const date = new Date(value)
  const today = new Date()
  const yesterday = new Date()
  yesterday.setDate(today.getDate() - 1)
  if (date.toDateString() === today.toDateString()) return 'Today'
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return date.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })
}

const dayOf = computed(() => {
  const labels: Record<string, string> = {}
  let lastDay = ''
  for (const m of items.value) {
    const day = new Date(m.received_at).toDateString()
    labels[m.uuid] = day !== lastDay ? dayLabel(m.received_at) : ''
    lastDay = day
  }
  return labels
})

// --- bulk delete ----------------------------------------------------------
const rowSelection = ref<Record<string, boolean>>({})
const selectedCount = computed(() => Object.values(rowSelection.value).filter(Boolean).length)
const selectedUuids = computed(() =>
  Object.entries(rowSelection.value)
    .filter(([, value]) => value)
    .map(([uuid]) => uuid),
)

const confirmDelete = ref(false)
const deleting = ref(false)

async function bulkDelete() {
  if (selectedUuids.value.length === 0) return
  deleting.value = true
  try {
    const result = await bulkDeleteMessagesApiV1MessagesBulkDeletePost({
      body: { uuids: selectedUuids.value },
    })
    const deleted = result.data?.deleted.length ?? 0
    const missing = result.data?.missing.length ?? 0
    toast.add({
      title: `Deleted ${deleted} message${deleted === 1 ? '' : 's'}${missing ? `, ${missing} already gone` : ''}`,
      color: missing ? 'warning' : 'success',
    })
    rowSelection.value = {}
    confirmDelete.value = false
    await refresh()
  } catch {
    toast.add({ title: 'Delete failed', color: 'error' })
  } finally {
    deleting.value = false
  }
}

// --- preview before release ----------------------------------------------
const previewOpen = ref(false)
const previewUuid = ref('')
const previewLoading = ref(false)
const previewHtml = ref<string | null>(null)
const previewText = ref<string | null>(null)
const releasing = ref(false)

async function openPreview(message: MessageRead) {
  previewUuid.value = message.uuid
  previewHtml.value = null
  previewText.value = null
  previewLoading.value = true
  previewOpen.value = true
  try {
    const result = await previewMessageApiV1MessagesMessageUuidPreviewGet({
      path: { message_uuid: message.uuid },
    })
    if (result.error) throw result.error
    previewHtml.value = result.data?.html ?? null
    previewText.value = result.data?.text ?? null
  } catch {
    toast.add({ title: 'Preview failed', color: 'error' })
    previewOpen.value = false
  } finally {
    previewLoading.value = false
  }
}

async function releaseSelected() {
  releasing.value = true
  try {
    const result = await releaseMessageApiV1MessagesMessageUuidReleasePost({
      path: { message_uuid: previewUuid.value },
    })
    if (result.error) throw result.error
    toast.add({ title: 'Released', color: 'success' })
    previewOpen.value = false
    await refresh()
  } catch (err: unknown) {
    const detail = (err as { detail?: string })?.detail
    toast.add({ title: detail || 'Release failed', color: 'error' })
  } finally {
    releasing.value = false
  }
}

const columns = [
  {
    accessorKey: 'received_at',
    header: 'Received',
    meta: { class: { th: 'w-36', td: 'w-36' } },
  },
  {
    accessorKey: 'sender',
    header: 'Sender',
    meta: { class: { th: 'w-48', td: 'w-48' } },
  },
  { accessorKey: 'subject', header: 'Subject' },
  {
    accessorKey: 'score',
    header: 'Score',
    meta: { class: { th: 'w-16 text-right', td: 'w-16 text-right' } },
  },
  {
    accessorKey: 'actions',
    header: '',
    meta: { class: { th: 'w-28', td: 'w-28' } },
  },
]

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

// How long a held message has left under retention (#268), in plain
// words; nothing when it is not held or kept forever.
function timeLeft(expiresAt?: string | null) {
  if (!expiresAt) return null
  const hours = (new Date(expiresAt).getTime() - Date.now()) / 3_600_000
  if (hours < 1) return 'under an hour left'
  if (hours < 48) return `${Math.round(hours / 24)} day${Math.round(hours / 24) === 1 ? '' : 's'} left`
  return `${Math.round(hours / 24)} days left`
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Quarantine</h1>
      <UBadge v-if="page" variant="subtle" :color="page.total ? 'warning' : 'success'">
        {{ page.total }} held
      </UBadge>
      <UButton
        class="sm:hidden"
        :variant="selectMode ? 'solid' : 'outline'"
        color="neutral"
        icon="i-lucide-check-square"
        @click="selectMode = !selectMode"
      >
        {{ selectMode ? 'Done selecting' : 'Select' }}
      </UButton>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="hidden sm:flex items-center gap-2">
        <UInput
          v-model="filters.search"
          placeholder="Search sender, subject, recipient, queue id…"
          icon="i-lucide-search"
          class="w-64"
        />
        <UCheckbox v-model="showReleased" label="Show released" class="text-sm" />
      </div>
      <UButton
        class="sm:hidden"
        variant="outline"
        color="neutral"
        icon="i-lucide-sliders-horizontal"
        @click="filterSlideoverOpen = true"
      >
        Filters
      </UButton>
      <USlideover v-model:open="filterSlideoverOpen" title="Filters">
        <template #body>
          <div class="space-y-4">
            <UFormField label="Search">
              <UInput
                v-model="filters.search"
                placeholder="Sender, subject, recipient, queue id…"
                icon="i-lucide-search"
                class="w-full"
              />
            </UFormField>
            <UCheckbox v-model="showReleased" label="Show released" class="text-sm" />
            <UButton block variant="outline" color="neutral" icon="i-lucide-x" @click="resetFilters()">
              Clear filters
            </UButton>
          </div>
        </template>
      </USlideover>
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <DataTable
        v-model:row-selection="rowSelection"
        :data="items"
        :columns="columns"
        :total="page?.total ?? 0"
        :loading="loading"
        :error="error"
        error-what="the quarantine"
        selectable
        :page-size="PAGE_SIZE"
        :filters-active="filtersActive"
        :mobile="[
          { key: 'sender', label: 'Sender' },
          { key: 'subject', label: 'Subject' },
          { key: 'received_at', label: 'Received' },
          { key: 'actions', label: '' },
        ]"
        :row-to="selectMode ? undefined : (row: MessageRead) => `/messages/${row.uuid}`"
        empty-icon="i-lucide-shield-check"
        empty-next-step="Nothing is being held. The quarantine fills when Rspamd's verdict is to store a message instead of delivering it."
        @page="value => filters.page = String(Math.floor(value / PAGE_SIZE))"
        @retry="refresh()"
        @clear="resetFilters()"
      >
        <template #received_at-cell="{ row }">
          <div class="text-sm">
            <span v-if="dayOf[row.original.uuid]" class="block text-[11px] uppercase font-semibold text-muted">
              {{ dayOf[row.original.uuid] }}
            </span>
            <span class="text-muted">{{ fmtDate(row.original.received_at) }}</span>
            <span
              v-if="timeLeft(row.original.expires_at)"
              class="block text-[11px] text-warning"
              :title="`Deleted ${new Date(row.original.expires_at!).toLocaleString()} — quarantine retention`"
            >
              {{ timeLeft(row.original.expires_at) }}
            </span>
          </div>
        </template>

        <template #sender-cell="{ row }">
          <div class="text-sm truncate">{{ row.original.sender || '—' }}</div>
        </template>

        <template #subject-cell="{ row }">
          <div class="text-sm truncate">
            {{ row.original.subject || '(no subject)' }}
            <UBadge v-if="row.original.released_at" color="success" variant="subtle" icon="i-lucide-mail-plus">
              released
            </UBadge>
          </div>
        </template>

        <template #score-cell="{ row }">
          <div class="text-sm text-right tabular-nums">
            {{ row.original.score !== null && row.original.score !== undefined ? row.original.score.toFixed(1) : '—' }}
          </div>
        </template>

        <template #actions-cell="{ row }">
          <div class="flex justify-end gap-1">
            <UTooltip text="Preview before release">
              <UButton
                v-if="row.original.stored"
                variant="ghost"
                color="neutral"
                icon="i-lucide-eye"
                :aria-label="`Preview message from ${row.original.sender || 'unknown sender'}`"
                @click.stop="openPreview(row.original)"
              />
            </UTooltip>
            <UTooltip text="Full detail">
              <UButton
                variant="ghost"
                color="neutral"
                icon="i-lucide-arrow-up-right"
                :aria-label="`Open detail for message from ${row.original.sender || 'unknown sender'}`"
                :to="`/messages/${row.original.uuid}`"
                @click.stop
              />
            </UTooltip>
          </div>
        </template>
      </DataTable>

      <div
        v-if="page && page.total > PAGE_SIZE"
        class="flex items-center justify-between border-t border-default px-4 py-2 text-sm text-muted"
      >
        <span class="tabular-nums">
          {{ offset + 1 }}–{{ Math.min(offset + PAGE_SIZE, page.total) }} of {{ page.total }}
        </span>
        <UPagination
          :model-value="Number(filters.page || '0') + 1"
          :page-count="Math.max(1, Math.ceil(page.total / PAGE_SIZE))"
          :total="page.total"
          @update:model-value="(value: number) => filters.page = String(value - 1)"
        />
      </div>
    </UCard>

    <BulkActionBar :count="selectedCount" noun="message">
      <UButton
        color="error"
        variant="soft"
        icon="i-lucide-trash-2"
        @click="confirmDelete = true"
      >
        Delete
      </UButton>
    </BulkActionBar>

    <ConfirmAction
      v-model:open="confirmDelete"
      :title="`Delete ${selectedCount} message${selectedCount === 1 ? '' : 's'}?`"
      description="They are removed with all their records and stored EML files. This cannot be undone."
      :confirm-label="`Delete ${selectedCount} message${selectedCount === 1 ? '' : 's'}`"
      :loading="deleting"
      @confirm="bulkDelete"
    />

    <!-- Preview before release: see it, then decide. -->
    <USlideover
      v-model:open="previewOpen"
      title="Held message"
      description="Safe preview — remote content and scripts are removed."
    >
      <template #body>
        <div v-if="previewLoading" class="py-8 text-center text-muted">
          <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
        </div>
        <template v-else>
          <iframe
            v-if="previewHtml"
            :srcdoc="previewHtml"
            sandbox=""
            class="w-full h-80 rounded-lg border border-default bg-white"
            title="Message preview"
          />
          <pre
            v-else-if="previewText"
            class="p-3 rounded-lg border border-default whitespace-pre-wrap text-sm overflow-x-auto"
          >{{ previewText }}</pre>
          <p v-else class="text-sm text-muted py-4 text-center">
            No previewable body parts.
          </p>
        </template>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 w-full">
          <UButton
            variant="ghost"
            color="neutral"
            :to="`/messages/${previewUuid}`"
            icon="i-lucide-arrow-up-right"
          >
            Full detail
          </UButton>
          <UButton
            color="warning"
            icon="i-lucide-mail-plus"
            :loading="releasing"
            @click="releaseSelected"
          >
            Release
          </UButton>
        </div>
      </template>
    </USlideover>
  </div>
</template>
