# MailGuardian

Self-hosted mail-gateway control plane for **Postfix + Rspamd**: a great UI/UX
for users and admins to see, understand, and control mail flow — fully local,
no cloud calls, no per-user licensing.

> **Status: rebuild in progress.** The `rebuild/tech-stack` branch is a fresh
> start: the legacy MailScanner/PHP application has been removed. Track
> progress in [ROADMAP.md](ROADMAP.md).

## Stack

| Layer     | Technology                                            |
| --------- | ----------------------------------------------------- |
| Backend   | Python 3.12, FastAPI, SQLModel, Alembic (uv-managed)  |
| Database  | PostgreSQL                                            |
| Frontend  | Nuxt 4 + Nuxt UI v4 (Tailwind CSS v4)                 |
| Mail core | Postfix (bare metal) + Rspamd (milter) + Redis        |

## Repository layout

```
backend/           uv-managed FastAPI service (API, models, migrations)
frontend/          Nuxt 4 + Nuxt UI v4 application
docker-compose.yml development infrastructure (PostgreSQL, Redis)
ROADMAP.md         the rebuild plan and its phases
docs/              installation, operations and CLI documentation
```

## Development quickstart

### 1. Infrastructure

```bash
docker compose up -d postgres redis
```

### 2. Backend

```bash
cd backend
uv sync                        # create the venv and install dependencies
cp .env.example .env           # adjust the MG_DATABASE_* settings if needed
uv run alembic upgrade head    # apply database migrations
uv run uvicorn mailguardian.main:app --reload
```

The API is served at <http://localhost:8000>, with interactive docs at
<http://localhost:8000/api/docs>.

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

The UI is served at <http://localhost:3000>.

### 4. Tests and linting

```bash
cd backend && uv run pytest && uv run ruff check .
cd frontend && npm run build
```

## Operator CLI

`mgctl` ships with the backend. Local lifecycle commands (`upgrade`,
`create-admin`, `seed-demo`, …) run on the server; daily operations
sign in to the console with a long-lived API token:

```bash
cd backend
uv run mgctl login --url http://localhost:8000 --email admin@example.org
uv run mgctl --help
```

See [docs/cli.md](docs/cli.md) for the command groups, JSON output and
automation variables.

## License

GPL-3.0-or-later — see [LICENSE](LICENSE).
