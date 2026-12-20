# AGENTS.md

MailGuardian: a self-hosted mail-gateway control plane for **Postfix + Rspamd** —
Python/FastAPI backend (`backend/`), Nuxt 4 + Nuxt UI v4 frontend (`frontend/`),
PostgreSQL. This is a fresh rebuild on the `rebuild/tech-stack` branch; the old
MailScanner/PHP stack is gone.

## Pointers

- **Domain language** — read `_contrib/GLOSSARY.md` before naming anything in
  code, docs, or issues. *Verdict*, *signal*, *node*, *allow/block list* have
  fixed meanings, and MailScanner-era words (*rule*, *whitelist*, *scanner
  host*) are retired.
- **Conventions and gotchas** — read `_contrib/CONVENTIONS.md` before changing
  backend or frontend code: uv and Alembic workflow, API layering, test
  dialect, commit style, and the traps that cost time.
- **Plan and status** — `ROADMAP.md` carries the phased rebuild plan;
  `CHANGELOG.md` records what has landed. Pending work is tracked in GitHub
  issues on the project board, not in prose files.

## Non-negotiables

- The mail core is Postfix (bare metal) + Rspamd; MailScanner and
  SpamAssassin concepts stay retired.
- Postfix is never containerized in production; containers are the
  dev/homelab path only.
- The Signal Engine adjusts Rspamd's verdict (weights, flags, thresholds);
  it never delivers or rejects on its own.
- Everything runs locally — no cloud calls, no per-user licensing.
- MailGuardian is independent: study other products' public concepts if
  needed, but never copy their branding or text, claim affiliation, or
  integrate proprietary services at runtime.
