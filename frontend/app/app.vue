<script setup lang="ts">
useHead({
  title: 'MailGuardian',
})

// A deterministic "the client app has mounted" marker: SSR paints the
// shell, but only hydration makes interactions live (the e2e browser
// test waits for it before touching forms).
onMounted(() => {
  document.documentElement.dataset.appReady = 'true'
})
</script>

<template>
  <UApp>
    <NuxtLayout>
      <NuxtPage />
    </NuxtLayout>
  </UApp>
</template>
