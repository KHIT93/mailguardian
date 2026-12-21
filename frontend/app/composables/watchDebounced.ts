import { watch } from 'vue'
import type { Ref } from 'vue'

/**
 * A debounced `watch` — the subset of VueUse's `watchDebounced` this
 * console uses.
 *
 * VueUse is NOT a dependency and its functions are not auto-imported
 * here; calling one anyway is a runtime ReferenceError that
 * `nuxt build` does not catch (it does not typecheck). This local
 * composable is auto-imported by Nuxt, so pages can keep the familiar
 * `watchDebounced(source, cb, { debounce })` call shape.
 */
export function watchDebounced<T>(
  source: Ref<T> | Ref<T[]> | (() => T) | (() => T[]),
  callback: () => void,
  options: { debounce?: number } = {},
) {
  const delay = options.debounce ?? 300
  let timer: ReturnType<typeof setTimeout> | undefined
  watch(source as never, () => {
    clearTimeout(timer)
    timer = setTimeout(callback, delay)
  })
}
