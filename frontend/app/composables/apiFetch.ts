// Shared API helper: bearer token + backend base URL + session expiry.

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
    onResponseError({ response }) {
      // An expired session sends the operator back to sign-in, and the
      // sign-in page returns them to where they were (see auth.global).
      if (response.status === 401 && token.value && path !== '/api/v1/auth/login') {
        token.value = null
        const route = useRoute()
        const target = route.fullPath && route.fullPath !== '/'
          ? `/login?redirect=${encodeURIComponent(route.fullPath)}`
          : '/login'
        navigateTo(target, { replace: true })
      }
    },
  })
}
