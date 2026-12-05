#!/usr/bin/env bash
# One-time / after-pull setup: dependencies, database migrations, default knowledge.
set -euo pipefail
source "$(dirname "$0")/_env.sh"

"$PY" -m pip install -q -r requirements.txt
createdb -h localhost sdlc_platform 2>/dev/null || true
"$PY" -m alembic upgrade head
"$PY" - <<'PY'
from pathlib import Path
from sdlc_platform.db.base import session_scope
from sdlc_platform.services import knowledge
with session_scope() as session:
    docs = knowledge.ingest_directory(session, Path("rag_knowledge"))
print(f"Application knowledge: {len(docs)} documents indexed ({knowledge.vector_status()})")
PY
(cd web && npm install --no-audit --no-fund)
echo "Setup complete. Start with: scripts/run_api.sh  and  scripts/run_web.sh"
