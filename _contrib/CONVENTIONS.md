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
  URL-free. Autogenerate needs a live database at head: with no Docker,
  a scratch SQLite file works (`MG_DATABASE_URL=sqlite:///scratch.db uv
  run alembic upgrade head && ... revision --autogenerate`); offline
  review of PostgreSQL DDL is `uv run alembic upgrade <from>:<to> --sql`
  — run it before committing any migration.
- **Every new model must be imported in `models/__init__.py`.** Alembic's
  metadata and the test tables are built from that import; a model that is
  not imported is invisible to migrations.
- **API layering is fixed:** tables in `models/<name>.py`, request/response
  shapes in `schemas/<name>.py`, routes in `api/v1/<resource>.py`, shared
  dependencies in `api/deps.py` (`SessionDep`, `CurrentUserDep`,
  `AdminUserDep`, `RspamdClientDep`). Routers are registered in
  `api/v1/__init__.py`. Business logic goes in `services/` (and
  `parsers/` for log lines), never in routers.
- **One composition root: `runtime.py`** (that-depends). All wiring lives
  on `CoreContainer` — settings and the session factory are Singletons,
  DB sessions a ContextResource (one per request/job/CLI run via
  `container_context`), Rspamd clients a Factory the caller closes.
  Request dependencies through the Annotated aliases in `api/deps.py`
  or `Provide[CoreContainer.x]` defaults; resolve imperatively with
  `await CoreContainer.x()` (async) or `.resolve_sync()` (sync main()).
  Never construct engines or clients inline, and never reintroduce a DI
  container framework — the `next` branch's injector experiment is
  retired on DX grounds.
- **UUIDs are the public handles.** Integer primary keys stay internal
  (FK integrity, join performance); every externally addressable record
  carries a `uuid` column, routes and response schemas use it
  exclusively, and audit `target_id` values store uuids. New models get
  a uuid — and remember PostgreSQL requires ORDER BY columns to appear
  in GROUP BY.
- **Tests run on a per-test SQLite file** (`db_url` fixture) with direct
  seeding through the `run_db` helper; the app's session dependency is
  overridden. Set `MG_TEST_DATABASE_URL` and the whole suite runs against
  one PostgreSQL database instead, schema dropped and recreated per test —
  that is exactly what CI does. Keep tests dialect-neutral so both modes
  pass. `ruff check .` and `pytest` both gate CI.

## Frontend (`frontend/`)

- **Nuxt 4 structure:** pages and components under `app/`; the global
  stylesheet is `app/assets/css/main.css` (Tailwind CSS v4 + Nuxt UI import).
- **Nuxt UI v4 is the component source:** use `U*` components and their
  theming (`ui` prop, `app.config.ts`) before writing custom CSS; reach for
  Tailwind utilities before raw CSS either way.
- **The typed API client is generated.** `app/lib/client/` comes from the
  backend's OpenAPI schema: after changing any route, run `npm run
  generate:api` (dumps `backend/openapi.json` offline via uv, regenerates
  the SDK) and commit the result like a lockfile — never edit it by hand.
  Call the SDK through the `api-client` plugin's client: it attaches the
  bearer token and the session-expiry redirect. URL-visible state (filters,
  paging) uses `useQueryState`; tables use `DataTable.vue` (UTable wrapper
  with server-side sort/filter/page, selection and the loading/empty/
  error states).
- **Icons are lucide**, installed locally (`@iconify-json/lucide`), so builds
  and dev work offline.
- **npm is the package manager**, pinned via `packageManager` in
  `frontend/package.json`; a preinstall guard rejects yarn/pnpm. Use
  `npm run dev` — never `yarn` — so the lockfile stays authoritative.
- **The end-to-end browser test** is `frontend/e2e/` under Playwright
  (`npm run test:e2e`): sign in, find a held message, release it. Run it
  locally with `scripts/e2e.sh` from the repo root — it brings up a
  throwaway stack (scratch SQLite seeded with `mgctl seed-demo`, the
  fake Rspamd worker and fake sendmail from `backend/scripts/` so the
  release re-scan and requeue succeed, backend on :8010, frontend
  preview on :3002 — the dev stack's ports stay free) and tears it down
  afterwards. CI runs the same spec as the `e2e` job against a real
  PostgreSQL service on the standard ports. The spec waits for the
  `data-app-ready` marker (`app.vue` sets it on mount) before touching
  forms — an un-hydrated shell would submit natively.

## Repository

- **Commits follow Conventional Commits** (`feat:`, `fix:`, `chore:`,
  `docs:` with a scope where it helps), matching the existing history.
- **`.env` is never committed**; `.env.example` is the documented surface.
- **Docs live in `docs/`**, the plan in `ROADMAP.md`, the domain language in
  `_contrib/GLOSSARY.md`. Pending work is GitHub issues — update them, not
  prose checklists.
- **Postfix is never containerized in production**; the compose file is the
  dev convenience path and says so in its header.

## Traps we have already hit

Learned the hard way during Phases 0–1; check this list before debugging
a "weird" failure:

- **SQLModel 0.0.51 does not auto-map `list`/`dict` fields** to JSON
  columns — every such field needs `sa_type=JSON` or model import fails
  with "has no matching SQLAlchemy type".
- **A field named `uuid` shadows the `uuid` module** inside the class
  body: annotate with `UUID` imported directly (`from uuid import UUID`),
  never `uuid.UUID`, or model definition explodes with
  `'FieldInfo' object has no attribute 'UUID'`.
- **Alembic autogenerate emits `sqlmodel.sql.sqltypes.AutoString` without
  importing sqlmodel** — add `import sqlmodel` to every generated
  migration or it fails at apply time.
- **Alembic's configparser interpolates `%`** — URL-quoted database
  passwords break migrations; `alembic/env.py` escapes it (see the
  `%%` there before changing it).
- **SQLAlchemy `.is_()` only works with `None`** — for nullable column
  comparisons against values, branch the query instead of
  `column.is_(value)`.
- **pytest resolves fixtures by parameter name** — renaming a fixture
  parameter to silence a linter breaks lookup; request the fixture under
  its real name (or don't request it at all).
- **The GitHub MCP creates unknown labels only on the no-parent issue
  path**, and parallel issue creations race on the same new label —
  bootstrap each new label once, sequentially, before batching.
- **`logging.config.dictConfig` does not remove previously attached
  handlers on Python 3.12** (`remove_existing_handlers` is 3.13+).
  Uvicorn configures its own loggers before the app module is
  imported, so a second `dictConfig` would stack handlers and emit
  every uvicorn line twice. `mailguardian/logging.py` clears the
  taken-over loggers before applying its config — keep that clear if
  you ever extend it.

## Local development environment (this machine)

Facts an agent needs to work and validate here:

- **No Docker and no local Postfix/Rspamd.** The milter and Rspamd client
  are validated at the service layer with fake transports; nothing here
  can send real mail. Full SMTP-path testing is deferred to Phase 4
  packaging (see ROADMAP).
- **The real PostgreSQL is remote**: `backend/.env` points at it.
  Validation loop used for Phases 0–1: create a scratch database on that
  server, run the whole suite with `MG_TEST_DATABASE_URL`, then drop the
  scratch database; apply real migrations with `mgctl db-upgrade` and
  smoke-test the API with uvicorn + curl. Leave the dev database at
  head with zero rows when done.
- **`mgctl` is the operator CLI**: `mgctl create-admin --email …` (first
  or promoted admin), `mgctl db-upgrade` (migrations from app settings).
- **Frontend checks**: `npm run typecheck` then `npm run build` —
  CI runs both, in that order, and `vue-tsc` catches template errors
  the build happily ships; `npm run preview` +
  `curl localhost:3000` smoke-tests SSR pages. Kill stray preview
  servers with `pkill -f "server/index[.]mjs"` (bracket it — a plain
  pattern matches your own shell and kills it).
