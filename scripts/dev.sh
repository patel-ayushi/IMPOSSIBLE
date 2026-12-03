#!/usr/bin/env bash
# Start the FastAPI backend (port 8787) and the Vite frontend (port 5173) together.
set -euo pipefail
cd "$(dirname "$0")/.."
API_PORT="${API_PORT:-8787}"
(cd backend && uv run uvicorn impossible.api.app:app --port "$API_PORT") &
API_PID=$!
trap 'kill $API_PID 2>/dev/null || true' EXIT INT TERM
for _ in $(seq 1 60); do curl -sf "http://127.0.0.1:$API_PORT/api/v1/health" >/dev/null && break; sleep 0.5; done
echo "Backend ready on http://127.0.0.1:$API_PORT (API docs: /docs)"
cd frontend && IMPOSSIBLE_API="http://127.0.0.1:$API_PORT" npm run dev
