import { expect, test } from '@playwright/test'

// The quality bar from #257, as an automated browser test: sign in,
// find a message, release it. Runs against a seeded backend — the
// demo administrator and the held "Verify your PayPal" message come
// from `mgctl seed-demo` (see the e2e job in CI and scripts/e2e.sh).
//
// The second test guards the differentiator (#239): the seeded
// flagship — fully authenticated, never seen before — must show the
// Signals panel with its prose and the two-score story.

// Surface failures when a test fails: client-side errors, console
// errors, and any HTTP response the stack answered with 4xx/5xx (the
// URL pinpoints which endpoint misbehaved).
function surfaceFailures(page: import('@playwright/test').Page) {
  page.on('pageerror', error => console.log('PAGEERROR:', error.message))
  page.on('console', message => {
    if (message.type() === 'error') console.log('CONSOLE:', message.text())
  })
  page.on('response', response => {
    if (response.status() >= 400) {
      console.log(`HTTP ${response.status()}: ${response.request().method()} ${response.url()}`)
    }
  })
}

async function signInAsAdmin(page: import('@playwright/test').Page) {
  await page.goto('/login')
  // Fill and click only once Nuxt has mounted: before hydration the
  // submit button would fire a native form GET instead of the handler.
  // app.vue marks <html> with data-app-ready on mount.
  await page.waitForFunction(
    () => document.documentElement.dataset.appReady === 'true',
  )
  // The sign-in form labels its fields (no placeholders since the 2.1
  // login redesign), so select by label — exact, or the "Show password"
  // toggle's aria-label also matches.
  await page.getByLabel('Email').fill('admin@demo.example')
  await page.getByLabel('Password', { exact: true }).fill('mailguardian-demo')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  // the administrator lands on the Overview with the role navigation
  await expect(page).toHaveURL(/\/dashboard$/)
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible()
  // The sidebar gains its admin items once /auth/me resolves; wait for
  // the settled navigation — clicking mid-render misplaces the pointer.
  await expect(
    page.getByRole('link', { name: 'Overview', exact: true }),
  ).toBeVisible()
  await expect(page.getByRole('link', { name: 'Audit log', exact: true })).toBeVisible()
}

test('sign in, find a message, release it', async ({ page }) => {
  surfaceFailures(page)

  await signInAsAdmin(page)

  // --- find a held message ---------------------------------------------
  await page.getByRole('link', { name: 'Quarantine', exact: true }).click()
  await expect(page).toHaveURL(/\/quarantine$/)
  await expect(
    page.getByPlaceholder('Search sender, subject, recipient, queue id…'),
  ).toBeVisible()

  await page
    .getByPlaceholder('Search sender, subject, recipient, queue id…')
    .fill('Verify your PayPal')
  // The table renders its desktop and stacked-phone rows side by side
  // (one hidden by CSS), so the subject matches twice — .first() it.
  await expect(
    page.getByText('Verify your PayPal account now').first(),
  ).toBeVisible()

  // --- open it and release after the built-in re-scan -------------------
  // the quarantine rows link through their Open detail action; the same
  // stacked-phone duplication doubles that link, so .first() it too
  await page
    .getByRole('link', { name: /Open detail for message from paypa1/ })
    .first()
    .click()
  await expect(page).toHaveURL(/\/messages\//)
  await expect(page.getByRole('button', { name: 'Mark spam' })).toBeVisible()

  await page.getByRole('button', { name: 'Release', exact: true }).click()
  // Exact on purpose: for the first second a toast exists, Reka UI also
  // renders a hidden aria-live mirror ("Notification Released and
  // re-scanned") for screen readers — a plain getByText matches both
  // and dies on strict mode. Exact matches only the visible title.
  await expect(page.getByText('Released and re-scanned', { exact: true })).toBeVisible()
  // one released badge from the message, one more from the transport
  // entry the release wrote — either way, the state is visible
  await expect(page.getByText('released', { exact: true }).first()).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Release', exact: true }),
  ).toBeHidden()
})

test('the signals panel explains a signal-quarantined message', async ({ page }) => {
  surfaceFailures(page)

  await signInAsAdmin(page)

  // --- find the flagship: authenticated, first contact, quarantined -----
  await page.getByRole('link', { name: 'Messages', exact: true }).click()
  await expect(page).toHaveURL(/\/messages$/)
  await page
    .getByPlaceholder('Search sender, subject, recipient, queue id…')
    .fill('accessed from a new device')
  // The table renders its desktop and stacked-phone rows side by side
  // (one hidden by CSS), so the subject matches twice — .first() it.
  await expect(
    page.getByText('Your account was accessed from a new device').first(),
  ).toBeVisible()
  await page
    .getByRole('link', { name: 'Your account was accessed from a new device' })
    .first()
    .click()
  await expect(page).toHaveURL(/\/messages\//)

  // The attribution line: Rspamd's own words beside what was enforced.
  await expect(page.getByText('Rspamd said')).toBeVisible()
  await expect(page.getByText('and it was quarantined.')).toBeVisible()

  // The panel: prose per signal — two fired, one quiet with its reason.
  await expect(page.getByText('2 of 3 fired')).toBeVisible()
  await expect(page.getByText(/first message from security@trusted-bank\.example/)).toBeVisible()
  await expect(page.getByText(/spoofed or newly compromised mailbox/)).toBeVisible()
  await expect(page.getByText(/nothing unusual/)).toBeVisible()

  // The two-score story on the ruler: Rspamd's own score and the weight.
  await expect(page.getByText(/Rspamd 3\.0 · signals \+2/)).toBeVisible()
})
