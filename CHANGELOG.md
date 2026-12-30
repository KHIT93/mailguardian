# Changelog

All notable changes to MailGuardian are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- The fleet: thin agents and a central console (#240) — the same
  binary takes an agent role on every extra node, and the database is
  the bus. An agent is `MG_NODE_ROLE=agent` plus the primary's
  PostgreSQL coordinates: it serves the milter, tails its own logs and
  runs exactly its own scheduler rows, hosting that loop inside the
  milter process (there is no API server on an agent). Scheduler tasks
  gained a node scope — `(name, node_id)` replaces the global name
  uniqueness — so the primary's control-plane jobs (outbox, alert and
  fleet watches, digests, retention, signals) run only on the primary
  while each node claims its own heartbeat, command poll and log
  tails. Fleet membership is a deliberate act: an agent refuses to
  start until its node row exists on the primary and is enabled
  (`mgctl nodes create <host> --kind agent`; disable is the retire
  switch), and every message the milter registers now carries its
  node. The console's Nodes page shows the fleet in each node's own
  words — kind, version, online/offline/never-seen, and the last
  heartbeat's services, queue, disk and load — with the register
  slideover, the enable/disable switch, and per-node queue actions
  that dispatch instead of executing inline. Dispatch is uniform
  across the fleet, the primary included: queue management
  (postsuper hold/release/requeue/delete) and forcing the policy
  re-render become `node_commands` rows the node's poll claims, runs
  through the same host-command seam the Dashboard owns, and answers
  on the row — audited at request time with the operator who asked.
  `mgctl` grows with it: `nodes list|show` carry the fleet state,
  `nodes enable|disable|policy-sync`, and `queue … --node <host>` for
  snapshot views and dispatched actions. Connectivity monitoring
  completes the staged catalogue: the primary's `fleet.checks` job
  watches every enabled agent's heartbeat against the grace period
  (`MG_NODE_OFFLINE_AFTER_SECONDS`, 5 minutes) and raises the
  `node.offline` notice through the outbox — one when a node goes
  silent, one when it returns, per-node dedupe threads, quiet for the
  class toggle and for disabled nodes. Rspamd stays centralized on
  Redis per the issue's design — agents point at the fleet's Redis
  and stay thin; the docs describe adding a node end to end
  (docs/install.md). Verified live against a two-process fleet on a
  scratch database: the unregistered agent's refusal, the first
  heartbeat landing on the node row, dispatch round trips, and the
  primary's own heartbeat — with the agents' honest reds on a machine
  with no mail core.
- The quarantine digest (#269) — the notification cluster's last
  class, and the only opt-in one: nothing sends until
  `MG_NOTIFY_DIGEST_ENABLED` is on and a user's effective frequency is
  daily or weekly. Frequency resolves per user, live from the
  database — the user's choice (Account page, `PATCH /auth/me`),
  else the domain's override (domain policy `digest_frequency`), else
  the instance default (`mgctl digest-frequency`, config document
  v2→v3; default daily) — so changes apply without a restart. The
  hourly `quarantine.digest` job sends every due digest: the window is
  everything held since the user's last digest (one period for the
  first), a user sees only their own held mail, and a window with
  nothing new sends nothing — no empty digests. Recipients map to
  mailboxes exactly: aliases, shared mailboxes and distribution lists
  are not expanded. The list is capped at twenty with the overflow
  collapsed into a count, metadata follows the user's level (full,
  sender only, counts only), the "Held because" line is the signals'
  own prose, and each item carries its retention countdown (#268).
  The Account page carries the frequency, the metadata level and a
  "Send test digest" button; `mgctl notify digest-test <email>` does
  the same for any user — the real shape on a `digest:test` thread
  that never counts as the user's last digest, refusing with the
  actionable reason while the class is off.
- Quarantine retention and cleanup (#268): held mail past retention is
  deleted — unreleased quarantined messages only, never released or
  delivered ones — together with their child records and stored EML
  files by the `quarantine.cleanup` scheduler job (hourly,
  `MG_QUARANTINE_CLEANUP_INTERVAL_SECONDS`), with exactly one
  `quarantine.cleanup` audit entry summarising each run. Retention is
  days, resolved per message — a domain's policy override
  (`quarantine_retention_days` on DomainPolicy, via the domain-policies
  API or `mgctl policies set --quarantine-retention-days`) wins over
  the instance's global value (the versioned instance configuration,
  safe default 7 days, v1→v2 upgrade step fills it; read or set with
  `mgctl quarantine-retention`). Both live in the database, so changes
  apply to the next run without a restart; 0 keeps held mail forever.
  The countdown surfaces everywhere the mail is: `expires_at` on
  message list and detail responses, the quarantine list's "N days
  left" hint, and a "held until" line on the message detail — ready for
  the digest (#269) to carry per item.
- The system alert state engine (#267): the dashboard's probes gain
  memory. The `system.checks` scheduler job probes Postfix, Rspamd,
  Redis and ClamAV services, queue depth and oldest-entry age, disk
  usage and the database every `MG_NOTIFY_ALERT_INTERVAL_SECONDS`,
  folding each result into persistent `system_alert_states` rows.
  Checks need two consecutive failing (or passing) evaluations before
  a state change counts, so a flapping service never alerts; every
  check carries plain-language impact wording (mail stopped, deferred,
  delayed, passing unscanned); and all system alerts share one outbox
  thread, so one root cause tripping several checks is one mail with
  the rest as "Also affected", a transport outage recovers with the
  newest state, and a restart sends no duplicates. Confirmed problems
  remind every `MG_NOTIFY_ALERT_REMINDER_HOURS` and can be
  acknowledged (`mgctl notify ack`, quiet until recovery) or snoozed
  (`mgctl notify snooze --minutes`) — admin API endpoints and mgctl
  commands, both audited. The critical database check bypasses the
  outbox when `MG_NOTIFY_CRITICAL_TRANSPORT` is configured (webhook is
  the intended value — reachable when the database the alert is about
  is down), and a scheduler watchdog sends directly after two
  consecutive unreachable ticks, with recipients from
  `MG_NOTIFY_ADMIN_RECIPIENTS` because no database is available to
  ask. Node-offline alerts stay with #240.
- Suspicious sign-in detection (#266): every successful sign-in —
  password or passkey — is compared against a per-user baseline
  (`signin_baselines`: one row per user and address, with the country
  and browser seen there) and the user's recent sign-in hours. A
  first-seen address, a new browser on a known address, or an hour of
  day never seen before (UTC, only once ten recent sign-ins back the
  claim) is unusual: audited as `auth.signin_unusual` with its
  reasons, and notified through the always-on `security.signin_alert`
  class — the user, plus the admin channel for administrator
  accounts, capped at one notice per recipient per hour and deduped
  per event thread so flapping cannot flood. Lockouts notify the
  admin channel, one notice per attacking address per hour. The
  baseline learns on every sign-in, so known origins stay quiet; the
  country rides the existing local GeoIP service when enabled; the
  detection is strictly separate from the brute-force lockout, never
  blocks a sign-in, and runs after the sign-in is committed so its
  own failures cost nothing.
- Security-event context and the first live notification (#265): every
  account-security action — password change, TOTP enable/disable,
  passkey add/remove, recovery-code regeneration, and the
  administrator's password set, TOTP reset and passkey reset — records
  the request's IP and user-agent in the audit log (the `ip` column
  plus `detail.user_agent`) and queues the always-on
  `security.account_change` notice through the outbox (#264), rendered
  by the #263 template with both. The browser label is derived
  locally in `services/security_notices.py` — a small ordered-pattern
  parser covering the mainstream families (Edge, Opera, Samsung
  Internet, Firefox, Chrome, Safari across Windows, macOS, Linux,
  Android, iOS, ChromeOS) with no cloud lookups — and unrecognized
  user-agents pass through verbatim so API clients stay visible in
  security notices. Distinct changes never collapse into one mail;
  nothing in the request path touches a transport, so a broken mail
  setup can never fail a password change.
- The notification outbox and delivery log (#264): a
  `notification_attempts` model — one row per notification per
  recipient, holding the rendered content and the template version
  that produced it (#263) — plus the `notifications.drain` scheduler
  job that sends pending rows through the transport layer (#262) with
  linear-backoff retries (`MG_NOTIFY_RETRY_ATTEMPTS`,
  `MG_NOTIFY_RETRY_BACKOFF_SECONDS`) and a per-run rate limit
  (`MG_NOTIFY_OUTBOX_BATCH`). Rows in one event thread share a dedupe
  key; a newer pending row supersedes an older one and only the
  newest is ever sent, so a transport outage recovers with one
  current notice instead of the backlog and a flapping service cannot
  queue a flood — delivered rows are never superseded. The opt-in
  policy applies at send time too: switching off a monitoring class
  stops exactly its queued rows while always-on security notices keep
  draining. Everything is observable: the console's Notifications page
  (filters for class, recipient and status, failure reasons inline),
  `GET /api/v1/notifications/log` and `mgctl notify log`; a drain runs
  on demand via `mgctl ingestion run notifications.drain`. Producers
  (#265–#269) get one call — `outbox.enqueue(session, settings, …)` —
  that applies the catalogue policy, renders once and never blocks.
- Notification templates and sender identity (#263): every catalogue
  class renders subject, plain text and HTML from one shared layout in
  `services/notification_templates.py` — versioned per class so the
  outbox (#264) can tie a sent row to the wording that produced it.
  Producers (#265–#269) pass a typed context; the renderers own the
  layout, boilerplate and links, in the console's verdict language
  (#251) and reusing the signal prose (#239) where a message is cited.
  Styling is inline CSS in the console's palette with no remote
  images, web fonts or tracking pixels; links are built only from the
  new `MG_NOTIFY_CONSOLE_URL` and static console paths (no tokenized
  links, nothing a previewer's link-follow can trip over), point
  straight at their target and survive the sign-in redirect; hostile
  sender and subject text is escaped into HTML, collapsed in subject
  headers and never turned into a link. The test send
  (`mgctl notify test` / `POST /notifications/test`) now renders
  through the same layout, with operator overrides keeping the two
  bodies in agreement.
- The notification catalogue and opt-in policy (#261): the six classes
  of mail MailGuardian may send about itself, defined once in
  `services/notification_defs.py` and read from there by the docs
  (`docs/notifications.md`), `GET /api/v1/notifications/classes` and
  `mgctl notify classes`. Security notices (`security.account_change`,
  `security.signin_alert`) are always on — there is no switch, on
  purpose; monitoring mail (`system.alert`, `node.offline`) is
  toggleable and defaults on (`MG_NOTIFY_SYSTEM_ALERTS_ENABLED`,
  `MG_NOTIFY_NODE_OFFLINE_ENABLED`); the quarantine digest
  (`quarantine.digest`) is the one opt-in class, off until an admin
  enables it (`MG_NOTIFY_DIGEST_ENABLED`); the test message
  (`test.message`) is manual. System-level recipients come from
  `MG_NOTIFY_ADMIN_RECIPIENTS` (a role mailbox) or, by default, every
  global admin user's own address at send time. Each class reports
  `active` or `planned` — a planned class keeps its toggle but sends
  nothing until its producer lands (#240, #265–#269) — and nothing
  sends at all until both a class and a delivery transport with a
  recipient are configured (#262). Catalogue invariants (one flag per
  toggleable class, advertised defaults matching the configuration,
  no switch ever for security notices, silent fresh installs) are
  pinned by tests.
- Unified logging for every entry point: the API, the milter and
  `mgctl` all funnel through `mailguardian/logging.py`, leaving exactly
  one handler on the root logger — the `uvicorn` loggers are taken over
  and propagate into it, so uvicorn's startup banner, access lines and
  application records share one format. `MG_LOG_FORMAT=console`
  (default) uses uvicorn's own formatter with the logger name added;
  `MG_LOG_FORMAT=json` emits one object per line (`time`, `level`,
  `logger`, `message`, `exc` for tracebacks) with HTTP access records
  lifted into structured `client_addr`/`method`/`path`/`status_code`
  fields — the ingestion format for the container images. `MG_LOG_LEVEL`
  gates the root logger, SQL output has its own `MG_DB_DEBUG` switch
  (chatty engine/pool at DEBUG, WARNING otherwise — the engine's `echo`
  is retired so the logger levels are the single knob), and noisy
  transport libraries (`httpx`, `httpcore`, `redis`) are quieted
  to WARNING. `mgctl` logs
  to stderr — never polluting `--json` output — and stays at warnings
  unless `--verbose`. Bare metal keeps journald via stdout; there is
  deliberately no file handler.
- Outbound notification delivery (#262): one transport layer for every
  mail MailGuardian sends itself, selected by `MG_NOTIFY_TRANSPORT`.
  `local` (the default) hands the message to the Postfix stack the
  appliance already runs; `smtp` covers any relay or provider endpoint
  through the standard library (host, port, STARTTLS/SSL, credentials);
  `sendgrid` uses the optional `sendgrid` extra and is offered only
  when the SDK is importable at runtime — a configured API key alone
  is not enough, and selecting the transport without the package fails
  with an installation hint instead of a crash; `webhook` posts the
  notification as signed JSON (HMAC-SHA256 in
  `X-MailGuardian-Signature`), a mail-independent channel for critical
  alerts. Every transport shares one sender identity
  (`MG_NOTIFY_FROM`, optional `MG_NOTIFY_REPLY_TO`), marks messages
  `Auto-Submitted: auto-generated` and `X-Auto-Response-Suppress: all`
  so vacation replies stay quiet, and raises operator-actionable
  errors that never block the milter or an API request. The operator
  surface is `GET /api/v1/notifications/transports`,
  `POST /api/v1/notifications/test` (audited, with the transport's own
  failure reason) and `mgctl notify transports|test`. Docs live in
  `docs/notifications.md`; nothing sends until a notification class
  also has a transport and a recipient configured (#261).
- Relay path and hop-aware GeoIP (#260): every `Received` header is
  parsed at ingestion (RFC 5321 §4.4 — IPv6 and `IPv6:` literals, IPs
  hidden in comments or parenthesized forward chains, missing rDNS,
  malformed entries, lying HELO names) into a new
  `message_received_hops` table stored origin-first with each hop's
  claimed host, rDNS, IP, public/internal classification and timestamp.
  The message detail returns the full chain plus `originating_ip` — the
  first public hop in origin-first order, documented as a hint because
  unauthenticated Received headers can be forged — and resolves each
  public hop's country through the existing local GeoIP service at
  request time, so toggling GeoIP also works for older messages. The
  detail view gains a "Relay path" section: host, IP, country and
  timestamp per hop, internal hops marked, malformed entries still
  visible, the originating IP called out, and the same path without
  countries when GeoIP is off. The demo seeder grows awkward Received
  chains in its established corpus style.
- The CLI companion (`mgctl`) grows into the web app's power-user
  sibling (#244): grouped API-backed commands cover the full daily
  surface — `queue` (list/hold/release/requeue/delete), `messages`
  (browse/show/download/preview, quarantine release, mark spam/ham,
  resend, bulk delete), `ingestion` (scheduler task inspection,
  create/run/enable/disable/interval, and log-ingestion byte-offset
  resets through the new audited `PUT /scheduler/{uuid}/offset`
  action), `lists` and `policies` (allow/block entries and domain
  threshold/symbol tuning), `domains`, `users`, `nodes`, `stats`,
  `audit`, `transport`, `symbols`, `learn`, plus `status`, `whoami`,
  `login`/`logout` and `tokens`. Existing server-side lifecycle commands
  (`create-admin`, `db-upgrade`, `upgrade`, `policy-sync`,
  `geoip-update`, `seed-demo`) stay top-level and in-process. `--json`
  gives scripting-friendly output, errors exit 1 without tracebacks,
  destructive actions confirm unless `--yes`. Authentication uses new
  long-lived, hashed API tokens (`mg_…`, `GET/POST/DELETE
  /auth/api-tokens`, audited, owner-scoped, removable from Account →
  API tokens in the console) created by `mgctl login` and stored in
  `~/.config/mailguardian/cli.toml` (mode 0600), with `MG_CLI_URL` /
  `MG_CLI_TOKEN` / `MG_CLI_CONFIG_FILE` overrides for automation.
  Docs live in `docs/cli.md`; tests cover token lifecycle, offset
  auditing and CLI↔API integration.
- First-run setup wizard and versioned configuration (#241): a fresh
  install lands on `/setup` — administrator (with the installer's
  one-time `MG_BOOTSTRAP_TOKEN` when configured; `POST /auth/bootstrap`
  keeps the users-exist check as its second lock), first domain, safe
  defaults, done. `GET /api/v1/setup/status` is the public bootstrap
  status and `POST /api/v1/setup/complete` persists the safe defaults
  (Signal Engine on, GeoIP and outbound off) into the singleton
  `instance_config` row, stamped with a configuration version and
  audited as `setup.complete`. `mgctl upgrade` runs the Alembic
  migrations and walks the versioned config forward (`mgctl db-upgrade`
  stays for migrations only); the installer generates the token and the
  install docs describe the wizard and upgrade path. The wizard was
  walked end to end in a real browser against a fresh SQLite stack, and
  the full backend suite passes on PostgreSQL as well as SQLite.
- The Signals panel makes the engine visible (#239): the message
  detail view carries one row per signal — name, whether it fired, its
  weight contribution in the exceptions amber, and the explanation as
  wrapping prose, never truncated. Quiet signals say why they stayed
  quiet; messages that predate the engine say so. The ScoreRuler now
  tells the two-score story: the big number and the marker sit at the
  adjusted score that decided the enforced verdict, Rspamd's own score
  is a quiet tick, and the weight is an amber band between the two,
  with "Rspamd 3.0 · signals +2" spelled out underneath. When the
  signals moved a verdict, an attribution line under the title shows
  both voices in the one verdict language — "Rspamd said Delivered —
  the signals added +2.0 and it was quarantined." The split-view panel
  gets the same ruler plus a one-line summary of what fired (quiet
  stays quiet). The e2e suite grows a second test guarding the
  differentiator: sign in, find the seeded flagship — authenticated,
  first contact, quarantined by +2.0 — and assert the prose, the
  attribution and the two-score ruler. Verified in a real browser
  against the seeded dev stack.
- The three MVP signals fire (#238): first-contact, volume burst and
  auth-conflict register against the #237 framework
  (`services/signal_defs.py`). First-contact marks a sender with no
  trust history for the receiving domain (0.5). Volume-burst compares
  the sender's last hour against its usual pace — at least five
  messages and six times the baseline, floored at a mail every four
  hours — with the numbers quoted in the explanation (1.0).
  Auth-conflict is the composite the phase decisions defined: SPF,
  DKIM and an aligned DMARC pass while first-contact fired — the
  spoofed or newly-compromised-mailbox shape (1.5, consuming the
  first-contact result through `depends_on`). All three together reach
  exactly the default `MG_SIGNALS_MAX_WEIGHT`; the pass symbols accept
  both Rspamd's `R_SPF_ALLOW`/`R_DKIM_ALLOW` spellings and the
  unprefixed variants. Marking a message spam/ham now teaches two
  teachers: Rspamd's Bayes and the trust DB — `learned_spam`/
  `learned_ham` ride on the sender's trust row, and the first-contact
  explanation quotes them. `mgctl seed-demo` grows signal-awkward
  traffic — a calm regular with a week of history, an alert sender
  bursting nine messages in half an hour, a brand-new correspondent
  and a fully authenticated stranger — and runs the real engine over
  it in production order (fold history, register and consult before
  the runner has seen the message, fold the rest), so the coming panel
  (#239) has honest rows: the flagship shows Rspamd's deliver at 3.0
  adjusted to quarantine by +2.0 of signals, verified end to end
  against the real dev database. Timestamp comparisons normalize
  through `utils.as_aware` — a session's identity map can hold naive
  and aware flavors mixed on SQLite (the CONVENTIONS dialect trap).
- The Signal Engine's skeleton runs (#237): a `services/signals`
  framework holding the per-signal contract — name, score
  contribution, human-readable explanation, plus optional
  `depends_on` so composite signals stay declarative — with a registry
  that orders them dependencies-first and refuses unknown dependencies
  or cycles at wiring time. Signals are pure functions of a preloaded
  context (message, scan symbols, sender trust, peer results): no I/O
  at evaluation time, so the milter path stays cheap. The
  `signals.run` scheduler job maintains the consult state — folding
  newly registered messages into `sender_trust` (cursor in the task
  payload, batched, with `MG_SIGNALS_TRUST_RETENTION_DAYS` pruning)
  and refreshing a one-row `metric_thresholds` snapshot from the
  controller, best-effort. The milter consults that state in-line at
  decision time: it records one `message_signals` row per signal,
  sums the quarantine weight (floored at zero — the engine never pulls
  a verdict back toward delivery — and capped by
  `MG_SIGNALS_MAX_WEIGHT`), then escalates additively: deliver may
  become add_header or quarantine, add_header may become quarantine,
  and neither reject nor an already-quarantined verdict ever moves —
  the Signal Engine never rejects on its own. Thresholds come from the
  Domain Policy override, else the snapshot, so signal adjustments
  compose with per-domain tuning instead of overwriting it. Messages
  now carry `rspamd_verdict` (what Rspamd itself said) beside the
  enforced `verdict` and the applied `signal_weight`; the detail API
  exposes the signal rows for the coming panel (#239). The whole path
  fails open: a broken signal or missing state leaves Rspamd's verdict
  standing and never defers mail. Verified end to end against the real
  dev database — the first `signals.run` pass folded a 1,000-message
  batch into 14 trust rows while the threshold refresh correctly
  no-op'd with no controller reachable. The three MVP signals land
  with #238.
- Sender geography, looked up locally (#235): the optional GeoIP
  enrichment reads a MaxMind GeoLite2 Country database from disk —
  lookups never touch the network. `MG_GEOIP_ENABLED` plus a free
  MaxMind license key turn it on; the `geoip.update` scheduler task
  refreshes the database weekly (GeoLite2's cadence) and
  `mgctl geoip-update` fetches on demand. The download stages and
  swaps the file atomically, the reader reloads after each refresh,
  and private/loopback/malformed addresses resolve to nothing. Message
  lists and the message detail carry `client_country` (the detail view
  shows it beside the sender IP), Reports gains a "Where mail came
  from" card (`/stats/countries` — heaviest client IPs grouped in SQL,
  countries resolved in the service), and both stay completely quiet
  while the feature is off. The issue's ipinfo.io alternative was
  dropped: a cloud lookup per message would break the local-only
  rule. Verified end to end in a browser against a locally generated
  test database — including the demo seed's TEST-NET addresses
  correctly resolving to nothing.
- The find-and-release browser test is automated (#257 follow-up):
  `frontend/e2e/` under Playwright — sign in, find a held message,
  release it — wired into CI as the `e2e` job, which brings up a seeded
  PostgreSQL stack with a fake Rspamd worker and a no-op sendmail
  (`backend/scripts/`) so the release re-scan and requeue succeed on
  runners without a mail core. Locally the same flow runs via
  `scripts/e2e.sh` on throwaway ports (:8010/:3002), leaving the dev
  stack untouched. `app.vue` marks `<html data-app-ready>` on mount so
  the test never acts on the un-hydrated shell, and the Overview heading
  now matches the nav's word.

### Fixed

- The disk probe answers on a fresh install: the heartbeat report
  (#240) and the alert engine's checks (#267) measured the filesystem
  holding the message store with `shutil.disk_usage`, which raises
  when the directory does not exist — and it never exists until the
  first stored message creates it. A fresh checkout (CI found this)
  or a fresh install before any mail crashed the whole report or
  checks batch around the probe. The probe now creates the directory
  itself (the same lazy creation the message store's writers use) and
  answers; pinned by two fresh-install regression tests.
- Bulk-deleting a message now removes its transport-log entries before
  the parent row, fixing a foreign-key failure on PostgreSQL when the
  message had relay attempts.
- The score ruler's threshold legend reads as one left-aligned block —
  three stacked lines under the track. The first fix (one row,
  absolutely positioned) collided its labels; the second (each line
  anchored to its own mark) staggered them raggedly. Plain alignment
  wins: the track above already shows where the marks sit. Found in
  the post-2.1 UI review.
- Layouts actually apply now: `app.vue` never wrapped `NuxtPage` in
  `NuxtLayout`, so every page rendered bare — the dashboard shell,
  sign-in frame and the old header alike. Found while testing the
  account security screens against a fresh install.
- The find-and-release browser test runs green in CI at last: the
  shared table renders its desktop and stacked-phone rows side by side
  (one hidden by CSS), so the quarantined subject and its Open-detail
  link each matched twice and Playwright's strict mode failed the test
  on its first run and every one since. The spec takes `.first()` on
  both matches — the pattern the signals-panel test already
  documented.
- The e2e stack stopped answering half the console with 502s: the fake
  Rspamd was worker-only (`POST /checkv2` on :11333), while the live
  thresholds the Score Ruler fetches (`/symbols/thresholds`), the
  learn stats and the dashboard's Rspamd probe all speak to the
  controller on :11334, where nothing listened. The fake now serves
  both workers — the scan on :11333 and the controller surface
  (`/ping`, `/stat`, `/actions`, `/symbols`, `/learnspam`,
  `/learnham`) on :11334, answering with the classic default
  thresholds — and the local `scripts/e2e.sh` guards and cleans both
  ports. The spec also logs any 4xx/5xx response with its URL, so the
  next quiet failure names itself in the output.

### Changed

- Notification HTML layout, template version 4 — the caniemail
  findings on the v2 previews, applied and then some:
  `mso-line-height-rule:exactly` beside every line-height (Outlook's
  own prescription for its em/px quirks); `bgcolor` attributes beside
  every CSS background — the digest card cells and the divider row
  join the outer table and button, for the webmails that only honor
  CSS Level 1 color keywords (GMX, Orange, WEB.DE);
  `word-break:break-word` removed from the visible-URL row (the one
  outright unsupported property in the layout — a third of clients,
  buggy in more; the console URLs are short enough to never need it);
  and the content table's redundant CSS width declarations dropped —
  width, max-width and min-width were all the same number, so the
  universally honored `width` attribute alone carries it (Odoo's
  form), removing the max-width and min-width not-supported entries.
  A bookkeeping correction rides along: the v3 fixes had shipped
  under a stale version constant, now set straight in v4's history.
  The remaining caniemail warnings are inherent to any styled HTML
  mail (the body element itself, padding-on-cells, the display:block
  button, line-height) and each degrades gracefully — the score
  measures which CSS features appear, not whether they are mitigated,
  so ~95% is the practical ceiling. Template version 2, same release:
  the div-based v1 layout replaced with the table-based,
  legacy-attribute-backed structure desktop Outlook's Word engine
  requires — full-bleed outer table carrying the background, centered
  fixed-width inner table, sections as rows spaced by cell padding,
  the action button as a background-colored cell around a
  display:block link. Studied against Odoo 20's public email layouts
  for the technique; every word, color and measurement is
  MailGuardian's own. Pinned by a parametrized Outlook-compatibility
  test across the whole catalogue; the plain-text alternative is
  unchanged throughout.
- Form validation is declared, not hand-rolled (#259): zod schemas
  drive `UForm` (which speaks Standard Schema natively) on every form
  with field rules — sign-in and first-run, the allow/block entry
  slideover (the value rule follows the sender/domain/host radio),
  domain add/edit (relay IPs are checked only while the list is
  visible, and the error names the offending entry), user creation,
  and the account password change. The domain-name and relay-IP rules
  live once in `app/utils/domainRules.ts` instead of three drifting
  regex copies. A shared `apiFormErrors` adapter routes the API's
  failures into UForm's channels: FastAPI 422 detail arrays land
  inline under the offending field, auth failures stay form-level (the
  alert or toast) so a failed sign-in never reveals which field was
  wrong. Slideover footers submit through the form so the same gate
  runs from the button and the Enter key; the admin's set-password
  dialog now says why a short password was refused instead of doing
  nothing. All of it verified in a real browser against throwaway
  stacks (unseeded for first-run, seeded for the console forms).
- The sign-in page wears the post-2.1 UI review layout: a two-panel
  card — brand, hostname and step title on the left, the form on the
  right, stacked on phones — with inline per-field validation (`UForm`)
  instead of the browser's default bubbles, an eye toggle on the
  password, sign-in split into password and verify-it's-you steps with
  a way back to the first, and failures as an alert above the form.
  The passkey button (with its fingerprint back) appears only where
  the browser can actually run WebAuthn — secure context, real
  hostname — with a hint line otherwise; dismissing the browser's
  prompt is no longer counted an error. The auth logic underneath is
  unchanged: one endpoint still takes the password and then the
  TOTP/recovery resubmission, passkeys still begin from the entered
  email, the first-run administrator screen lives in the same card,
  and the redirect query now refuses protocol-relative `//` targets.
  The e2e sign-in selects by label — the redesign dropped placeholders.
- The accessibility bar is met (#257): light mode's dimmed token was
  2.6:1 on white — below even the 3:1 graphics bar — and now follows
  dark mode's 500 shade, with the handful of real-text usages moved to
  the muted tone; both modes measure AA for text (verified by
  computing WCAG ratios from the live theme). Keyboard users get a
  skip-to-content link leading the DOM (Tab → Enter lands in the
  content) and every interactive element carries a visible focus ring
  (a global `:focus-visible` outline backs the component styles).
  Touch-first devices get ≥44px targets via a `pointer: coarse` rule
  that leaves desktop density alone. Verdicts never rely on color
  alone (icons from the shared badge), phones stack message rows with
  labeled fields linking to the release flow, and the full bar — sign
  in, find a message, release it — was walked end to end in a real
  browser against a seeded console (fake sendmail + a scratch Rspamd
  worker answered the re-scan).
- Allow/block lists have their own page now (#256): Allowed and
  Blocked tabs in the URL, an add-entry slideover that asks what it is
  (sender, domain, host), its value and who it applies to — global
  admins may target every domain or the global list, domain admins
  only their domains, members read. Inline validation covers each
  entry type; duplicates are rejected by both the client (with the
  entry's own words) and the backend's 409, and allowing something
  that is blocked (or vice versa) surfaces a contradiction warning
  that demands a second, confirming click. Every row says which domain
  it applies to (the read schema gained `domain_uuid`/`domain_name`),
  and message views grew "Allow sender" / "Block sender" quick actions.
  The domain-policy tuning moved to Rules → `/symbols/domain-policies`,
  correcting the nav label that had pointed at it as "Allow/block
  lists".
- Domains and users have real administration pages (#255): the Domains
  table with an add/edit slideover (name and relay-IP validation, names
  normalized to lowercase) and a delete that states what happens to
  memberships, list entries and message history; the per-domain page
  pairs settings with members — adding from users not yet assigned, the
  domain-administrator flag beside each. The Users table covers
  create/edit (role, active), domain assignment with the administrator
  flag (new admin endpoint `GET /api/v1/users/{uuid}/domains`), direct
  password sets, authenticator and passkey resets — every destructive
  step names the person it acts on. The sidebar's Domains and Users
  entries (deferred from #252 until the pages existed) are live, and
  both pages say what to do next when empty.
- The sign-in and account security screens are complete (#254): the
  sign-in page offers passkey sign-in and a first-run screen that
  creates the initial administrator when the console is still empty
  (new public `GET /api/v1/auth/first-run`); the TOTP step uses a
  six-box `UPinInput` (number pad + one-time-code autofill) with a
  recovery-code fallback that never reveals whether an account exists.
  The Account page grew the security section: authenticator enrollment
  with a self-hosted QR code (verified end-to-end), removal with a
  code check, recovery codes shown exactly once (enrollment and
  regeneration both), and passkey management — with an honest
  explanation that passkeys need HTTPS and a real hostname, so they
  cannot work over plain HTTP or a raw IP address.
- The console's shared patterns are in place (#253): one `DataTable`
  wrapper (UTable, server-side sorting, filtering and paging — the
  messages endpoint gained `sort`/`order`), filters and page stored in
  the URL (`useQueryState`), row selection with a bulk action bar, and
  the three states every list owes the operator — skeleton loading,
  "No matches" with Clear filters vs "No mail yet" with a next step,
  and what-failed with Retry. Destructive confirmations state the
  count ("Delete 25 messages?"). On phones rows stack as labeled
  fields, filters open in a slideover and bulk selection is a Select
  button — nothing depends on hover.
- Messages got the product's signature design (#253, closing the #220
  note): a split view — the list on the left, the selected message on
  the right with the new `ScoreRuler` (where the score sits between
  the live metric thresholds) and quick actions; the full detail page
  carries the same ruler. The Quarantine browser reuses the same
  table, groups rows by day, previews before release (sandboxed iframe
  in a slideover) and bulk-deletes with the count-stating step
  (closing the #229 note). The Overview page leads with problems —
  down services first — and its numbers link to the filtered lists
  (closing the #232 note).
- The frontend now talks to a typed API client generated from
  FastAPI's OpenAPI schema (#253): `npm run generate:api` dumps the
  schema offline (`backend/scripts/dump_openapi.py`, JSON gitignored)
  and regenerates `app/lib/client` (committed like a lockfile); the
  `api-client` plugin wires bearer auth and the session-expiry
  redirect into every SDK call.
- Demo seed data for UI work (#253): `mgctl seed-demo [--messages N]`
  fills a development database with domains, demo users
  (admin@demo.example / mailguardian-demo) and messages built to be
  awkward — long subjects, empty senders, lookalike domains, unicode,
  unscanned, released quarantine, learned marks, stored EMLs and
  transport noise — so console work does not wait for the milter
  (#222).

- The console has a real app shell (#252): a collapsible
  `UDashboardSidebar` (phones get it as a slideover) with role-aware
  navigation — everyone gets Messages, Quarantine, Allow/block lists
  and Account; domain administrators additionally get Reports (scoped
  to their domains); global administrators get Overview, Rules, Mail
  log and Audit log on top. Ctrl/Cmd+K opens a search palette over
  pages and live message matches (sender, subject, recipient, queue
  id), a domain switcher filters the list pages for people with
  several domains, and an expired session now returns the operator to
  the page they were on after signing in (the route middleware
  remembers the target and `apiFetch` reacts to 401s).
- Browsing is domain-scoped (#252): a new `DomainScope` dependency
  resolves each signed-in user's memberships — members browse and act
  on their own domains' mail only (out-of-scope handles read exactly
  like missing ones), domain administrators get Reports over the
  domains they administrate, and global admins are unrestricted.
  Allow/block list writes belong to global and domain admins; members
  read the global entries plus their own domains'. The messages
  search now also matches recipients (dialect-neutral JSON cast) and
  queue ids, powering the palette.

- The console speaks one verdict language (#251): a shared `VerdictBadge`
  (plain words — Delivered, Marked as spam, Quarantined, Rejected — plus
  icon and color, never color alone) and `verdictLabel()` helper replace
  every per-page verdict mapping; the filters, breakdowns and chart
  legends use the same words, and chart colors follow the same palette
  (neutral for clean mail, amber/violet/red for the exceptions). The
  theme is set in `app.config.ts` — primary blue, secondary violet,
  success green, warning amber, error red, neutral slate — with a
  light/dark toggle in the header. Typography is self-hosted and fully
  offline: Atkinson Hyperlegible Next for prose and its Mono sibling for
  queue IDs, IPs and headers (bundled via fontsource, no network at
  runtime); plain numbers use tabular figures instead of mono.

- The reporting system MailGuardian is owed (#236): a Reports page with
  a 7/30/90-day window over the Phase 0 statistics endpoints —
  volumes over time (daily bars stacked by Verdict), Verdict
  breakdown, per-domain views with drill-through into the filtered
  message list — plus the new `GET /api/v1/stats/symbols`
  verdict-reason breakdown (top symbols by matches and score
  contribution, filterable per domain).
- The admin Dashboard is live (#232): `GET /api/v1/dashboard/system`
  probes the mail core — backend version, Rspamd (controller ping +
  version), Postfix (systemd status + `postconf` version), Redis
  (ping + version) and ClamAV (best-effort) — beside the system load
  averages; `GET /api/v1/dashboard/queue` views the Postfix mail queue
  (`postqueue -j`) and `POST /api/v1/dashboard/queue/{id}/{delete|
  hold|release|requeue}` manages it through `postsuper`, audit-logged
  per action. `GET /api/v1/stats/hourly` adds per-hour processing
  counts. All host commands run exec'd (never a shell) behind the
  `services/system` seam with configurable paths
  (`MG_POSTQUEUE_PATH` etc.); the console gains a Dashboard page with
  service cards, load, hourly/daily bar charts and the queue with
  per-entry actions behind a delete confirmation.
- The entire Transport Log is browsable (#233): per-message relay
  attempts were already on the detail view; the admin-only
  `GET /api/v1/transport-log` now pages through the full processing
  log — including entries that never correlated to a registered
  message — with queue-id, event and time-range filters, and a
  message link where correlation exists. The console gains a Transport
  page with the same filters and jump-to-message links.
- The audit log is complete, and it defends the sign-in (#234): failed
  passkey completions are now audited alongside password/MFA failures,
  and an IP that exceeds a configurable budget of failed sign-ins
  (`MG_AUTH_MAX_FAILED_ATTEMPTS`, 0 disables) within the lockout window
  (`MG_AUTH_LOCKOUT_MINUTES`) is denied with 429 — driven by the audit
  log itself, so it survives restarts and each denial is recorded as
  `auth.lockout`. The audit endpoint gained offset paging and a
  target-type filter, and the console gains an Audit log page with
  action/target filters and color-coded severity.
- The quarantine browser closes the MailWatch-parity gaps (#229): a
  dedicated console view over held messages — date-range and text
  filters, safe inline preview (sandboxed iframe over the sanitized
  body), release with re-scan, EML download, and bulk delete with a
  confirmation step. The messages list gained
  `received_from`/`received_to`/`released` filters, and
  `POST /api/v1/messages/bulk-delete` removes messages with all their
  records and stored EML files (one audit entry per operator action,
  per-message outcomes in its detail).
- The Bayes learn loop is closed and visible (#230): mark spam/ham now
  call the Rspamd **controller** worker's `/learnspam`/`/learnham`
  (they were mistakenly posted to the normal worker, which does not
  serve them), and a new `GET /api/v1/learn/stats` reports the
  feedback — learned totals and per-class statfile revisions from the
  controller's `/stat`, 502 with a clear message when Rspamd is
  unreachable. The console shows a Learning feedback strip on the
  messages page and learned marks on message rows.
- Rule & symbol management (#231): Rspamd's symbol table and the
  metric's action thresholds are read live from the controller
  (`GET /api/v1/symbols`, `GET /api/v1/symbols/thresholds`); per-domain
  tuning lives in a new `domain_policies` table (GLOSSARY: Domain
  Policy) exposed as `/api/v1/domain-policies` and rendered into
  `mg:setting:domain:<domain>` Redis settings blobs that the maintained
  `rspamd.conf.override` `settings_redis` handler reads per message —
  live, no restarts. The console gains Symbols and Domain policies
  pages. New setting `MG_RSPAMD_CONTROLLER_URL` (the controller worker,
  default `http://localhost:11334`); the Rspamd client grew controller
  methods (`symbols`, `action_thresholds`).
- Allow/block lists are enforced by Rspamd itself (#228): the backend
  renders DB entries into the Redis hashes the maintained
  `local.d/multimap.conf` rules read (global + per-recipient-domain
  dependent maps; block rules declared first so block beats allow).
  Every list mutation re-renders the hashes atomically, a
  `policy.sync` scheduler job self-heals after Redis outages, and
  `mgctl policy-sync` forces a render — no Postfix or Rspamd restart
  ever. The milter always consults Rspamd now; a message's
  allow/block marks derive from the `MG_ALLOW_*`/`MG_BLOCK_*`
  symbols in its scan report (the milter-side DB evaluation and its
  `PolicyDecision` path are retired).
- The phase-1.5 uuid backfill migration is dialect-neutral, so the
  documented scratch-SQLite autogenerate workflow works again
  (PostgreSQL keeps the single-statement `gen_random_uuid()` backfill).
- External identifiers are UUIDs (#249): every route, response schema
  and audit reference addresses records by uuid; integer primary keys
  are internal only. Migration 0004 backfills existing rows before
  enforcing the columns.
- The application is wired through one composition root (#248):
  `runtime.py` declares settings, the session factory, DB sessions and
  Rspamd clients on a that-depends container consumed by the API, the
  milter, the scheduler and mgctl.
- Database configuration is component-based: `MG_DATABASE_SERVER`,
  `MG_DATABASE_PORT`, `MG_DATABASE_USER`, `MG_DATABASE_PASSWORD` and
  `MG_DATABASE_NAME` are assembled into the SQLAlchemy URL (credentials
  URL-quoted). A complete `MG_DATABASE_URL` still wins as an escape
  hatch. Alembic escapes `%` for configparser so special-character
  passwords work in migrations.

### Removed

- The legacy MailScanner/PHP application and its installer: MailScanner is
  unmaintained and the whole stack is being rebuilt.

### Added

- Phase 1 (first end-to-end mail path), tracked in GitHub issues
  #207–#227: the inline milter (`mg-milter`) registers every message,
  asks Rspamd `/checkv2` through a single narrow client and enforces
  the Verdict (reject, add header, quarantine via store + discard,
  deliver; soft reject/greylist and internal errors defer); message
  ingestion with Scan Reports, RBL rows, allow/block policy and EML
  storage; the messages API (list with filters, detail, sanitized
  preview, EML download) with mark spam/ham (Bayes learn), release
  with re-scan and resend via Postfix sendmail; Postfix and Rspamd log
  ingestion as offset-tracking scheduler jobs; the console shell in the
  frontend (sign-in with TOTP support, message browser and detail
  views); a bare-metal installer with a maintained Rspamd `local.d`
  set, systemd units and full install docs; CI now runs the whole test
  suite against a real PostgreSQL service. 95 backend tests.
- Fresh project scaffold on the `rebuild/tech-stack` branch.
- Backend (`backend/`): uv-managed Python 3.12 project — FastAPI app factory,
  async SQLModel engine on PostgreSQL (psycopg 3), Alembic migrations with an
  initial `nodes` table, `MG_`-prefixed pydantic-settings configuration,
  health + nodes API endpoints, pytest suite and ruff linting.
- Frontend (`frontend/`): Nuxt 4 application with Nuxt UI v4 (Tailwind CSS
  v4) and a rebuild status page.
- Development infrastructure: `docker compose` with PostgreSQL 18 and Redis 8.
- CI workflow: backend lint + tests, frontend build.
- `ROADMAP.md` describing the rebuild phases toward the Postfix + Rspamd
  target architecture.
- `AGENTS.md` and `_contrib/` (domain glossary, working conventions) for
  developers and AI agents.
- Phase 0 (foundation), tracked in GitHub issues #206–#219: auth with
  Argon2 password hashing, token sessions, TOTP, passkeys and recovery
  codes; first-run bootstrap and `mgctl` admin CLI; user and domain
  administration with per-domain admins; allow/block lists with per-type
  validation; audit log with sign-in/failure/policy records; the
  engine-agnostic message model (messages, headers, scan reports, RBL
  reports, transport log) in Alembic revision 0002; a DB-backed scheduler
  with a sessions cleanup job; statistics endpoints for the Dashboard.
  49 backend tests.
- Frontend: the landing page shows live backend status.
