#!/usr/bin/env bash
# Legacy console UI (Search / SQL / AgenticRetrieve / thin MCP chat).
# Prefer ../run_local.sh for the rag-managed-kb-style Agent UI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="$(cd "$ROOT/.." && pwd)"
PORT=8503

cd "$PROJECT"

echo "==> Frontend build (test_app/web)"
cd "$ROOT/web"
if [[ ! -f node_modules/typescript/lib/tsc.js ]] || \
   ! node -e "require('./node_modules/typescript/lib/tsc.js')" >/dev/null 2>&1; then
  echo "    Cleaning broken/incomplete node_modules..."
  rm -rf node_modules
fi
npm install
npm run build
cd "$PROJECT"

echo "==> Freeing port ${PORT} if occupied"
if command -v lsof >/dev/null 2>&1; then
  PIDS="$(lsof -tiTCP:"${PORT}" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "${PIDS}" ]]; then
    # shellcheck disable=SC2086
    kill ${PIDS} 2>/dev/null || true
    sleep 1
  fi
fi

echo "==> Starting test_app on 0.0.0.0:${PORT}"
echo "    Open http://localhost:${PORT}"

# Make test_app importable as package "application" via PYTHONPATH trick:
# run module path as test_app.server by temporarily mapping.
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

if command -v python3.13 >/dev/null 2>&1; then
  PYTHON=(python3.13)
elif command -v python3 >/dev/null 2>&1; then
  PYTHON=(python3)
else
  PYTHON=(python)
fi

# test_app uses `from application...` in some files and bare imports in others.
# Prefer running as: uvicorn with app dir on path and module server:app
cd "$ROOT"
# Rewrite package name expectations: server imports application.* — create shim
if [[ ! -e application ]]; then
  ln -sfn . application
fi
exec "${PYTHON[@]}" -m uvicorn application.server:app --host 0.0.0.0 --port "${PORT}"
