<script setup lang="ts">
// Messages (#253): the split view is the console's signature — the list
// on the left, the selected message on the right with its score ruler.
// Filters, sorting and paging live in the URL; rows stack on phones.

import type { MessagePage, MessageRead, MetricThreshold } from '~/types/api'
import {
  bulkDeleteMessagesApiV1MessagesBulkDeletePost,
  listMessagesApiV1MessagesGet,
} from '~/lib/client/sdk.gen'

useHead({ title: 'Messages — MailGuardian' })

const toast = useToast()
const route = useRoute()
const { user } = useAuth()

const PAGE_SIZE = 25

// --- filters, sorting and paging: all in the URL -------------------------
const { state: filters, active: filtersActive, reset: resetFilters } = useQueryState({
  verdict: 'all',
  search: '',
  domain_uuid: '',
  sort: 'received_at',
  order: 'desc',
  page: '0',
  selected: '',
})

// External navigation (domain switcher, drill-through links) changes
// the query without remounting; pull it into the state.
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

const query = computed(() => ({
  ...(filters.verdict !== 'all' ? { verdict: filters.verdict } : {}),
  ...(filters.search ? { search: filters.search } : {}),
  ...(filters.domain_uuid ? { domain_uuid: filters.domain_uuid } : {}),
  sort: filters.sort,
  order: filters.order,
  limit: PAGE_SIZE,
  offset: offset.value,
}))

const { data: page, pending, error, status, refresh } = await useAsyncData<MessagePage | null>(
  'messages-list',
  async () => {
    const result = await listMessagesApiV1MessagesGet({ query: query.value })
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true, watch: [query] },
)

const loading = computed(() => pending.value || status.value === 'idle')

watchDebounced(
  () => filters.search,
  () => (filters.page = '0'),
  { debounce: 300 },
)

const items = computed<MessageRead[]>(() => page.value?.items ?? [])

// --- row selection and bulk delete ---------------------------------------
const rowSelection = ref<Record<string, boolean>>({})
const selectedCount = computed(() => Object.values(rowSelection.value).filter(Boolean).length)
const selectedUuids = computed(() =>
  Object.entries(rowSelection.value)
    .filter(([, value]) => value)
    .map(([uuid]) => uuid),
)

function clearSelection() {
  rowSelection.value = {}
}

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
    clearSelection()
    confirmDelete.value = false
    await refresh()
  } catch {
    toast.add({ title: 'Delete failed', color: 'error' })
  } finally {
    deleting.value = false
  }
}

// --- split view: the selected message -------------------------------------
const selectedUuid = computed(() => filters.selected || '')

function selectRow(row: MessageRead) {
  filters.selected = String(row.uuid)
}

const showPanel = computed(() => !!selectedUuid.value)

// --- mobile: select mode replaces row links --------------------------------
const selectMode = ref(false)
const filterSlideoverOpen = ref(false)

// --- table columns --------------------------------------------------------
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
    accessorKey: 'verdict',
    header: 'Verdict',
    meta: { class: { th: 'w-44', td: 'w-44' } },
  },
  {
    accessorKey: 'score',
    header: 'Score',
    meta: { class: { th: 'w-16 text-right', td: 'w-16 text-right' } },
  },
]

const sortColumns: Record<string, string> = {
  received_at: 'received_at',
  score: 'score',
}

function onSorting(sorting: { id: string, desc: boolean }[]) {
  const first = sorting[0]
  if (!first || !(first.id in sortColumns)) return
  filters.sort = sortColumns[first.id] || 'received_at'
  filters.order = first.desc ? 'desc' : 'asc'
}

// The thresholds feed the score ruler in the panel.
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

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

function dayLabel(value: string) {
  const date = new Date(value)
  const today = new Date()
  const yesterday = new Date()
  yesterday.setDate(today.getDate() - 1)
  if (date.toDateString() === today.toDateString()) return 'Today'
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return date.toLocaleDateString()
}

// The first row of each day carries the day label (long lists stay
// scannable; quarantine groups by day the same way).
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
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Messages</h1>
      <UBadge v-if="filters.domain_uuid" color="primary" variant="subtle">
        one domain
        <button class="ml-1" aria-label="Clear domain filter" @click="filters.domain_uuid = ''">
          <UIcon name="i-lucide-x" class="size-3.5 inline" />
        </button>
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

    <LearnFeedback v-if="user?.is_admin" />

    <!-- Filters: inline on sm+, slideover on phones -->
    <div class="flex flex-wrap items-center gap-2">
      <div class="hidden sm:flex items-center gap-2">
        <USelect
          v-model="filters.verdict"
          :items="[
            { label: 'All verdicts', value: 'all' },
            { label: 'Delivered', value: 'deliver' },
            { label: 'Marked as spam', value: 'add_header' },
            { label: 'Quarantined', value: 'quarantine' },
            { label: 'Rejected', value: 'reject' },
          ]"
          class="w-44"
          @update:model-value="filters.page = '0'"
        />
        <UInput
          v-model="filters.search"
          placeholder="Search sender, subject, recipient, queue id…"
          icon="i-lucide-search"
          class="w-64"
        />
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
            <UFormField label="Verdict">
              <USelect
                v-model="filters.verdict"
                :items="[
                  { label: 'All verdicts', value: 'all' },
                  { label: 'Delivered', value: 'deliver' },
                  { label: 'Marked as spam', value: 'add_header' },
                  { label: 'Quarantined', value: 'quarantine' },
                  { label: 'Rejected', value: 'reject' },
                ]"
                class="w-full"
                @update:model-value="filters.page = '0'"
              />
            </UFormField>
            <UFormField label="Search">
              <UInput
                v-model="filters.search"
                placeholder="Sender, subject, recipient, queue id…"
                icon="i-lucide-search"
                class="w-full"
              />
            </UFormField>
            <UButton block variant="outline" color="neutral" icon="i-lucide-x" @click="resetFilters()">
              Clear filters
            </UButton>
          </div>
        </template>
      </USlideover>
    </div>

    <div class="grid gap-4" :class="showPanel ? 'lg:grid-cols-[1fr,20rem] xl:grid-cols-[1fr,24rem]' : ''">
      <div class="space-y-4 min-w-0">
        <UCard :ui="{ body: 'p-0 sm:p-0' }">
          <DataTable
            v-model:row-selection="rowSelection"
            :data="items"
            :columns="columns"
            :total="page?.total ?? 0"
            :loading="loading"
            :error="error"
            error-what="messages"
            selectable
            :page-size="PAGE_SIZE"
            :initial-sorting="[{ id: filters.sort, desc: filters.order === 'desc' }]"
            :filters-active="filtersActive"
            :mobile="[
              { key: 'sender', label: 'Sender' },
              { key: 'subject', label: 'Subject' },
              { key: 'verdict', label: 'Verdict' },
              { key: 'received_at', label: 'Received' },
            ]"
            :row-to="selectMode ? undefined : (row: MessageRead) => `/messages/${row.uuid}`"
            empty-icon="i-lucide-inbox"
            empty-next-step="Messages appear here as the milter registers them."
            @page="value => filters.page = String(Math.floor(value / PAGE_SIZE))"
            @sorting="onSorting"
            @retry="refresh()"
            @clear="resetFilters()"
            @select="row => !selectMode && selectRow(row)"
          >
            <template #received_at-cell="{ row }">
              <div class="text-sm">
                <span v-if="dayOf[row.original.uuid]" class="block text-[11px] uppercase font-semibold text-dimmed">
                  {{ dayOf[row.original.uuid] }}
                </span>
                <span class="text-muted">{{ fmtDate(row.original.received_at) }}</span>
              </div>
            </template>

            <template #sender-cell="{ row }">
              <div class="text-sm truncate">{{ row.original.sender || '—' }}</div>
            </template>

            <template #subject-cell="{ row }">
              <NuxtLink
                :to="`/messages/${row.original.uuid}`"
                class="text-sm truncate hover:underline"
                @click.stop
              >
                {{ row.original.subject || '(no subject)' }}
              </NuxtLink>
            </template>

            <template #verdict-cell="{ row }">
              <div class="flex items-center gap-1 flex-wrap">
                <VerdictBadge :verdict="row.original.verdict" />
                <UBadge v-if="row.original.allow_listed" color="success" variant="subtle" icon="i-lucide-check">
                  allow
                </UBadge>
                <UBadge v-if="row.original.block_listed" color="error" variant="subtle" icon="i-lucide-ban">
                  block
                </UBadge>
                <UBadge
                  v-if="row.original.learned"
                  :color="row.original.learned === 'spam' ? 'error' : 'success'"
                  variant="subtle"
                >
                  learned {{ row.original.learned }}
                </UBadge>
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
      </div>

      <!-- Split view: the selected message beside the list -->
      <UCard v-if="showPanel" class="lg:sticky lg:top-4 h-fit">
        <template #header>
          <div class="flex items-center justify-between gap-2">
            <span class="font-semibold text-sm truncate">Selected message</span>
            <UButton
              variant="ghost"
              color="neutral"
              icon="i-lucide-x"
              aria-label="Close panel"
              @click="filters.selected = ''"
            />
          </div>
        </template>
        <MessageDetailPanel
          :uuid="selectedUuid"
          :thresholds="thresholds || null"
          @close="filters.selected = ''"
        />
      </UCard>
    </div>

    <ConfirmAction
      v-model:open="confirmDelete"
      :title="`Delete ${selectedCount} message${selectedCount === 1 ? '' : 's'}?`"
      description="They are removed with all their records and stored EML files. This cannot be undone."
      :confirm-label="`Delete ${selectedCount} message${selectedCount === 1 ? '' : 's'}`"
      :loading="deleting"
      @confirm="bulkDelete"
    />
  </div>
</template>
