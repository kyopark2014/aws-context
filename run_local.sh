#!/usr/bin/env bash
# Local build + run: frontend (npm) then FastAPI (uvicorn) on :8502
# Legacy console UI lives in test_app/ (see test_app/run_local.sh).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT=8502

cd "$ROOT"

echo "==> Frontend build (application/web)"
cd application/web
if [[ ! -f node_modules/typescript/lib/tsc.js ]] || \
   ! node -e "require('./node_modules/typescript/lib/tsc.js')" >/dev/null 2>&1; then
  echo "    Cleaning broken/incomplete node_modules..."
  rm -rf node_modules
fi
npm install
npm run build
cd "$ROOT"

echo "==> Freeing port ${PORT} if occupied"
if command -v lsof >/dev/null 2>&1; then
  PIDS="$(lsof -tiTCP:"${PORT}" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "${PIDS}" ]]; then
    echo "    Port ${PORT} in use by PID(s): ${PIDS} — killing"
    # shellcheck disable=SC2086
    kill ${PIDS} 2>/dev/null || true
    sleep 1
    PIDS="$(lsof -tiTCP:"${PORT}" -sTCP:LISTEN 2>/dev/null || true)"
    if [[ -n "${PIDS}" ]]; then
      # shellcheck disable=SC2086
      kill -9 ${PIDS} 2>/dev/null || true
      sleep 0.5
    fi
  else
    echo "    Port ${PORT} is free"
  fi
else
  echo "    lsof not found; skipping port check"
fi

echo "==> Starting uvicorn on 0.0.0.0:${PORT}"
echo "    Open http://localhost:${PORT}"

if command -v python3.13 >/dev/null 2>&1; then
  PYTHON=(python3.13)
elif command -v python3 >/dev/null 2>&1; then
  PYTHON=(python3)
else
  PYTHON=(python)
fi
echo "    Using: ${PYTHON[*]} ($(${PYTHON[*]} -c 'import sys; print(sys.version.split()[0])'))"
exec "${PYTHON[@]}" -m uvicorn application.server:app --host 0.0.0.0 --port "${PORT}"
