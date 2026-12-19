// https://nuxt.com/docs/api/configuration/nuxt-config
export default defineNuxtConfig({
  compatibilityDate: '2026-12-01',
  devtools: { enabled: true },

  modules: ['@nuxt/ui'],

  css: ['~/assets/css/main.css'],

  runtimeConfig: {
    public: {
      // Backend API base URL (set NUXT_PUBLIC_API_BASE in production).
      apiBase: 'http://localhost:8000',
    },
  },
})
