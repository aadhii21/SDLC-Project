#!/usr/bin/env bash
# Backend test suite (uses the local PostgreSQL database sdlc_platform_test) + frontend typecheck.
set -euo pipefail
export SDLC_ENV_FILE=/nonexistent/.env  # tests never read the developer .env
source "$(dirname "$0")/_env.sh"
createdb -h localhost sdlc_platform_test 2>/dev/null || true
"$PY" -m pytest -q -p no:cacheprovider "$@"
(cd web && ./node_modules/.bin/tsc --noEmit -p tsconfig.json && echo "web typecheck: ok")
