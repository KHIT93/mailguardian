<script setup lang="ts" generic="T extends object">
// One UTable wrapper (#253): server-side sorting, filtering and paging,
// row selection, and the shared states — skeleton loading, "No mail
// yet" vs "No matches", and what-failed-with-Retry. On phones the rows
// stack (`mobile` picks the fields); nothing depends on hover.

import type { TableColumn } from '@nuxt/ui'
import type { PaginationState, SortingState } from '@tanstack/vue-table'

type Sorting = { id: string, desc: boolean }
type MobileField = { key: string, label: string }

const props = withDefaults(
  defineProps<{
    /** Rows for the current page (server-side data). */
    data: T[]
    /** TanStack column defs; a select column is prepended when selectable. */
    columns: TableColumn<T>[]
    /** Total rows on the server (drives the pager). */
    total: number
    loading?: boolean
    /** Truthy when the request failed — shows the retry state. */
    error?: unknown
    /** What could not be loaded, in plain words. */
    errorWhat?: string
    selectable?: boolean
    pageSize?: number
    initialSorting?: Sorting[]
    emptyIcon?: string
    /** Suggested next step when there is no data at all. */
    emptyNextStep?: string
    /** Filters produced zero rows (vs. nothing exists). */
    filtersActive?: boolean
    /** Fields shown when rows stack on phones. */
    mobile?: MobileField[]
    /** Where a row links to; rows without one only select. */
    rowTo?: (row: T) => string | undefined
    /** Row identity for selection state and links. */
    getRowId?: (row: T) => string
  }>(),
  {
    loading: false,
    error: undefined,
    errorWhat: 'the list',
    selectable: false,
    pageSize: 25,
    initialSorting: () => [],
    emptyIcon: 'i-lucide-inbox',
    emptyNextStep: '',
    filtersActive: false,
    mobile: () => [],
    rowTo: undefined,
    getRowId: (row: T) => String((row as Record<string, unknown>).uuid ?? ''),
  },
)

const emit = defineEmits<{
  'update:rowSelection': [value: Record<string, boolean>]
  select: [row: T]
  page: [offset: number]
  sorting: [sorting: Sorting[]]
  retry: []
  clear: []
}>()

const rowSelection = defineModel<Record<string, boolean>>('rowSelection', { default: () => ({}) })

const pagination = ref<PaginationState>({ pageIndex: 0, pageSize: props.pageSize })
const sorting = ref<SortingState>(props.initialSorting)

watch(() => props.pageSize, (size) => {
  pagination.value = { pageIndex: 0, pageSize: size }
})

watch(pagination, value => {
  emit('page', value.pageIndex * value.pageSize)
}, { deep: true })

watch(sorting, value => {
  pagination.value = { ...pagination.value, pageIndex: 0 }
  emit('sorting', value as Sorting[])
}, { deep: true })

const tableColumns = computed<TableColumn<T>[]>(() => {
  if (!props.selectable) return props.columns
  return [
    { id: 'select', meta: { class: { th: 'w-10', td: 'w-10' } } } as TableColumn<T>,
    ...props.columns,
  ]
})

const allSelected = computed(
  () => props.data.length > 0 && props.data.every(row => rowSelection.value[props.getRowId(row)]),
)

const someSelected = computed(
  () =>
    props.data.some(row => rowSelection.value[props.getRowId(row)]) &&
    !allSelected.value,
)

function toggleAll() {
  const next = !allSelected.value
  const updated = { ...rowSelection.value }
  for (const row of props.data) {
    updated[props.getRowId(row)] = next
  }
  rowSelection.value = updated
}

function toggleRow(row: T) {
  const key = props.getRowId(row)
  const updated = { ...rowSelection.value, [key]: !rowSelection.value[key] }
  rowSelection.value = updated
}

function cellProps(row: T, key: string) {
  // Mobile rows are plain data; the desktop table passes TanStack Row
  // objects. One slot shape serves both: `row.original` is the data.
  return {
    row: { original: row, id: props.getRowId(row) },
    getValue: () => (row as Record<string, unknown>)[key],
  }
}
</script>

<template>
  <ErrorState
    v-if="error"
    :what="errorWhat"
    @retry="emit('retry')"
  />

  <div v-else class="relative">
    <UTable
      :data="data"
      :columns="tableColumns"
      :loading="loading"
      :pagination="pagination"
      :sorting="sorting"
      :row-selection="rowSelection"
      :get-row-id="(row: T) => getRowId(row)"
      sticky="header"
      :pagination-options="{ manualPagination: true, rowCount: total }"
      :sorting-options="{ manualSorting: true }"
      :row-selection-options="{ enableRowSelection: true }"
      class="hidden sm:block"
      :ui="{ tr: data.length === 0 ? 'h-64' : '' }"
      :on-select="(_event, row) => emit('select', row.original)"
      @update:pagination="value => value && (pagination = value)"
      @update:sorting="value => value && (sorting = value)"
      @update:row-selection="value => value && emit('update:rowSelection', value)"
    >
      <template v-if="selectable" #select-header>
        <UCheckbox
          :model-value="allSelected"
          :indeterminate="someSelected"
          aria-label="Select all rows on this page"
          @update:model-value="toggleAll"
        />
      </template>
      <template v-if="selectable" #select-cell="{ row }">
        <UCheckbox
          :model-value="row.getIsSelected()"
          :aria-label="`Select row ${row.id}`"
          @update:model-value="value => row.toggleSelected(!!value)"
          @click.stop
        />
      </template>

      <template #loading>
        <div class="p-4 space-y-3">
          <USkeleton
            v-for="row in 6"
            :key="row"
            class="h-9 w-full rounded-md"
          />
        </div>
      </template>

      <template #empty>
        <EmptyState
          :icon="emptyIcon"
          :next-step="emptyNextStep"
          :filters-active="filtersActive && data.length === 0"
          @clear="emit('clear')"
        >
          <slot name="empty-next-step" />
        </EmptyState>
      </template>

      <template
        v-for="(_, name) in ($slots as Record<string, unknown>)"
        :key="name"
        #[name]="slotProps: any"
      >
        <slot :name="name" v-bind="slotProps ?? {}" />
      </template>
    </UTable>

    <!-- Phones: rows stack as labeled fields, selection via checkboxes -->
    <div v-if="mobile.length" class="sm:hidden divide-y divide-default">
      <div v-if="loading" class="p-4 space-y-3">
        <USkeleton v-for="row in 4" :key="row" class="h-16 w-full rounded-md" />
      </div>
      <EmptyState
        v-else-if="data.length === 0"
        :icon="emptyIcon"
        :next-step="emptyNextStep"
        :filters-active="filtersActive"
        @clear="emit('clear')"
      >
        <slot name="empty-next-step" />
      </EmptyState>
      <template v-else>
        <component
          :is="rowTo ? 'NuxtLink' : 'div'"
          v-for="row in data"
          :key="getRowId(row)"
          :to="rowTo ? rowTo(row) : undefined"
          class="block px-4 py-3"
          @click="emit('select', row)"
        >
          <div class="flex items-start gap-2">
            <UCheckbox
              v-if="selectable"
              :model-value="!!rowSelection[getRowId(row)]"
              :aria-label="`Select row ${getRowId(row)}`"
              class="pt-1"
              @update:model-value="() => toggleRow(row)"
              @click.stop
            />
            <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5 min-w-0 flex-1">
              <div
                v-for="field in mobile"
                :key="field.key"
                class="min-w-0 basis-full"
              >
                <p class="text-xs text-muted uppercase">{{ field.label }}</p>
                <div class="text-sm min-w-0">
                  <slot :name="`${field.key}-cell`" v-bind="cellProps(row, field.key)" />
                </div>
              </div>
            </div>
          </div>
        </component>
      </template>
    </div>
  </div>
</template>
