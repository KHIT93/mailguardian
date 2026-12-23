// Route protection: console pages need a signed-in session.
// The page is remembered so sign-in can return to it (#252).

export default defineNuxtRouteMiddleware((to) => {
  const token = useCookie<string | null>('mg_token')
  const publicPages = ['/', '/login']
  if (!token.value && !publicPages.includes(to.path)) {
    return navigateTo({ path: '/login', query: { redirect: to.fullPath } })
  }
})
