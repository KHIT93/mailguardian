# Installing MailGuardian

MailGuardian runs on **bare metal / a VM**: Postfix, Rspamd, Redis,
PostgreSQL, the FastAPI backend, the milter and the console. Postfix is
deliberately never containerized in real deployments; containers remain a
dev/homelab convenience only.

## Supported systems

- Debian 12
- Ubuntu 24.04 LTS
- AlmaLinux 9 (supported; less battle-tested — report issues)

## Quick install (recommended)

Run the installer as root from a clone of this repository on the mail
server:

```bash
git clone -b rebuild/tech-stack https://github.com/KHIT93/mailguardian
cd mailguardian
sudo bash installer/install.sh
```

The installer:

1. Installs Postfix, PostgreSQL, Redis, Rspamd, ClamAV and nginx.
2. Creates the `mailguardian` system user, state directories and
   database (with a generated password).
3. Installs Python dependencies with [uv], applies migrations and
   writes `/etc/mailguardian/backend.env` — including a generated
   one-time `MG_BOOTSTRAP_TOKEN` that gates first-run setup.
4. Builds the Nuxt console and serves it via nginx (`/api/*` proxied to
   the backend).
5. Installs the maintained `/etc/rspamd/local.d` set and enables Redis
   for Bayes/history and the ClamAV module.
6. Wires Postfix to the MailGuardian milter:

   ```
   smtpd_milters = inet:127.0.0.1:9000
   milter_default_action = tempfail
   ```

   `milter_default_action = tempfail` is the fail-closed posture: if the
   milter is down, mail defers instead of passing unscanned. Release
   and resend use `sendmail(1)` and deliberately bypass the milter
   (`non_smtpd_milters` stays empty) so operator actions are never
   re-filtered.

7. Installs and starts the systemd services `mailguardian-api` and
   `mailguardian-milter`.

Then open the console (port 80 until TLS is added) and follow the
first-run setup wizard:

1. **Administrator** — enter the setup token from
   `/etc/mailguardian/backend.env` (`MG_BOOTSTRAP_TOKEN`) with the
   first administrator's email and password.
2. **First domain** — add the mail domain MailGuardian will process
   (or skip and add domains later).
3. **Safe defaults** — confirm the conservative baseline (Signal Engine
   on, GeoIP enrichment off, outbound mail off) and finish.

The token is a second lock: `POST /api/v1/auth/bootstrap` still refuses
to run once any user exists. For a headless install, skip the wizard
and create the administrator from the shell instead:

```bash
sudo -u mailguardian env HOME=/opt/mailguardian /usr/local/bin/uv \
    run --directory /opt/mailguardian/backend \
    mgctl create-admin --email you@example.org
```

The wizard's safe defaults are stored in a versioned instance
configuration document (`instance_config`, currently version 1).

## TLS

The installer sets up HTTP only. Before real use, issue a certificate
and extend the nginx vhost in `/etc/nginx/sites-available/mailguardian`
(`certbot --nginx` does both), then set `MG_RP_ORIGIN` (passkey origin)
in `/etc/mailguardian/backend.env` and restart `mailguardian-api`.

## Notifications

MailGuardian's own operational mail (quarantine digests, system alerts,
security notices) is silent until you configure a delivery transport
and a sender identity in `/etc/mailguardian/backend.env` — the default
hands it to the Postfix stack this appliance already runs. See
[notifications.md](notifications.md) for the transport options
(`local`, `smtp`, `sendgrid`, `webhook`) and the
`mgctl notify test` command that proves the chosen one works.

## Architecture of the running system

```
Internet ──▶ Postfix (bare metal)
              │  milter protocol
              ▼
          mg-milter ──HTTP──▶ Rspamd (/checkv2) ──▶ Redis, ClamAV
              │
              ▼
        PostgreSQL ◀── FastAPI (mgctl-managed services) ──▶ nginx ──▶ console
```

- **The milter is the single decision point** (GLOSSARY): every inbound
  message is registered, scored and enforced there.
- **Rspamd owns the Verdict**; MailGuardian stores, explains and
  enforces it, and feeds operator corrections back via
  `/learnspam` and `/learnham`.
- **Allow/block lists are live Rspamd maps**: the console writes list
  entries to PostgreSQL and renders them into the Redis hashes the
  maintained `local.d/multimap.conf` rules read (`mg:allow:*`,
  `mg:block:*`). Changes apply on Rspamd's map poll cycle — no Postfix
  or Rspamd restart — and a `policy.sync` scheduler job re-renders
  periodically, so a Redis flush self-heals. `mgctl policy-sync` forces
  a render by hand.
- **Per-domain policy is a live settings blob**: each domain's
  thresholds and symbol weights are rendered into
  `mg:setting:domain:<domain>` Redis keys, read per message by the Lua
  handler in the maintained `rspamd.conf.override` — the same
  no-restart story as the lists.
- **Scheduler jobs** tail the Postfix and Rspamd logs into the Transport
  Log; offsets live in the task payload, so restarts are safe.

## Manual setup (unsupported summary)

If you cannot run the installer: install the same packages, then
replicate its steps — user `mailguardian`, PostgreSQL role+database,
`uv sync`, `mgctl db-upgrade`, `mgctl create-admin`, copy
`installer/rspamd/local.d/*` into `/etc/rspamd/local.d/`, install the two
systemd units, `postconf` the milter settings above, and proxy the
console build through your web server. Read `installer/install.sh` — it
is the source of truth for every step.

## Upgrading

```bash
cd /opt/mailguardian && git pull
sudo -u mailguardian env HOME=/opt/mailguardian /usr/local/bin/uv sync --frozen --directory backend
sudo -u mailguardian env HOME=/opt/mailguardian /usr/local/bin/uv \
    run --directory backend mgctl upgrade
sudo systemctl restart mailguardian-api mailguardian-milter
```

`mgctl upgrade` applies the Alembic migrations and then walks the
versioned instance configuration forward to the release's schema
version. (`mgctl db-upgrade` remains available when you only want the
database migrations.)

## Operator CLI

`mgctl` is also the daily operations companion: queue actions, message
and quarantine handling, ingestion control, allow/block lists and
per-domain policies, administration and reports. Sign in from any
machine that can reach the console to store a long-lived API token:

```bash
mgctl login --url https://mail.example.org --email you@example.org
mgctl queue list
mgctl ingestion offset postfix.log_ingest 0   # replay from the start of the log
```

Tokens are managed from **Account → API tokens** in the console, or
with `mgctl tokens`. Add `--json` before any subcommand for scripting;
`MG_CLI_URL` / `MG_CLI_TOKEN` override the saved profile in CI. See
[`docs/cli.md`](cli.md) for the full command reference.

[uv]: https://docs.astral.sh/uv/
