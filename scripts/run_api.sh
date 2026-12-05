#!/usr/bin/env bash
# Platform API (FastAPI + workflow runner) on http://127.0.0.1:8787
set -euo pipefail
source "$(dirname "$0")/_env.sh"
"$PY" -m alembic upgrade head
exec "$PY" -m uvicorn api.main:app --host 127.0.0.1 --port "${API_PORT:-8787}" "$@"
