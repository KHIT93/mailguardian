# Working on MailGuardian

Conventions and gotchas for developers and AI agents. Complements
[GLOSSARY.md](GLOSSARY.md) (the words) — this file is the workflow.

## Backend (`backend/`)

- **uv is the only package manager.** `uv add` / `uv add --dev` update
  `pyproject.toml` and the committed `uv.lock`; never edit the lock by hand.
  Python is pinned to 3.12 via `backend/.python-version`.
- **Config lives in `config.py`.** pydantic-settings with the `MG_` prefix,
  loaded from `backend/.env`. Read settings via `get_settings()`; never read
  `os.environ` elsewhere. New settings get a line in `.env.example` the same
  commit they appear in.
- **Alembic takes its URL from app settings** (`alembic/env.py` reads the
  same `MG_DATABASE_SERVER/PORT/USER/PASSWORD/NAME` components as the app —
  a complete `MG_DATABASE_URL` override wins); `alembic.ini` stays
  URL-free. Autogenerate needs a live
  database — `docker compose up -d postgres` first — and offline review is
  `uv run alembic upgrade head --sql`.
- **Every new model must be imported in `models/__init__.py`.** Alembic's
  metadata and the test tables are built from that import; a model that is
  not imported is invisible to migrations.
- **API layering is fixed:** tables in `models/<name>.py`, request/response
  shapes in `schemas/<name>.py`, routes in `api/v1/<resource>.py`, shared
  dependencies in `api/deps.py` (`SessionDep`). Routers are registered in
  `api/v1/__init__.py`.
- **Tests run on in-memory SQLite** (see `tests/conftest.py`). Keep unit
  tests dialect-neutral; PostgreSQL-specific behavior gets integration tests
  once Phase 1 adds them. `ruff check .` and `pytest` both gate CI.

## Frontend (`frontend/`)

- **Nuxt 4 structure:** pages and components under `app/`; the global
  stylesheet is `app/assets/css/main.css` (Tailwind CSS v4 + Nuxt UI import).
- **Nuxt UI v4 is the component source:** use `U*` components and their
  theming (`ui` prop, `app.config.ts`) before writing custom CSS; reach for
  Tailwind utilities before raw CSS either way.
- **Icons are lucide**, installed locally (`@iconify-json/lucide`), so builds
  and dev work offline.
- **npm is the package manager**, pinned via `packageManager` in
  `frontend/package.json`; a preinstall guard rejects yarn/pnpm. Use
  `npm run dev` — never `yarn` — so the lockfile stays authoritative.

## Repository

- **Commits follow Conventional Commits** (`feat:`, `fix:`, `chore:`,
  `docs:` with a scope where it helps), matching the existing history.
- **`.env` is never committed**; `.env.example` is the documented surface.
- **Docs live in `docs/`**, the plan in `ROADMAP.md`, the domain language in
  `_contrib/GLOSSARY.md`. Pending work is GitHub issues — update them, not
  prose checklists.
- **Postfix is never containerized in production**; the compose file is the
  dev convenience path and says so in its header.
