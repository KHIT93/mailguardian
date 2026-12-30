# Rebuild roadmap

MailScanner is effectively unmaintained (~50k lines of Perl, the sole primary
developer has left, and eFa shut down). MailGuardian has no production users
yet, so the cost of dropping it is near zero: the project is rebuilt from
scratch around a **Postfix + Rspamd** core, with the console UX as the product.

## Guiding decisions

- **Postfix + Rspamd core**; Rspamd owns the primary verdict via its milter.
- **Postfix is never containerized in production** — bare metal/VM is the
  flagship deployment; containers are the dev/homelab convenience path.
- **The Signal Engine is additive only** — it adjusts quarantine weight,
  annotates headers and thresholds on top of Rspamd's verdict; it never
  delivers or rejects on its own in v1.
- **Multi-node from day one at the schema level**; agents and multi-node UI
  land in Phase 4.
- **Fully local**: no cloud calls, no per-user licensing — the counterpoint to
  OpenEFA-style SaaS.

## Phase 0 — Foundation *(complete)*

- [x] Fresh stack: uv-managed FastAPI + SQLModel backend, Nuxt 4 +
      Nuxt UI v4 frontend, PostgreSQL via Alembic.
- [x] Dev infrastructure: `docker compose` with PostgreSQL and Redis.
- [x] CI: backend lint/tests + frontend build.
- [x] Core schemas and endpoints: auth (tokens, TOTP/passkeys, sessions,
      recovery codes), users, domains, allow/block lists, messages.
- [x] Scheduler/task runner for ingestion and signal jobs.

## Phase 1 — First end-to-end mail path *(complete)*

- [x] Installer for the full stack (Postgres, Postfix bare metal, Rspamd in
      milter mode + Redis, ClamAV via Rspamd, backend, frontend).
- [x] Milter integration: query Rspamd `/checkV2`, map metrics/symbols to the
      message schema, enforce the resulting action.
- [x] Quarantine semantics: files + DB metadata per node layout.
- [x] Postfix + Rspamd log ingestion tasks.
- [x] UI: message list/detail showing Rspamd symbols and verdict reasons.
- [x] Test suite with teeth: ingestion mapping units and migration checks;
      CI runs the whole suite on a real PostgreSQL service (full SMTP-path
      send/spam testing lands with Phase 4 packaging).
- [x] Real install docs (Debian 12 / Ubuntu LTS / AlmaLinux 9-10) with a
      complete `/etc/rspamd/` local.d set maintained by this project.

## Phase 1½ — Identifiers & wiring *(complete)*

Inserted before Phase 2: both changes are cross-cutting, and after Phase 2
doubles the endpoint surface the same work costs twice as much. Internal
integer primary keys stay; this phase changes the public surface only.

- [x] One composition root for settings, sessions and Rspamd clients
      (#248) — that-depends; framework-free DX, the `next` branch's
      injector experiment stays retired.
- [x] Public UUID identifiers across the API and console (#249) —
      unguessable handles for every record; UUIDs complement, never
      replace, endpoint authorization.

## Phase 2 — Policy and quarantine UX *(complete)*

- [x] Allow/block lists → Rspamd `settings`/`multimap` via Redis-backed maps,
      applied live without Postfix restarts (#228).
- [x] Quarantine browser: search, safe preview, release with re-scan, EML
      download, bulk delete (#229).
- [x] Learn spam/ham from quarantine via Rspamd `/learnspam|/learnham` (#230).
- [x] Rule/symbol management UI with per-domain score thresholds (#231).
- [x] Dashboards: volumes, held/quarantined, verdict-reason breakdowns,
      per-domain views (#232, #236).
- [x] Audit log completeness for every release/learn/policy action (#234),
      with audit-driven sign-in lockout.
- [x] Transport Log viewer over the entire processing log (#233).
- [x] GeoIP enrichment (#235) — optional, fully local MaxMind GeoLite2
      Country lookup from disk, off by default.

## Phase 2.1 — UI polish & console refinements *(complete)*

The UI/UX review follow-up, tracked in GitHub issues #250–#257.

- [x] UI foundations: theme, type & verdict language — one badge and
      plain words everywhere, self-hosted fonts, light/dark (#251).
- [x] App shell & navigation — dashboard sidebar by role, Ctrl/Cmd+K
      palette, domain switcher, sign-in returns you to your page (#252).
- [x] Shared patterns: typed API client generated from the OpenAPI
      schema, one UTable wrapper with server-side everything, URL-state
      filters, bulk bar, the three list states, seed data with awkward
      cases (#253).
- [x] Sign-in & account security screens — first-run admin, TOTP,
      passkeys, recovery codes shown once (#254).
- [x] Domains & users administration (#255).
- [x] Allow & block list management with conflict warnings (#256).
- [x] Accessibility & quality bar — keyboard, AA contrast in both
      modes, 44px touch targets, find-and-release verified in a real
      browser (#257). Automating that flow in CI belongs to Phase 4.

## Phase 3 — Signal Engine MVP *(complete)*

- [x] Signal runner as scheduler jobs consuming message metadata from
      Postgres; every signal: name, score contribution, human-readable
      explanation (#237).
- [x] MVP signals: first-contact sender/domain, volume/timing anomaly,
      auth-conflict (SPF/DKIM/DMARC pass with behavioral markers off)
      (#238).
- [x] Additive-only impact path — the runner maintains trust/baseline
      state in Postgres and the milter consults it at decision time;
      fully local heuristics, no cloud API ever (ONNX deferred until a
      signal actually needs a model) (#237).
- [x] "Signals" panel on message detail with prose explanations (#239).

## Phase 4 — Multi-node, packaging, launch

- [x] Thin agent role of the same binary per extra node; metadata forwarding
      and command dispatch via the scheduler; central console shows per-node
      queue/stats (#240).
- [x] Setup wizard in the SPA with safe defaults; versioned config +
      Alembic upgrades (#241).
- [ ] Compose reference topology + images (Postfix documented bare metal).
- [ ] GA launch: docs on mailguardian.org, CHANGELOG, migration helpers if
      demand appears.

## Watch items

- **Rspamd API stability:** wrap all Rspamd HTTP calls in one narrow client
  module so future API changes are a single-file fix.
- **Inline milter latency:** monitor p95; revisit in-process scoring if it
  climbs.
- **Scope discipline:** Phase 3 is gated on Phase 2 being solid. The signal
  engine earns attention; the console earns retention.
- **Trademark:** name kept with a documented rename-escape plan.
