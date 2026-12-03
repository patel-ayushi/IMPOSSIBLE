.PHONY: setup dev backend frontend test test-backend test-frontend e2e demo bench cypher build

setup:            ## install all dependencies
	./scripts/setup.sh
dev:              ## run backend + frontend (http://localhost:5173)
	./scripts/dev.sh
backend:          ## backend only (http://127.0.0.1:8787, OpenAPI at /docs)
	cd backend && uv run uvicorn impossible.api.app:app --port 8787
frontend:         ## frontend only
	cd frontend && npm run dev
test: test-backend test-frontend
test-backend:     ## 111 pytest tests (graph, constraints, agents, lifecycle, replay, chaos, integration, API)
	cd backend && uv run pytest
test-frontend:    ## vitest unit tests + type-check
	cd frontend && npx tsc -b && npm test
e2e:              ## Playwright browser tests on an isolated stack (ports 8788/5174, temp store)
	cd frontend && npx playwright install chromium && npx playwright test
demo:             ## headless: seed, negotiate all scenarios, inject chaos, export JSON snapshots (stop the server first)
	cd backend && uv run python scripts/demo.py
bench:            ## graph-coordinated vs graph-free baseline -> docs/benchmark_results.json
	cd backend && uv run python scripts/benchmark.py --repeats 3
build:            ## production frontend build (served by the backend at http://127.0.0.1:8787)
	cd frontend && npm run build
cypher:           ## example read-only Cypher query against data/impossible.rl
	cd backend && uv run python scripts/cypher.py "MATCH (x:Conflict) RETURN x.sid AS scenario, x.kind AS kind, x.status AS status, x.detail AS detail LIMIT 10"
