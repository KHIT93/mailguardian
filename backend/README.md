# MailGuardian — backend

Python (FastAPI + SQLModel + Alembic) control-plane API for the
Postfix + Rspamd mail gateway. Managed with [uv](https://docs.astral.sh/uv/).

## Requirements

- Python 3.12+ (uv installs a managed interpreter automatically)
- PostgreSQL 16+ (run `docker compose up -d postgres redis` from the repo
  root for local development)

## Quick start

```bash
uv sync                        # create venv and install dependencies
cp .env.example .env           # adjust the MG_DATABASE_* settings if needed
uv run alembic upgrade head    # apply database migrations
uv run uvicorn mailguardian.main:app --reload
```

The API is then served at <http://localhost:8000>, with interactive
docs at <http://localhost:8000/api/docs>.

## Tests and linting

```bash
uv run pytest
uv run ruff check .
```
