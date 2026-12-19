# Changelog

All notable changes to MailGuardian are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Removed

- The legacy MailScanner/PHP application and its installer: MailScanner is
  unmaintained and the whole stack is being rebuilt.

### Added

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
