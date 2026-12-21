<script setup lang="ts">
import type { MessagePage, MessagePreview, MessageRead } from '~/types/api'

useHead({ title: 'Quarantine — MailGuardian' })

const toast = useToast()

const search = ref('')
const receivedFrom = ref('')
const receivedTo = ref('')
const showReleased = ref(false)
const offset = ref(0)
const limit = 25

const query = computed(() => ({
  verdict: 'quarantine',
  released: showReleased.value ? undefined : false,
  ...(search.value ? { search: search.value } : {}),
  ...(receivedFrom.value ? { received_from: new Date(receivedFrom.value).toISOString() } : {}),
  ...(receivedTo.value ? { received_to: new Date(receivedTo.value).toISOString() } : {}),
  limit,
  offset: offset.value,
}))

const { data: page, pending, status, refresh } = await useAsyncData<MessagePage>(
  'quarantine',
  () => apiFetch<MessagePage>('/api/v1/messages', { query: query.value }),
  { server: false, lazy: true, watch: [query] },
)

// `server: false` skips the fetch during SSR, where `pending` is false
// and `status` stays 'idle'; treat that as loading too so the server and
// client render the same spinner (no hydration mismatch).
const loading = computed(() => pending.value || status.value === 'idle')

watchDebounced([search, receivedFrom, receivedTo, showReleased], () => {
  offset.value = 0
}, { debounce: 300 })

// --- selection ------------------------------------------------------------
const selected = ref<Record<string, boolean>>({})
const selectedUuids = computed(() =>
  (page.value?.items || []).filter(m => selected.value[m.uuid]).map(m => m.uuid),
)
const allSelected = computed(
  () =>
    !!page.value?.items.length &&
    page.value.items.every(m => selected.value[m.uuid]),
)
function toggleAll() {
  const next = !allSelected.value
  for (const m of page.value?.items || []) selected.value[m.uuid] = next
}

// --- bulk delete ----------------------------------------------------------
const confirmOpen = ref(false)
const deleting = ref(false)

async function bulkDelete() {
  if (selectedUuids.value.length === 0) return
  deleting.value = true
  try {
    const result = await apiFetch<{ deleted: string[]; missing: string[] }>(
      '/api/v1/messages/bulk-delete',
      { method: 'POST', body: { uuids: selectedUuids.value } },
    )
    const missing = result.missing.length
    toast.add({
      title: `Deleted ${result.deleted.length} message${result.deleted.length === 1 ? '' : 's'}${missing ? `, ${missing} already gone` : ''}`,
      color: missing ? 'warning' : 'success',
    })
    selected.value = {}
    confirmOpen.value = false
    await refresh()
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Delete failed', color: 'error' })
  } finally {
    deleting.value = false
  }
}

// --- row actions ----------------------------------------------------------
const previewUuid = ref<string | null>(null)
const preview = ref<MessagePreview | null>(null)
const previewLoading = ref(false)

async function togglePreview(message: MessageRead) {
  if (previewUuid.value === message.uuid) {
    previewUuid.value = null
    return
  }
  previewUuid.value = message.uuid
  preview.value = null
  previewLoading.value = true
  try {
    preview.value = await apiFetch<MessagePreview>(
      `/api/v1/messages/${message.uuid}/preview`,
    )
  } catch {
    toast.add({ title: 'Preview failed', color: 'error' })
    previewUuid.value = null
  } finally {
    previewLoading.value = false
  }
}

const busyUuid = ref<string | null>(null)

async function release(message: MessageRead) {
  busyUuid.value = message.uuid
  try {
    await apiFetch(`/api/v1/messages/${message.uuid}/release`, { method: 'POST' })
    toast.add({ title: 'Released after re-scan', color: 'success' })
    await refresh()
  } catch (error: unknown) {
    const detail = (error as { data?: { detail?: string } })?.data?.detail
    toast.add({ title: detail || 'Release failed', color: 'error' })
  } finally {
    busyUuid.value = null
  }
}

async function download(message: MessageRead) {
  try {
    const blob = await apiFetch<Blob>(`/api/v1/messages/${message.uuid}/download`, {
      responseType: 'blob',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${message.uuid}.eml`
    link.click()
    URL.revokeObjectURL(url)
  } catch {
    toast.add({ title: 'Download failed', color: 'error' })
  }
}

function fmtDate(value: string) {
  return new Date(value).toLocaleString()
}

const hasPrev = computed(() => offset.value > 0)
const hasNext = computed(() => !!page.value && offset.value + limit < page.value.total)
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Quarantine</h1>
      <UCheckbox
        v-model="showReleased"
        label="Show released"
        class="text-sm"
        @update:model-value="offset = 0"
      />
      <UButton
        icon="i-lucide-trash-2"
        color="error"
        variant="soft"
        :disabled="selectedUuids.length === 0"
        @click="confirmOpen = true"
      >
        Delete selected
        <UBadge
          v-if="selectedUuids.length"
          color="error"
          variant="solid"
          class="ml-1"
        >
          {{ selectedUuids.length }}
        </UBadge>
      </UButton>
    </div>

    <div class="flex flex-wrap items-center gap-3">
      <UInput
        v-model="search"
        placeholder="Search sender or subject…"
        icon="i-lucide-search"
        class="w-64"
      />
      <UPopover>
        <UButton
          variant="ghost"
          color="neutral"
          icon="i-lucide-calendar"
          label="Date range"
        />
        <template #content>
          <div class="p-4 space-y-3">
            <UFormField label="Received from">
              <UInput v-model="receivedFrom" type="datetime-local" class="w-56" />
            </UFormField>
            <UFormField label="Received to">
              <UInput v-model="receivedTo" type="datetime-local" class="w-56" />
            </UFormField>
          </div>
        </template>
      </UPopover>
    </div>

    <UCard :ui="{ body: 'p-0 sm:p-0' }">
      <div v-if="loading" class="p-8 text-center text-muted">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
      </div>

      <div v-else-if="!page || page.items.length === 0" class="p-8 text-center text-muted">
        Nothing is being held. The quarantine is empty.
      </div>

      <div v-else class="divide-y divide-default">
        <div
          class="hidden sm:grid grid-cols-12 gap-2 px-4 py-2 text-xs font-semibold text-muted uppercase items-center"
        >
          <div class="col-span-1"><UCheckbox :model-value="allSelected" @update:model-value="toggleAll" /></div>
          <div class="col-span-3">Received</div>
          <div class="col-span-3">Sender</div>
          <div class="col-span-3">Subject</div>
          <div class="col-span-2 text-right">Actions</div>
        </div>

        <template v-for="m in page.items" :key="m.uuid">
          <div class="grid grid-cols-12 gap-2 px-4 py-3 hover:bg-elevated transition-colors items-center">
            <div class="col-span-2 sm:col-span-1">
              <UCheckbox v-model="selected[m.uuid]" />
            </div>
            <div class="col-span-10 sm:col-span-3 text-sm text-muted truncate">
              {{ fmtDate(m.received_at) }}
            </div>
            <div class="col-span-6 sm:col-span-3 text-sm truncate">{{ m.sender }}</div>
            <div class="col-span-6 sm:col-span-3 text-sm truncate">
              {{ m.subject || '—' }}
              <UBadge v-if="m.released_at" color="success" variant="subtle" class="ml-1">
                released
              </UBadge>
            </div>
            <div class="col-span-12 sm:col-span-2 flex sm:justify-end gap-1">
              <UTooltip text="Safe preview">
                <UButton
                  variant="ghost"
                  color="neutral"
                  icon="i-lucide-eye"
                  aria-label="Preview"
                  @click="togglePreview(m)"
                />
              </UTooltip>
              <UTooltip v-if="!m.released_at" text="Release after re-scan">
                <UButton
                  variant="ghost"
                  color="warning"
                  icon="i-lucide-mail-plus"
                  aria-label="Release"
                  :loading="busyUuid === m.uuid"
                  @click="release(m)"
                />
              </UTooltip>
              <UTooltip text="Download EML">
                <UButton
                  variant="ghost"
                  color="neutral"
                  icon="i-lucide-download"
                  aria-label="Download"
                  @click="download(m)"
                />
              </UTooltip>
              <UTooltip text="Full detail">
                <UButton
                  variant="ghost"
                  color="neutral"
                  icon="i-lucide-arrow-up-right"
                  :to="`/messages/${m.uuid}`"
                  aria-label="Open detail"
                />
              </UTooltip>
            </div>
          </div>

          <div v-if="previewUuid === m.uuid" class="px-4 pb-4 bg-muted/25">
            <div v-if="previewLoading" class="py-6 text-center text-muted">
              <UIcon name="i-lucide-loader-circle" class="size-5 animate-spin inline" />
            </div>
            <div v-else-if="preview?.html || preview?.text" class="pt-3">
              <iframe
                v-if="preview?.html"
                :srcdoc="preview.html"
                sandbox=""
                class="w-full h-72 rounded-lg border border-default bg-white"
                title="Message preview"
              />
              <pre
                v-else-if="preview?.text"
                class="p-3 rounded-lg border border-default whitespace-pre-wrap text-sm overflow-x-auto"
              >{{ preview.text }}</pre>
            </div>
            <p v-else class="py-3 text-sm text-muted">No previewable body parts.</p>
          </div>
        </template>
      </div>

      <div
        v-if="page && page.total > limit"
        class="flex items-center justify-between border-t border-default px-4 py-2 text-sm text-muted"
      >
        <span>{{ offset + 1 }}–{{ Math.min(offset + limit, page.total) }} of {{ page.total }}</span>
        <div class="flex gap-1">
          <UButton
            :disabled="!hasPrev"
            variant="ghost"
            color="neutral"
            icon="i-lucide-chevron-left"
            aria-label="Previous page"
            @click="offset = Math.max(0, offset - limit); refresh()"
          />
          <UButton
            :disabled="!hasNext"
            variant="ghost"
            color="neutral"
            icon="i-lucide-chevron-right"
            aria-label="Next page"
            @click="offset = offset + limit; refresh()"
          />
        </div>
      </div>
    </UCard>

    <UModal v-model:open="confirmOpen" title="Delete selected messages?">
      <template #body>
        <p class="text-sm text-muted">
          {{ selectedUuids.length }} message{{ selectedUuids.length === 1 ? '' : 's' }}
          will be removed with all records and stored EML files. This cannot be undone.
        </p>
      </template>
      <template #footer>
        <div class="flex justify-end gap-2 w-full">
          <UButton variant="ghost" color="neutral" @click="confirmOpen = false">
            Cancel
          </UButton>
          <UButton
            color="error"
            icon="i-lucide-trash-2"
            :loading="deleting"
            @click="bulkDelete"
          >
            Delete permanently
          </UButton>
        </div>
      </template>
    </UModal>
  </div>
</template>
