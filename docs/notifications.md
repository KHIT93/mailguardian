# Outbound notifications

MailGuardian can send its own operational mail — quarantine digests,
system alerts, security notices and test messages. The catalogue of
notifications and their on/off policy is tracked in
[#261](https://github.com/KHIT93/mailguardian/issues/261); this page
documents the **delivery layer** ([#262](https://github.com/KHIT93/mailguardian/issues/262)):
which transport sends them and how to prove it works.

Nothing is sent until both a notification class *and* a delivery
transport with a recipient are configured. A fresh install is silent.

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

The transport layer exposes a small operator surface:

- `GET /api/v1/notifications/transports` — every transport with its
  availability and, when it cannot be selected, the reason.
- `POST /api/v1/notifications/test` — send one test notification
  through the configured transport; the attempt is audited and failures
  return the transport's own reason.

The CLI wraps both:

```bash
mgctl notify transports
mgctl notify test you@example.org
```

Every notification MailGuardian sends is marked
`Auto-Submitted: auto-generated` (and `X-Auto-Response-Suppress: all`)
so vacation replies and acknowledgements stay quiet.
