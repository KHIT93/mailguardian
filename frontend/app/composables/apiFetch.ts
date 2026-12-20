// Shared API helper: bearer token + backend base URL.

export function apiFetch<T>(path: string, opts: Record<string, unknown> = {}) {
  const config = useRuntimeConfig()
  const token = useCookie<string | null>('mg_token')
  return $fetch<T>(path, {
    baseURL: config.public.apiBase,
    ...opts,
    headers: {
      ...(token.value ? { Authorization: `Bearer ${token.value}` } : {}),
      ...(opts.headers as Record<string, string> | undefined),
    },
  })
}
