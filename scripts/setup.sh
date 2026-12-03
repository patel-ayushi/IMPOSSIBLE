#!/usr/bin/env bash
# One-time setup: Python deps (uv) + frontend deps (npm). Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }
command -v npm >/dev/null || { echo "Node.js 20+ / npm is required"; exit 1; }
echo "==> backend (Python 3.12 via uv, relate-db, LangGraph, OR-Tools, FastAPI)"
(cd backend && uv sync)
echo "==> frontend (React, Vite, Tailwind, Cytoscape)"
(cd frontend && npm ci)
echo "==> verifying Relate"
(cd backend && uv run python -c "import relate; c=relate.connect(':memory:'); print('relate-db', relate.__version__, '->', c.execute('RETURN 1 AS ok').single()['ok']); c.close()")
echo "Done. Start with: make dev   (or ./scripts/dev.sh)"
