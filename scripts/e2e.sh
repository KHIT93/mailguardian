#!/usr/bin/env bash
# Run the end-to-end browser test locally (development tooling).
#
# Brings up a throwaway stack — scratch SQLite database, seeded demo
# traffic, a fake Rspamd worker and a fake sendmail (the release re-scan
# and requeue need them), the backend on :8010 and the frontend preview
# on :3002 so the dev stack's :8000/:3000 stay untouched — then runs
# Playwright against it. Everything is torn down afterwards.
#
# In CI the e2e job uses the real ports with a PostgreSQL service
# instead; this script is the local path.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
DB_FILE="${E2E_DB:-/tmp/opencode/mg_e2e.db}"
LOG_DIR="$(mktemp -d)"
PIDS=()

# Fail fast if the throwaway ports are busy: a leftover server would
# answer the health check and the test would run against the wrong
# stack (or a stale build).
for port in 8010 3002 11333 11334; do
  if ss -ltn | grep -q ":$port "; then
    echo "e2e: port $port is busy — stop the process using it first." >&2
    exit 1
  fi
done

cleanup() {
  for pid in "${PIDS[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  # `uv run` spawns a child that outlives the subshell it was started
  # from — stop the actual listener by port.
  local pid
  for port in 8010 11333 11334; do
    pid=$(ss -ltnp 2>/dev/null | grep ":$port " | grep -oP 'pid=\K[0-9]+' | head -1)
    [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
  done
  rm -f "$DB_FILE"
  rm -rf "$BACKEND/var"
  rm -rf "$LOG_DIR"
}
trap cleanup EXIT

# --- throwaway database ------------------------------------------------
rm -f "$DB_FILE"
(
  cd "$BACKEND"
  MG_DATABASE_URL="sqlite:///$DB_FILE" uv run alembic upgrade head
  MG_DATABASE_URL="sqlite+aiosqlite:///$DB_FILE" uv run mgctl seed-demo --messages 60
)

# --- the stack ---------------------------------------------------------
# The fake Rspamd worker serves the default :11333 the backend expects.
python3 "$BACKEND/scripts/fake_rspamd.py" >"$LOG_DIR/fake_rspamd.log" 2>&1 &
PIDS+=($!)

(
  cd "$BACKEND"
  MG_DATABASE_URL="sqlite+aiosqlite:///$DB_FILE" \
  MG_SCHEDULER_ENABLED=false \
  MG_SENDMAIL_PATH="$BACKEND/scripts/fake_sendmail.sh" \
  MG_CORS_ORIGINS='["http://localhost:3002"]' \
  uv run uvicorn mailguardian.main:app --port 8010 >"$LOG_DIR/uvicorn.log" 2>&1
) &
PIDS+=($!)

for i in $(seq 1 30); do
  if curl -fs http://localhost:8010/api/v1/health >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
curl -fs http://localhost:8010/api/v1/health >/dev/null

# --- the frontend build, then Playwright (its webServer runs preview) --
(
  cd "$FRONTEND"
  E2E_BACKEND_URL=http://localhost:8010 \
  E2E_FRONTEND_URL=http://localhost:3002 \
  E2E_FRESH_SERVER=1 \
  npm run build
  E2E_BACKEND_URL=http://localhost:8010 \
  E2E_FRONTEND_URL=http://localhost:3002 \
  E2E_FRESH_SERVER=1 \
  npx playwright test "$@"
)
