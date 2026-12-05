# Shared environment for the run scripts (sourced, not executed).
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# The project lives on an iCloud-synced Desktop: keep Python bytecode out of
# it, otherwise evicted __pycache__ files make imports hang.
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-$HOME/Library/Caches/sdlc-platform/pycache}"
PY="${PY:-$ROOT/.venv/bin/python}"
if [ -z "${SDLC_ENV_FILE:-}" ] && [ -f "$ROOT/.env" ] && ls -lO "$ROOT/.env" 2>/dev/null | grep -q dataless; then
  echo "ERROR: .env is an iCloud placeholder. In Finder, right-click .env -> Download Now." >&2
  exit 1
fi
