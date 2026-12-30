<script setup lang="ts">
// The fleet (#240): every node with its own state — kind, version,
// the last heartbeat's services, queue, disk and load — and the two
// dispatch paths: queue actions and forcing the policy re-render.
// Registering a node is the deliberate act that lets a machine join;
// disabling one is the retire switch.

import type { NodeCommandRead, NodeQueuePage, NodeRead } from '~/lib/client/types.gen'
import { z } from 'zod'
import {
  createNodeApiV1NodesPost,
  dispatchPolicySyncApiV1NodesNodeUuidPolicySyncPost,
  dispatchQueueActionApiV1NodesNodeUuidQueueQueueIdActionPost,
  listNodeCommandsApiV1NodesNodeUuidCommandsGet,
  listNodesApiV1NodesGet,
  nodeQueueApiV1NodesNodeUuidQueueGet,
  updateNodeApiV1NodesNodeUuidPatch,
} from '~/lib/client/sdk.gen'

useHead({ title: 'Nodes — MailGuardian' })

const toast = useToast()

const { data: nodes, pending, status, error, refresh } = await useAsyncData<NodeRead[] | null>(
  'nodes-list',
  async () => {
    const result = await listNodesApiV1NodesGet()
    if (result.error) throw result.error
    return result.data ?? null
  },
  { server: false, lazy: true },
)

const loading = computed(() => pending.value || status.value === 'idle')
const items = computed<NodeRead[]>(() => nodes.value ?? [])

type ReportService = { up: boolean | null, version: string | null }
type Report = {
  services?: Record<string, ReportService>
  queue?: { depth: number, oldest_age_minutes: number | null, entries: ReportQueueEntry[] }
  disk_percent?: number
  load?: Record<string, number>
}

function report(node: NodeRead): Report {
  return (node.last_report ?? {}) as Report
}

function nodeStatus(node: NodeRead): { label: string, color: 'success' | 'error' | 'warning' | 'neutral' } {
  if (!node.enabled) return { label: 'disabled', color: 'neutral' }
  if (node.offline) return { label: 'offline', color: 'error' }
  if (node.last_seen_at) return { label: 'online', color: 'success' }
  return { label: 'never seen', color: 'warning' }
}

function kindColor(node: NodeRead): 'primary' | 'neutral' {
  return node.kind === 'primary' ? 'primary' : 'neutral'
}

function fmtDate(value: string | null) {
  return value ? new Date(value).toLocaleString() : '—'
}

function fmtAge(minutes: number | null) {
  if (minutes === null || minutes === undefined) return '—'
  if (minutes < 1) return 'under a minute'
  if (minutes < 60) return `${Math.round(minutes)} min`
  return `${Math.round(minutes / 60)} h`
}

function serviceIcon(name: string) {
  if (name === 'rspamd') return 'i-lucide-radar'
  if (name === 'postfix') return 'i-lucide-send'
  if (name === 'redis') return 'i-lucide-database'
  if (name === 'clamav') return 'i-lucide-virus'
  return 'i-lucide-server'
}

function upColor(up: boolean | null) {
  return up === true ? 'success' : up === false ? 'error' : 'neutral'
}

// --- selected node: services, queue, commands ------------------------------

const selected = ref<NodeRead | null>(null)

function select(node: NodeRead) {
  selected.value = node
  queue.value = null
  commands.value = []
  void loadNodeData()
}

async function loadNodeData() {
  const node = selected.value
  if (!node) return
  const [queueResult, commandsResult] = await Promise.all([
    nodeQueueApiV1NodesNodeUuidQueueGet({ path: { node_uuid: node.uuid } }),
    listNodeCommandsApiV1NodesNodeUuidCommandsGet({ path: { node_uuid: node.uuid } }),
  ])
  queue.value = queueResult.data ?? null
  commands.value = commandsResult.data ?? []
}

type ReportQueueEntry = {
  queue_id: string
  queue_name: string
  arrival_time: string
  message_size: number
  sender: string
  recipients: Array<{ address: string, delay_reason: string | null }>
}

const queue = ref<NodeQueuePage | null>(null)
const commands = ref<NodeCommandRead[]>([])

const queueEntries = computed<ReportQueueEntry[]>(() =>
  (queue.value?.entries ?? []) as ReportQueueEntry[],
)

function fmtSize(size: number) {
  if (size > 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`
  if (size > 1024) return `${(size / 1024).toFixed(1)} kB`
  return `${size} B`
}

// Queue actions are dispatched (#240): the node's poll claims them,
// runs postsuper locally and answers on the row — refresh shows how
// they ended.
const busyQueueId = ref<string | null>(null)

async function dispatchQueueAction(entry: ReportQueueEntry, action: 'hold' | 'release' | 'requeue') {
  const node = selected.value
  if (!node) return
  busyQueueId.value = entry.queue_id
  try {
    await dispatchQueueActionApiV1NodesNodeUuidQueueQueueIdActionPost({
      path: { node_uuid: node.uuid, queue_id: entry.queue_id, action },
    })
    toast.add({ title: `Dispatched: ${entry.queue_id} will be ${action}d on ${node.hostname}`, color: 'success' })
    await loadNodeData()
  } catch {
    toast.add({ title: `Could not dispatch ${action} for ${entry.queue_id}`, color: 'error' })
  } finally {
    busyQueueId.value = null
  }
}

const confirmDelete = ref<ReportQueueEntry | null>(null)
const deleting = ref(false)

async function dispatchDelete() {
  const node = selected.value
  const entry = confirmDelete.value
  if (!node || !entry) return
  deleting.value = true
  try {
    await dispatchQueueActionApiV1NodesNodeUuidQueueQueueIdActionPost({
      path: { node_uuid: node.uuid, queue_id: entry.queue_id, action: 'delete' },
    })
    toast.add({ title: `Dispatched: ${entry.queue_id} will be deleted on ${node.hostname}`, color: 'success' })
    confirmDelete.value = null
    await loadNodeData()
  } catch {
    toast.add({ title: `Could not dispatch delete for ${entry.queue_id}`, color: 'error' })
  } finally {
    deleting.value = false
  }
}

async function dispatchPolicySync() {
  const node = selected.value
  if (!node) return
  try {
    await dispatchPolicySyncApiV1NodesNodeUuidPolicySyncPost({
      path: { node_uuid: node.uuid },
    })
    toast.add({ title: `Policy re-render dispatched to ${node.hostname}`, color: 'success' })
    await loadNodeData()
  } catch {
    toast.add({ title: `Could not dispatch policy re-render to ${node.hostname}`, color: 'error' })
  }
}

// Enable/disable: the retire switch. Disabling states what stops.
const confirmDisable = ref<NodeRead | null>(null)
const toggling = ref(false)

async function setEnabled(node: NodeRead, enabled: boolean) {
  toggling.value = true
  try {
    await updateNodeApiV1NodesNodeUuidPatch({
      path: { node_uuid: node.uuid },
      body: { enabled },
    })
    toast.add({
      title: enabled
        ? `${node.hostname} is enabled`
        : `${node.hostname} is disabled — no dispatch, no offline notices`,
      color: 'success',
    })
    confirmDisable.value = null
    await refresh()
    const refreshed = items.value.find(item => item.uuid === node.uuid)
    if (refreshed) selected.value = refreshed
  } catch {
    toast.add({ title: 'Could not update the node', color: 'error' })
  } finally {
    toggling.value = false
  }
}

// --- register node ---------------------------------------------------------

const registerOpen = ref(false)
const saving = ref(false)
const form = reactive<{ hostname: string, kind: 'agent' | 'primary', address: string }>({
  hostname: '',
  kind: 'agent',
  address: '',
})
const formError = ref<string | null>(null)

const registerSchema = z.object({
  hostname: z.string().trim().min(1, 'The hostname is required'),
  kind: z.enum(['primary', 'agent']),
  address: z.string().trim(),
})

async function registerNode() {
  formError.value = null
  saving.value = true
  try {
    await createNodeApiV1NodesPost({
      body: {
        hostname: form.hostname.trim(),
        kind: form.kind,
        address: form.address.trim() || null,
      },
    })
    toast.add({
      title: `Registered ${form.hostname.trim()}`,
      description: 'The node can start its agent now — it refuses to run until this row existed.',
      color: 'success',
    })
    registerOpen.value = false
    form.hostname = ''
    form.address = ''
    await refresh()
  } catch (submitError: unknown) {
    const detail = (submitError as { data?: { detail?: string } })?.data?.detail
    formError.value = detail || 'Could not register the node'
  } finally {
    saving.value = false
  }
}

const commandColor = (row: NodeCommandRead) =>
  row.status === 'done' ? 'success' : row.status === 'error' ? 'error' : 'warning'
</script>

<template>
  <div class="space-y-6">
    <div class="flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-bold flex-1">Nodes</h1>
      <UButton
        icon="i-lucide-plus"
        @click="registerOpen = true"
      >
        Register node
      </UButton>
    </div>

    <div v-if="loading" class="text-center text-muted py-8">
      <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin inline" />
    </div>

    <ErrorState v-else-if="error" what="the fleet" @retry="refresh()" />

    <div v-else-if="items.length === 0" class="text-center text-muted py-12 space-y-3">
      <UIcon name="i-lucide-network" class="size-10 text-dimmed" />
      <p class="text-sm font-medium">No nodes registered</p>
      <p class="text-sm max-w-xs mx-auto">
        Register this machine's peers to let them join the fleet — an
        agent refuses to run until its row exists here.
      </p>
      <UButton icon="i-lucide-plus" @click="registerOpen = true">Register node</UButton>
    </div>

    <template v-else>
      <!-- The fleet: one card per node, its own state in its own words -->
      <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <UCard
          v-for="node in items"
          :key="node.uuid"
          :ui="{ body: 'h-full' }"
          class="h-full cursor-pointer transition-colors"
          :class="selected?.uuid === node.uuid ? 'border-primary ring ring-primary/30' : 'hover:border-accented'"
          @click="select(node)"
        >
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <UIcon
                :name="node.kind === 'primary' ? 'i-lucide-shield-check' : 'i-lucide-server'"
                class="size-5 shrink-0"
                :class="node.kind === 'primary' ? 'text-primary' : 'text-muted'"
              />
              <span class="font-semibold truncate">{{ node.hostname }}</span>
            </div>
            <UBadge :color="nodeStatus(node).color" variant="subtle">
              {{ nodeStatus(node).label }}
            </UBadge>
          </div>
          <div class="flex items-center gap-2 mt-2">
            <UBadge :color="kindColor(node)" variant="subtle">{{ node.kind }}</UBadge>
            <span class="text-xs text-muted truncate">{{ node.version || '—' }}</span>
          </div>
          <dl class="mt-3 space-y-1 text-xs text-muted">
            <div class="flex justify-between gap-2">
              <dt>Queue</dt>
              <dd class="tabular-nums">{{ report(node).queue?.depth ?? '—' }}</dd>
            </div>
            <div class="flex justify-between gap-2">
              <dt>Disk</dt>
              <dd class="tabular-nums">
                {{ report(node).disk_percent !== undefined ? `${report(node).disk_percent}%` : '—' }}
              </dd>
            </div>
            <div class="flex justify-between gap-2">
              <dt>Last seen</dt>
              <dd class="truncate">{{ fmtDate(node.last_seen_at) }}</dd>
            </div>
          </dl>
        </UCard>
      </div>

      <!-- The selected node: its services, its queue, its commands -->
      <UCard v-if="selected">
        <template #header>
          <div class="flex flex-wrap items-center gap-3">
            <span class="font-semibold">{{ selected.hostname }}</span>
            <UBadge :color="nodeStatus(selected).color" variant="subtle">
              {{ nodeStatus(selected).label }}
            </UBadge>
            <div class="flex-1" />
            <UButton
              icon="i-lucide-refresh-cw"
              variant="ghost"
              color="neutral"
              :loading="toggling"
              @click="loadNodeData()"
            >
              Refresh
            </UButton>
            <UButton
              icon="i-lucide-sliders-horizontal"
              variant="soft"
              :disabled="!selected.enabled"
              @click="dispatchPolicySync()"
            >
              Re-render policy
            </UButton>
            <UButton
              v-if="selected.enabled"
              icon="i-lucide-power-off"
              variant="ghost"
              color="neutral"
              @click="confirmDisable = selected"
            >
              Disable
            </UButton>
            <UButton
              v-else
              icon="i-lucide-power"
              variant="ghost"
              color="neutral"
              :loading="toggling"
              @click="setEnabled(selected, true)"
            >
              Enable
            </UButton>
          </div>
        </template>

        <div class="space-y-4">
          <!-- Services, from the last heartbeat -->
          <div v-if="Object.keys(report(selected).services ?? {}).length" class="grid gap-3 sm:grid-cols-4">
            <div
              v-for="(service, name) in report(selected).services"
              :key="name"
              class="border border-default rounded-lg p-3"
            >
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-1.5 min-w-0">
                  <UIcon :name="serviceIcon(String(name))" class="size-4 text-primary shrink-0" />
                  <span class="text-sm font-medium capitalize truncate">{{ name }}</span>
                </div>
                <UBadge :color="upColor(service.up)" variant="subtle">
                  {{ service.up === true ? 'up' : service.up === false ? 'down' : 'unknown' }}
                </UBadge>
              </div>
              <p class="text-xs text-muted mt-1 truncate">{{ service.version || '—' }}</p>
            </div>
          </div>

          <!-- The queue, as of the last heartbeat -->
          <div>
            <div class="flex items-center gap-2 mb-2">
              <h2 class="text-sm font-semibold">Queue</h2>
              <span class="text-xs text-muted">
                from the last report{{ queue?.as_of ? ` — ${fmtDate(queue.as_of)}` : '' }}
              </span>
              <span v-if="queue?.depth && queueEntries.length < queue.depth" class="text-xs text-muted">
                (showing {{ queueEntries.length }} of {{ queue.depth }})
              </span>
            </div>
            <p v-if="queue && !queue.available" class="text-sm text-muted py-2">
              {{ selected.hostname }} has not reported a queue yet.
            </p>
            <p v-else-if="queueEntries.length === 0" class="text-sm text-muted py-2">
              The queue is empty.
            </p>
            <div v-else class="divide-y divide-default rounded-lg border border-default">
              <div
                v-for="entry in queueEntries"
                :key="entry.queue_id"
                class="flex flex-wrap items-center gap-2 px-3 py-2"
              >
                <span class="font-mono text-xs w-32 truncate" :title="entry.queue_id">
                  {{ entry.queue_id }}
                </span>
                <UBadge color="neutral" variant="subtle">{{ entry.queue_name }}</UBadge>
                <span class="text-sm text-muted flex-1 min-w-0 truncate">
                  {{ entry.sender }}
                  <UIcon name="i-lucide-arrow-right" class="size-3 inline" />
                  {{ entry.recipients.map(r => r.address).join(', ') }}
                </span>
                <span class="text-xs text-muted tabular-nums">{{ fmtSize(entry.message_size) }}</span>
                <div class="flex gap-1">
                  <UButton
                    size="xs"
                    variant="ghost"
                    color="neutral"
                    :loading="busyQueueId === entry.queue_id"
                    @click="dispatchQueueAction(entry, 'hold')"
                  >
                    Hold
                  </UButton>
                  <UButton
                    size="xs"
                    variant="ghost"
                    color="neutral"
                    :loading="busyQueueId === entry.queue_id"
                    @click="dispatchQueueAction(entry, 'release')"
                  >
                    Release
                  </UButton>
                  <UButton
                    size="xs"
                    variant="ghost"
                    color="neutral"
                    :loading="busyQueueId === entry.queue_id"
                    @click="dispatchQueueAction(entry, 'requeue')"
                  >
                    Requeue
                  </UButton>
                  <UButton
                    size="xs"
                    variant="ghost"
                    color="error"
                    icon="i-lucide-trash-2"
                    aria-label="Delete queue entry"
                    @click="confirmDelete = entry"
                  />
                </div>
              </div>
            </div>
          </div>

          <!-- Dispatched commands: how they ended -->
          <div v-if="commands.length">
            <h2 class="text-sm font-semibold mb-2">Recent commands</h2>
            <div class="divide-y divide-default rounded-lg border border-default">
              <div
                v-for="row in commands"
                :key="row.uuid"
                class="flex flex-wrap items-center gap-2 px-3 py-2 text-sm"
              >
                <UBadge :color="commandColor(row)" variant="subtle">{{ row.status }}</UBadge>
                <span class="font-mono text-xs">{{ row.command }}</span>
                <span class="text-muted text-xs flex-1 min-w-0 truncate">
                  {{ row.result || row.error || 'waiting for the node to claim it' }}
                </span>
                <span class="text-xs text-muted">{{ fmtDate(row.created_at) }}</span>
              </div>
            </div>
          </div>
        </div>
      </UCard>
    </template>

    <!-- Register node -->
    <USlideover v-model:open="registerOpen" title="Register node" description="The act that lets a machine join the fleet.">
      <template #body>
        <UForm
          :schema="registerSchema"
          :state="form"
          class="space-y-4"
          @submit="registerNode()"
        >
          <UFormField label="Hostname" name="hostname" required hint="The fleet name the node reports as (MG_NODE_NAME).">
            <UInput v-model="form.hostname" class="w-full" placeholder="mx2.example.org" />
          </UFormField>
          <UFormField label="Kind" name="kind" required>
            <USelect
              v-model="form.kind"
              :items="[
                { label: 'Agent — a thin node reporting to the primary', value: 'agent' },
                { label: 'Primary — this console\'s own node', value: 'primary' },
              ]"
              class="w-full"
            />
          </UFormField>
          <UFormField label="Address" name="address" hint="Optional — an IP or contact address for the operator's eye.">
            <UInput v-model="form.address" class="w-full" placeholder="10.0.0.2" />
          </UFormField>
          <p v-if="formError" class="text-sm text-error">{{ formError }}</p>
          <div class="flex justify-end gap-2 pt-2">
            <UButton variant="ghost" color="neutral" @click="registerOpen = false">Cancel</UButton>
            <UButton type="submit" :loading="saving">Register</UButton>
          </div>
        </UForm>
      </template>
    </USlideover>

    <!-- Destructive steps state what they do -->
    <ConfirmAction
      :open="confirmDelete !== null"
      title="Delete queued message?"
      :description="confirmDelete ? `Delete ${confirmDelete.queue_id} on ${selected?.hostname}? The node's poll will run postsuper.` : ''"
      confirm-label="Delete"
      :loading="deleting"
      @update:open="value => !value && (confirmDelete = null)"
      @confirm="dispatchDelete()"
    />
    <ConfirmAction
      :open="confirmDisable !== null"
      title="Disable node?"
      :description="confirmDisable ? `${confirmDisable.hostname} stops receiving dispatched commands and stops raising offline notices; its agent also refuses to start while disabled.` : ''"
      confirm-label="Disable"
      confirm-icon="i-lucide-power-off"
      :loading="toggling"
      @update:open="value => !value && (confirmDisable = null)"
      @confirm="confirmDisable && setEnabled(confirmDisable, false)"
    />
  </div>
</template>
