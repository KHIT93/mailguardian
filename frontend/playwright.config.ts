import process from 'node:process'
import { defineConfig, devices } from '@playwright/test'

// The end-to-end browser test (#257): a real console against a seeded
// backend. Ports come from the environment so the local script (which
// avoids the dev stack's 3000/8000) and CI (which owns them) agree.

const frontendUrl = process.env.E2E_FRONTEND_URL || 'http://localhost:3000'
const backendUrl = process.env.E2E_BACKEND_URL || 'http://localhost:8000'
const port = new URL(frontendUrl).port || '3000'

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  use: {
    baseURL: frontendUrl,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
  ],
  webServer: {
    command: 'npm run preview',
    url: frontendUrl,
    // The scripted runs (scripts/e2e.sh) build fresh and must not reuse
    // a preview left over from another session — it serves an older
    // build and fails to boot the app.
    reuseExistingServer: !process.env.CI && !process.env.E2E_FRESH_SERVER,
    timeout: 120_000,
    env: {
      NUXT_PUBLIC_API_BASE: backendUrl,
      PORT: port,
    },
  },
})
