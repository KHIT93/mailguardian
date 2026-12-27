<script setup lang="ts">
// Public landing page: the rebuild status lives outside the console
// shell, so it uses the blank layout.
definePageMeta({ layout: 'blank' })

const { data: health } = await useFetch<{ status: string; version: string }>(
  '/api/v1/health',
  {
    baseURL: useRuntimeConfig().public.apiBase,
    server: false,
    lazy: true,
  },
)

const stack = [
  {
    icon: 'i-lucide-server',
    label: 'FastAPI',
    description: 'Python control-plane API (uv-managed, SQLModel + Alembic).',
  },
  {
    icon: 'i-lucide-database',
    label: 'PostgreSQL',
    description: 'Single source of truth for domains, users, policy and messages.',
  },
  {
    icon: 'i-lucide-mail',
    label: 'Postfix + Rspamd',
    description: 'The mail core: MTA on bare metal, Rspamd as inline milter.',
  },
  {
    icon: 'i-lucide-shield-check',
    label: 'Signal Engine',
    description: 'Local, explainable behavioral scoring on top of Rspamd.',
  },
]

const phases = [
  { name: 'Phase 0', title: 'Foundation', status: 'done' },
  { name: 'Phase 1', title: 'First end-to-end mail path', status: 'done' },
  { name: 'Phase 1½', title: 'Identifiers & wiring', status: 'done' },
  { name: 'Phase 2', title: 'Policy & quarantine UX', status: 'done' },
  { name: 'Phase 2.1', title: 'UI polish & console refinements', status: 'done' },
  { name: 'Phase 3', title: 'Signal Engine MVP', status: 'done' },
  { name: 'Phase 4', title: 'Multi-node, packaging, launch', status: 'in progress' },
] as const

const statusColor = {
  done: 'success',
  'in progress': 'primary',
  planned: 'neutral',
} as const
</script>

<template>
  <div class="py-8 space-y-10 max-w-4xl mx-auto">
    <header class="space-y-4">
      <div class="flex items-center gap-3 flex-wrap">
        <UIcon name="i-lucide-mail-check" class="size-8 text-primary" />
        <h1 class="text-3xl font-bold">MailGuardian</h1>
        <UBadge variant="subtle">v3 rebuild</UBadge>
        <UButton
          to="/login"
          icon="i-lucide-log-in"
          class="ml-auto"
        >
          Sign in
        </UButton>
      </div>
      <p class="text-muted text-lg">
        Self-hosted mail-gateway control plane for Postfix + Rspamd — fully local,
        no cloud calls, no per-user licensing.
      </p>
    </header>

    <section>
      <UCard>
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2 font-semibold">
            <UIcon name="i-lucide-activity" class="size-5" />
            Backend status
          </div>
          <UBadge
            :color="health?.status === 'ok' ? 'success' : 'error'"
            variant="subtle"
          >
            {{ health ? (health.status === 'ok' ? 'online' : 'unreachable') : 'checking…' }}
          </UBadge>
        </div>
        <p class="text-sm text-muted mt-2">
          FastAPI control plane at
          <code class="text-default">localhost:8000</code>
          <span v-if="health?.version">— v{{ health.version }}</span>
        </p>
      </UCard>
    </section>

    <section class="grid gap-4 sm:grid-cols-2">
      <UCard v-for="item in stack" :key="item.label">
        <div class="flex items-start gap-3">
          <UIcon :name="item.icon" class="size-6 text-primary shrink-0 mt-0.5" />
          <div class="space-y-1">
            <p class="font-semibold">{{ item.label }}</p>
            <p class="text-sm text-muted">{{ item.description }}</p>
          </div>
        </div>
      </UCard>
    </section>

    <section class="space-y-3">
      <h2 class="text-lg font-semibold flex items-center gap-2">
        <UIcon name="i-lucide-map" class="size-5" />
        Roadmap
      </h2>
      <ul class="space-y-2">
        <li
          v-for="phase in phases"
          :key="phase.name"
          class="flex items-center justify-between gap-4 rounded-lg border border-default p-3"
        >
          <div class="flex items-center gap-3">
            <span class="text-sm font-medium text-muted w-20">{{ phase.name }}</span>
            <span>{{ phase.title }}</span>
          </div>
          <UBadge :color="statusColor[phase.status]" variant="subtle">
            {{ phase.status }}
          </UBadge>
        </li>
      </ul>
    </section>

    <footer class="text-sm text-muted flex items-center gap-2">
      <UIcon name="i-lucide-git-branch" class="size-4" />
      Working on <code class="text-default">rebuild/tech-stack</code>
    </footer>
  </div>
</template>
