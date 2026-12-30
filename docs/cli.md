# Operator CLI (`mgctl`)

`mgctl` is the companion to the web console. It covers daily operations
(queue, messages/quarantine, ingestion, policy, administration and
reports) through the running API, and keeps server-side lifecycle
commands running locally on the backend host.

It ships in the backend package (`uv run mgctl …` from a checkout, or
the installed `mgctl` entry point).

## Signing in

Daily commands authenticate with a long-lived API token stored in a
profile at `~/.config/mailguardian/cli.toml` (mode `0600`):

```bash
mgctl login --url https://mail.example.org --email you@example.org
mgctl whoami
```

`login` signs in once with your password (and TOTP or recovery code when
two-factor is enabled), mints a named API token, revokes the short-lived
session and saves the token. Tokens are managed from **Account → API
tokens** in the console, or with `mgctl tokens list|create|revoke`. A
token stays valid until revoked.

For CI or scripts, skip the profile with environment variables (they
win over the saved profile):

```bash
export MG_CLI_URL=https://mail.example.org
export MG_CLI_TOKEN=mg_...
mgctl status
```

`MG_CLI_CONFIG_FILE` overrides the profile path. `mgctl logout` revokes
the saved token server-side and removes the profile.

## Scripting

Every API-backed command supports the global `--json` flag (before
the subcommand) for machine-readable output; errors are printed as
`{"error": "…"}` on stderr with exit status 1:

```bash
mgctl --json messages list --verdict quarantine --limit 20
mgctl --json stats summary
```

Destructive commands (`delete`, `remove`, `revoke`, resets, …) prompt
for confirmation; pass `--yes` / `-y` to skip it.

## Command groups

| Group | What it covers |
| --- | --- |
| `login`, `logout`, `whoami` | Profile sign-in, sign-out and identity |
| `tokens list\|create\|revoke` | Long-lived API tokens |
| `status` | Mail-core service health, versions and load |
| `queue list\|delete\|hold\|release\|requeue [--node <host\|uuid>]` | Postfix mail queue — this host's, or a fleet node's snapshot with dispatched actions |
| `messages list\|show\|download\|preview\|release\|mark-spam\|mark-ham\|resend\|delete` | Messages, quarantine actions, learn feedback |
| `ingestion list\|show\|create\|run\|enable\|disable\|interval\|offset` | Scheduler and log-ingestion tasks, including byte-offset resets for log replay |
| `lists list\|add\|remove` | Allow/block list entries (global or per-domain) |
| `policies list\|show\|set\|delete` | Per-domain thresholds and symbol weights |
| `domains list\|show\|create\|update\|delete\|members …` | Domains and memberships |
| `users list\|show\|create\|update\|deactivate\|reset-totp\|reset-passkeys\|domains` | Users |
| `nodes list\|show\|create\|enable\|disable\|policy-sync` | The fleet: registration, heartbeat state, and dispatching the policy re-render |
| `stats summary\|volumes\|hourly\|verdicts\|domains\|countries\|symbols` | Reports |
| `audit list` | Audit log |
| `transport list` | Full processing log |
| `symbols list\|thresholds` | Rspamd symbols and metric thresholds |
| `learn stats` | Bayes feedback statistics |
| `notify classes\|transports\|test\|log\|alerts\|ack\|unack\|snooze\|digest-test` | Notifications: catalogue, transports, test send, delivery log, alert states, digest test |

Domains can be given by name or UUID; users by email or UUID; tasks by
name or UUID. `mgctl <group> --help` lists every option.

`mgctl notify classes` lists the notification catalogue with every
class's policy state; `mgctl notify transports` lists the outbound
delivery paths and whether each can be selected right now;
`mgctl notify test you@example.org` sends one test notification —
rendered by the same templates as every other notification — through
the configured transport. See
[notifications.md](notifications.md) for the catalogue, the transport
options and the template rules.

## Server-side lifecycle commands

These run in-process on the backend host against the configured
database and services, without the API (and print human summaries
rather than taking `--json`):

| Command | Purpose |
| --- | --- |
| `mgctl create-admin --email …` | Create or promote a local administrator |
| `mgctl db-upgrade` | Apply Alembic migrations to head |
| `mgctl upgrade` | Migrate the database and advance versioned instance config |
| `mgctl policy-sync` | Re-render Redis policy maps from the database |
| `mgctl geoip-update` | Fetch the GeoLite2 Country database now |
| `mgctl quarantine-retention [DAYS]` | Show or set the global quarantine retention (#268); writes the live configuration, applied without a restart |
| `mgctl digest-frequency [daily\|weekly\|off]` | Show or set the default quarantine digest frequency (#269); live, no restart |
| `mgctl seed-demo` | Seed demo traffic (development databases only) |

`mgctl quarantine-retention` shows the days a held message survives
quarantine (0 keeps held mail forever) when called without arguments,
and writes the global value into the instance configuration otherwise
— the next cleanup run and every list rendering pick it up without a
restart. A domain overrides the global value on its domain policy:
`mgctl policies set example.org --quarantine-retention-days 14`.

`mgctl digest-frequency` is the same pattern for the quarantine
digest's default frequency (`daily`, `weekly` or `off`): shown without
arguments, written into the live configuration otherwise. Users
choose their own on the Account page, a domain overrides on its
policy (`mgctl policies set example.org --digest-frequency weekly`),
and `mgctl notify digest-test <email>` renders one user's real digest
right now.
