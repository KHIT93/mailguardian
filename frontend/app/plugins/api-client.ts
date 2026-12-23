// The generated API client (see `npm run generate:api`): bearer auth
// from the session cookie and the session-expiry redirect, wired once
// for every SDK call.

import { client } from '~/lib/client/client.gen'

export default defineNuxtPlugin(() => {
  const config = useRuntimeConfig()
  const token = useCookie<string | null>('mg_token')

  client.setConfig({ baseUrl: config.public.apiBase })

  client.interceptors.request.use((request) => {
    if (token.value) {
      request.headers.set('Authorization', `Bearer ${token.value}`)
    }
    return request
  })

  client.interceptors.error.use(async (error, response) => {
    // An expired session sends the operator back to sign-in, and the
    // sign-in page returns them to where they were (auth.global).
    if (response?.status === 401 && token.value) {
      token.value = null
      try {
        const route = useRoute()
        const target = route.fullPath && route.fullPath !== '/'
          ? `/login?redirect=${encodeURIComponent(route.fullPath)}`
          : '/login'
        await navigateTo(target, { replace: true })
      } catch {
        // Outside a Nuxt context the redirect is best-effort; the
        // caller still sees the 401 error it would have seen anyway.
      }
    }
    return error
  })
})
