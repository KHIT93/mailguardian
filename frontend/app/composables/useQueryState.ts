// Filters and paging live in the URL (#253): shareable views, back
// button friendly, no lost state on reload.

/**
 * A reactive filter object synced to the route query.
 *
 * Values are plain strings; empty strings are dropped from the URL so
 * clean URLs stay clean. Writes are debounced so typing in a search box
 * does not spam the history.
 */
export function useQueryState<S extends Record<string, string>>(
  defaults: S,
  { debounce = 300 }: { debounce?: number } = {},
) {
  const route = useRoute()
  const router = useRouter()

  // Seed a plain record first (generic indexers are read-only), then
  // expose it with the page's literal key types for reads.
  const seeded: Record<string, string> = { ...defaults }
  for (const key of Object.keys(defaults)) {
    const fromUrl = route.query[key]
    seeded[key] =
      typeof fromUrl === 'string' && fromUrl !== '' ? fromUrl : (defaults[key] ?? '')
  }
  const state = reactive(seeded) as S
  // The reactive proxy is the write path; casts keep the generic's
  // literal key types for reads.
  const writeable = state as unknown as Record<string, string>

  let timer: ReturnType<typeof setTimeout> | null = null

  watch(
    state,
    () => {
      if (timer) clearTimeout(timer)
      timer = setTimeout(() => {
        const query: Record<string, string> = {}
        for (const [key, value] of Object.entries(seeded)) {
          if (value !== '' && value !== 'all') {
            query[key] = value
          }
        }
        router.replace({ query })
      }, debounce)
    },
    { deep: true },
  )

  /** Whether any filter differs from its default (drives "no matches"). */
  const active = computed(() =>
    Object.entries(defaults).some(([key, fallback]) => state[key] !== fallback),
  )

  function reset() {
    for (const key of Object.keys(defaults)) {
      writeable[key] = defaults[key] ?? ''
    }
  }

  return { state, active, reset }
}
