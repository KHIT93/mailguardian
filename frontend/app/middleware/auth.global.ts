// Route protection: console pages need a signed-in session.

export default defineNuxtRouteMiddleware((to) => {
  const token = useCookie<string | null>('mg_token')
  const publicPages = ['/', '/login']
  if (!token.value && !publicPages.includes(to.path)) {
    return navigateTo('/login')
  }
})
