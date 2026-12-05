#!/usr/bin/env bash
# Web app dev server on http://localhost:5173 (proxies /api to the API on 8787)
set -euo pipefail
cd "$(dirname "$0")/../web"
[ -d node_modules ] || npm install --no-audit --no-fund
exec ./node_modules/.bin/vite --port 5173 "$@"
