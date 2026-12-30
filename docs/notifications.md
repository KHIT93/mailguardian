# Outbound notifications

MailGuardian can send its own operational mail — quarantine digests,
system alerts, security notices and test messages. Two layers make
that up, and both must agree before anything is sent: the
**catalogue** ([#261](https://github.com/KHIT93/mailguardian/issues/261))
decides *what* may be sent and to whom, and the **delivery layer**
([#262](https://github.com/KHIT93/mailguardian/issues/262)) decides
*how* it leaves the appliance.

Nothing is sent until both a notification class *and* a delivery
transport with a recipient are configured. A fresh install is silent.

## The catalogue

| Notification | Class key | Recipient | When | Control and default |
| --- | --- | --- | --- | --- |
| Security settings changed | `security.account_change` | The affected user | Immediately after the change | Always on ([#265](https://github.com/KHIT93/mailguardian/issues/265)) |
| Lockout or suspicious sign-in | `security.signin_alert` | The user; global admins too for admin accounts | Immediately, capped per hour | Always on ([#266](https://github.com/KHIT93/mailguardian/issues/266)) |
| Mail flow or filtering at risk | `system.alert` | Global admins | On state change, reminder every 4 h, one recovery notice | Toggle, on — can be acknowledged or snoozed ([#267](https://github.com/KHIT93/mailguardian/issues/267)) |
| Node offline | `node.offline` | Global admins | After a ~5 min grace period, and on recovery | Toggle, on ([#240](https://github.com/KHIT93/mailguardian/issues/240)) |
| Quarantine digest | `quarantine.digest` | End users | Daily or weekly, only when something new was held | Off until an admin enables it ([#269](https://github.com/KHIT93/mailguardian/issues/269)) |
| Test message | `test.message` | An address an admin enters | On demand | Always available ([#262](https://github.com/KHIT93/mailguardian/issues/262)) |

The catalogue lives in code — `services/notification_defs.py` — and
this table, the API (`GET /api/v1/notifications/classes`) and
`mgctl notify classes` all read the same definitions. Classes whose
producer has not landed yet report status `planned`: their toggles
exist, but nothing sends.

### Always-on, toggleable, manual

- **Security notices are always on.** There is no switch, on purpose:
  a user whose password or passkey changed must hear about it, and a
  lockout must be visible. Switching off a monitoring alert never
  silences them. The account-change notice
  ([#265](https://github.com/KHIT93/mailguardian/issues/265)) is live:
  every password, TOTP, passkey or recovery-code change — self-service
  or performed by an administrator — records the request's IP and
  user-agent in the audit log, derives a friendly browser label
  locally, and queues the notice through the outbox. An unrecognized
  user-agent is shown verbatim: an API client's name in a
  security notice is exactly what the reader should see.
- **Sign-in alerts are live too
  ([#266](https://github.com/KHIT93/mailguardian/issues/266)).** Every
  successful sign-in is compared against the user's baseline of known
  origins (a `signin_baselines` row per user and address, with the
  country and browser seen there) and recent hours: a first-seen
  address, a new browser on a known address, or an hour of day absent
  from the user's history (UTC, once ten sign-ins back one up) is
  unusual. The baseline learns on every sign-in — flagged or not — so
  the second sign-in from a new address is quiet and flapping cannot
  stream alerts. Every unusual sign-in is audited
  (`auth.signin_unusual`, with the reasons); the notice is capped at
  one per recipient per hour, and an administrator's alerts also reach
  the admin channel. A lockout notifies the admin channel — one
  notice per attacking address per hour, however often it re-trips.
  Detection is observation only: it never blocks a sign-in, and a
  failure inside it rolls back its own writes and leaves the sign-in
  standing. The country rides the local GeoIP service when enabled.
- **Monitoring mail is toggleable** and defaults on (`system.alert`,
  `node.offline`) — operators who configured a transport want to know
  when mail is at risk. Each toggle is one `MG_NOTIFY_*` setting, and
  turning one off stops only that class.
- **The digest is the opt-in class**: off until an admin enables it,
  because end users never asked MailGuardian to mail them.
- **The test message is manual** — no automatic sends, always
  available.

### Recipients

- **System-level notifications** (alerts, node offline) go to the
  addresses in `MG_NOTIFY_ADMIN_RECIPIENTS` — a role mailbox such as
  `admins@example.org` — or, when that is empty (the default), to
  every global admin user's own address at send time.
- **Security notices** go to the affected user; sign-in alerts for
  admin accounts also reach the global admins.
- **Digests** go to the end user whose mail was held. How aliases,
  shared mailboxes and distribution lists map to digest recipients is
  decided with the digest itself ([#269](https://github.com/KHIT93/mailguardian/issues/269)).

### Deferred candidates

Agreed as catalogue-worthy, deliberately not built yet:

- Unusual outbound volume from an internal sender (needs outbound
  direction modelling first).
- TLS certificate expiring, stale virus signatures or filter rules
  (likely folds into
  [#267](https://github.com/KHIT93/mailguardian/issues/267) or a
  follow-up).
- Weekly summary (after the digest proves itself).
- DNS health (with
  [#17](https://github.com/KHIT93/mailguardian/issues/17)).
- Release request and decision (not needed while every in-scope user
  can release held messages themselves).

### Safety rules

Every producer follows these; they are the difference between an
operations notice and a phishing training failure.

- **Opening a link must never change anything.** Mail scanners and
  previewers follow links. Release needs a button press on a
  confirmation page.
- **Users authenticate.** Digest and alert links point into the
  console; the sign-in flow returns the user to the target page. No
  public tokenized links.
- **Treat sender and subject as hostile.** They are escaped and never
  turned into links.
- **No one-click "always allow" from email.** List changes happen in
  the console, where authentication results are visible.
- **Do not quarantine your own notices** — exempt them by how they are
  submitted, never by From address.
- **Limit metadata.** Digests offer full, sender-only or counts-only
  detail; admin summaries keep to counts where possible.
- **Keep email 2FA
  ([#52](https://github.com/KHIT93/mailguardian/issues/52))
  separate.** It is a login factor with its own expiry and rate
  limits, and a mail outage could lock admins out.
- **Look nothing like phishing.** A consistent sender that passes SPF,
  DKIM and DMARC, calm wording, visible console URLs, no tracking
  pixels, no remote images.

## Templates, links and sender identity

Every notification is rendered by one template module
([#263](https://github.com/KHIT93/mailguardian/issues/263),
`services/notification_templates.py`): subject, plain text and HTML
from a single shared layout, in the console's wording — plain verdict
language (#251) and the signals' own prose (#239) where a message is
cited. Each render carries a template version, so the delivery log
(#264) can tie a sent row to the exact wording that produced it.

**Sender identity** is one configuration for every class and
transport: `MG_NOTIFY_FROM` (a display name is allowed) and optional
`MG_NOTIFY_REPLY_TO`. Leave `MG_NOTIFY_FROM` unset and nothing sends.

**Links** are built from `MG_NOTIFY_CONSOLE_URL` — the console's base
URL as recipients see it — and static console paths only. Message data
never enters a URL: there are no tokenized links, nothing for a mail
scanner's link-following to trip over, and no link can be aimed
anywhere but the console. Links point straight at their target page;
an unauthenticated visit is redirected to sign-in with the target
remembered, so the link works signed in or not.

**Styling** is inline, table-based and legacy-attribute-backed — the
conventions the mail world converged on for desktop Outlook, whose
Word engine ignores divs, `max-width`, margins and body CSS. The
layout is presentation tables end to end: a full-bleed outer table
carries the background, a centered fixed-width inner table holds the
content, sections are rows spaced by cell padding, and the action
button is a background-colored cell around a block link (square in
Outlook, rounded elsewhere). No remote images, no web fonts, no
tracking pixels — a notification renders offline and phones home
never. Each template carries a version so the delivery log can cite
the exact layout that produced a sent row (v2: the table-based
Outlook-compatible layout).

**Hostile text** — sender names and subject lines quoted in a digest
or an alert — is escaped on the way into HTML, whitespace-collapsed on
the way into a subject header, and never turned into a link. The
plain-text alternative carries it verbatim and harmlessly.

## The outbox and delivery log

Nothing sends inline ([#264](https://github.com/KHIT93/mailguardian/issues/264)).
A producer — an account change, an alert, a digest — queues a
*notification attempt*: one row per recipient, holding the rendered
content and the template version that produced it. The
`notifications.drain` scheduler job (every 30 s) sends due rows
through the transport with retries, and everything that happened —
queued, sent, retried, superseded, failed — is visible afterwards.

- **Retries and backoff.** A failed send retries up to
  `MG_NOTIFY_RETRY_ATTEMPTS` times (default 5) with linear backoff
  (`attempts × MG_NOTIFY_RETRY_BACKOFF_SECONDS`, default 5 minutes);
  then the row fails terminally with the transport's own reason in
  the log. `MG_NOTIFY_OUTBOX_BATCH` (default 50) rate-limits sends
  per drain run.
- **No floods.** Rows in one event thread share a *dedupe key* — an
  alert's start, reminders and recovery, a digest period. A newer
  pending row supersedes an older one, and only the newest row per
  key is ever sent: after a transport outage the recipient gets one
  current notice, not the backlog, and a flapping service cannot
  queue a stream of alerts. Rows already sent are never superseded.
- **Policy applies at send time too.** Switching off a monitoring
  alert stops exactly its queued rows; security notices are always-on
  and drain regardless.

Sending is asynchronous and best-effort by construction: queueing is
a database write, the transport is only ever touched by the scheduler
job, and neither can block the milter, an API request or ingestion.

**The log** is the console's Notifications page
(`GET /api/v1/notifications/log`, filters for class, recipient and
status; `mgctl notify log` carries the same filters). A drain can be
triggered on demand through the scheduler task surface:
`mgctl ingestion run notifications.drain`.

## System alerts

The dashboard's probes are request-time; the alert engine
([#267](https://github.com/KHIT93/mailguardian/issues/267),
`services/alert_engine.py`) gives them memory. The `system.checks`
scheduler job probes the mail core every
`MG_NOTIFY_ALERT_INTERVAL_SECONDS` — Postfix, Rspamd, Redis and ClamAV
services, queue depth and oldest-entry age, disk usage, database — and
each check keeps persistent state (`system_alert_states`):

- **No flapping.** A check must fail two consecutive runs before its
  problem is real, and pass two before it has recovered — a service
  flapping faster than two cycles never alerts.
- **Impact wording.** Each check carries its plain-language impact —
  mail stopped, deferred, delayed, or passing unscanned — so an admin
  knows what to do without reading a graph.
- **One thread.** All system alerts share one outbox dedupe key: one
  root cause tripping several checks produces one mail (the rest as
  "Also affected"), a transport outage recovers with the newest state
  and never the backlog, and a backend restart sends no duplicates —
  the state lives in the database.
- **Reminders, acknowledgement, snooze.** A confirmed problem reminds
  every `MG_NOTIFY_ALERT_REMINDER_HOURS` until it clears.
  `mgctl notify ack <check>` quiets an episode's reminders (a recovery
  still notifies); `mgctl notify snooze <check> --minutes N` pauses
  them until a deadline; the same actions exist as admin API endpoints
  (`/notifications/alerts`, audited).
- **Thresholds** are settings: `MG_NOTIFY_ALERT_QUEUE_DEPTH`,
  `MG_NOTIFY_ALERT_QUEUE_AGE_MINUTES`, `MG_NOTIFY_ALERT_DISK_PERCENT`.
- **The database problem.** The critical check cannot alert through a
  database it cannot reach. With `MG_NOTIFY_CRITICAL_TRANSPORT` set
  (webhook is the intended value), the database check bypasses the
  outbox and sends directly through that second transport; and when
  the scheduler itself cannot reach the database for two consecutive
  ticks, a watchdog sends directly too — set
  `MG_NOTIFY_ADMIN_RECIPIENTS` so recipients exist without a database
  lookup.

Node-offline alerts come from the fleet watch (#240): the
`fleet.checks` scheduler job on the primary compares every enabled
agent's heartbeat stamp against the grace period
(`MG_NODE_OFFLINE_AFTER_SECONDS`, 5 minutes by default) and raises one
`node.offline` notice when a node goes silent, one more when it
returns — through the outbox like every other monitoring mail.

## Quarantine retention

Held mail the operator has not looked at cannot live forever. The
`quarantine.cleanup` scheduler job deletes **unreleased quarantined
messages** past their retention — records, stored EML files and all —
and writes one audit entry (`quarantine.cleanup`) per run summarising
what went. Released and delivered messages are never touched; a
retention of 0 keeps held mail forever.

Retention is resolved per message and lives entirely in the database,
so changes apply to the next run without a restart:

- the **domain's policy** (`mgctl policies set example.org
  --quarantine-retention-days 14`, or the domain-policies API) wins;
- otherwise the **instance's global value** applies — the setup
  wizard's safe default is 7 days, changed with
  `mgctl quarantine-retention <days>`.

The countdown is visible everywhere the mail is: the quarantine list
and the message detail show when a held message is deleted, and the
digest (#269) carries it per item.

## The quarantine digest

The most user-visible notification, and the only opt-in one: nothing
sends until the operator enables the class
(`MG_NOTIFY_DIGEST_ENABLED=true`) **and** a user's effective frequency
is daily or weekly.

**Frequency resolves per user, live** — the user's own choice on the
Account page (`PATCH /auth/me`), else the domain's override (the
domain policy's `digest_frequency`, via the domain-policies API or
`mgctl policies set --digest-frequency`), else the instance's default
(`mgctl digest-frequency <daily|weekly|off>`, default daily). All
three homes are in the database, so a change applies to the next
sweep without a restart. The `quarantine.digest` job runs hourly and
sends every due digest.

**Recipients map to mailboxes, exactly** — a held message belongs to
the digest of the user whose address is among its recipients.
Aliases, shared mailboxes and distribution lists are not expanded:
mail held for an address with no account has no digest recipient.

**No empty digests.** The window is everything held since the user's
last digest (one period, for the first); a window with nothing new
sends nothing. The list is capped at twenty items with the overflow
collapsed into a count, the "Held because" line is the signals' own
prose (#239), and each item carries its retention countdown (#268).
The metadata level follows the user's preference — full, sender only,
or counts only — set on the Account page alongside the frequency.

**Proving it**: the Account page's "Send test digest" button and
`mgctl notify digest-test <email>` render the user's real digest
right now — their metadata level, their held mail, the countdown — on
the `digest:test` thread, which never counts as their last digest, so
a due one still comes. The test refuses with the actionable reason
while the class is off.

**Previewing every template**: `backend/scripts/preview_notifications.py`
renders each catalogue class — and its notable variants, with sample
data in the demo corpus's own words — and sends it straight through
the configured transport, bypassing the outbox, so a local sink
(Mailpit, mailhog) collects the full set for client-compatibility
checks:

```bash
cd backend
uv run python scripts/preview_notifications.py             # send all variants
uv run python scripts/preview_notifications.py --render    # print, don't send
uv run python scripts/preview_notifications.py --only quarantine.digest
```

## Choosing a transport

`MG_NOTIFY_TRANSPORT` selects one of four delivery paths:

| Value | What it does | Requirements |
| --- | --- | --- |
| `local` *(default)* | Hands the message to the local Postfix stack via `sendmail` | The Postfix stack this appliance already runs |
| `smtp` | Plain `smtplib` against any relay or provider endpoint | `MG_NOTIFY_SMTP_HOST` (and credentials when the relay requires them) |
| `sendgrid` | The SendGrid API through the official Python SDK | `MG_NOTIFY_SENDGRID_API_KEY` **and** the optional `sendgrid` extra installed |
| `webhook` | A signed JSON `POST` instead of mail — useful when Postfix itself is the problem | `MG_NOTIFY_WEBHOOK_URL` (a secret is recommended) |

Every transport uses the same sender identity:

```bash
MG_NOTIFY_FROM=MailGuardian <mailguardian@example.org>
MG_NOTIFY_REPLY_TO=postmaster@example.org
```

`MG_NOTIFY_FROM` may include a display name. Leave it unset on a fresh
install and the transport layer refuses to send rather than guessing an
identity.

### Local Postfix (default)

The appliance is a mail gateway, so the default delivery path is the
Postfix stack it already manages. No extra configuration is needed
beyond `MG_NOTIFY_FROM`:

```bash
MG_NOTIFY_TRANSPORT=local
MG_NOTIFY_FROM=MailGuardian <mailguardian@example.org>
```

### Plain SMTP

Any SMTP relay — including the SMTP endpoints of SendGrid, Postmark or
Amazon SES, or a self-hosted relay — works through the standard
library:

```bash
MG_NOTIFY_TRANSPORT=smtp
MG_NOTIFY_SMTP_HOST=smtp.example.org
MG_NOTIFY_SMTP_PORT=587
MG_NOTIFY_SMTP_SECURITY=starttls   # none | starttls | ssl
MG_NOTIFY_SMTP_USERNAME=mailguardian
MG_NOTIFY_SMTP_PASSWORD=...
```

`MG_NOTIFY_TIMEOUT_SECONDS` (default `10`) bounds the connection.

### SendGrid (optional SDK)

SendGrid is offered only when the optional Python SDK is installed and
an API key is configured. A key alone is not enough — the transport is
not selectable until the package is importable at runtime, and choosing
it without the SDK fails with an installation hint instead of a crash:

```bash
uv sync --extra sendgrid   # or: pip install sendgrid
```

```bash
MG_NOTIFY_TRANSPORT=sendgrid
MG_NOTIFY_SENDGRID_API_KEY=SG....
```

Providers without a dedicated transport (Postmark, Amazon SES, and any
other relay) are reached through `MG_NOTIFY_TRANSPORT=smtp` and their
SMTP endpoints; dedicated SDK transports can be added later without
changing the configuration shape.

### Webhook (mail-independent)

When the local mail stack is the thing that is down, a webhook reaches
the operator without it. The payload is the notification itself
(`from`, `to`, `subject`, `text`, `html`) as JSON, signed with
HMAC-SHA256 when a secret is configured:

```bash
MG_NOTIFY_TRANSPORT=webhook
MG_NOTIFY_WEBHOOK_URL=https://alerts.example.org/hooks/mailguardian
MG_NOTIFY_WEBHOOK_SECRET=...
```

The signature rides in `X-MailGuardian-Signature: sha256=<hex>` over the
exact request body.

## Proving it works

The notification layer exposes a small operator surface:

- `GET /api/v1/notifications/classes` — the catalogue with every
  class's policy and current state.
- `GET /api/v1/notifications/transports` — every transport with its
  availability and, when it cannot be selected, the reason.
- `POST /api/v1/notifications/test` — send one test notification
  through the configured transport; the attempt is audited and failures
  return the transport's own reason.

The CLI wraps all three:

```bash
mgctl notify classes
mgctl notify transports
mgctl notify test you@example.org
```

Every notification MailGuardian sends is marked
`Auto-Submitted: auto-generated` (and `X-Auto-Response-Suppress: all`)
so vacation replies and acknowledgements stay quiet.
