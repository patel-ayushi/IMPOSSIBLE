# Submission checklist

The repository is public at https://github.com/patel-ayushi/IMPOSSIBLE. The demo video and the Devpost submission are not done yet. Each step that publishes something needs your explicit go-ahead.

## 1. Final local verification (≈3 min)
```bash
make setup
make test          # backend pytest + frontend type-check + vitest
make e2e           # Playwright journeys on an isolated stack
make build         # production frontend build
```
All of these passed on 2026-11-29 (see BUILD_STATUS → Verification results).

## 2. GitHub repository preparation
- [x] `git status`: confirmed no `.env`, keys, `data/*.rl` or `node_modules` are committed (`.gitignore` covers them)
- [x] First commit on `main`
- [x] **Public** GitHub repo: https://github.com/patel-ayushi/IMPOSSIBLE
- [x] Pushed `main`
- [x] **Required topic `relate`** and recommended topic `relate-neo4j-hackathon` are set. Optional extras: `neo4j`, `cypher`, `multi-agent`, `langgraph`, `or-tools`
- [x] Repo description set: "A graph-native autonomous AI negotiation arena powered by Relate by Neo4j and LangGraph."
- [x] README renders on GitHub, including the screenshots in `docs/screenshots/`
- [ ] Keep the repo public, with the topic, through Dec 17, 2026 (judging + announcement)

## 3. Demo video (≤ 2:00) recording checklist
- [ ] `make dev`; browser window 1600×1000 or larger; dark OS theme; notifications off; close other tabs
- [ ] Reset all three scenarios; pacing **Watchable**; mode **Policy-driven**
- [ ] Follow `docs/DEMO_SCRIPT.md` (timings, narration, captions)
- [ ] Show: conflicts appearing (red), *show blast radius in graph*, counter-offers, verified agreement, integrity check, **Execute plan** (FULFILLED), the cold-room disruption with impact analysis, the infeasible Expert mission with **Apply & renegotiate**, the Why-Relate comparison
- [ ] If you approve a live LLM test, include ~10 s of LLM-assisted mode (rules: key-dependent features should be shown). Otherwise don't mention it in the video.
- [ ] Use only your own audio/music or properly licensed music; no Relate logo or mascot edits
- [ ] Upload publicly viewable (YouTube unlisted/public or Vimeo); test it in a logged-out window
- [ ] Use Replay for re-takes: it reproduces recorded events exactly

## 4. Devpost form
- [ ] Title: **IMPOSSIBLE — The Autonomous AI Negotiation Arena**
- [ ] Paste the description from `docs/DEVPOST_SUBMISSION.md`
- [ ] Repo URL (https://github.com/patel-ayushi/IMPOSSIBLE, topic `relate`), video URL, screenshots from `docs/screenshots/`
- [ ] "Built with": relate-db, Cypher, Python, LangGraph, OR-Tools, FastAPI, React, TypeScript, Cytoscape.js, Tailwind CSS, Playwright, Anthropic Claude (optional)
- [ ] Statement of Relate capabilities, third-party tools and AI tools: copy the "Required disclosures" section
- [ ] Team members (1–4)
- [ ] Submit before **Dec 11, 2026, 6:00 PM PST** (you can still edit until the deadline)

## 5. Judging map (where each criterion is demonstrated)
| Criterion (points) | Evidence |
|---|---|
| Relate & connected context (30) | `docs/WHY_RELATE.md`; Graph Evidence tab (14 live Cypher queries); blast-radius highlight; impact traversal after chaos; in-transaction invariant; `make cypher` |
| Functionality & completeness (25) | 3 scenarios, chaos (10 kinds), replay, FULFILLED execution, integrity check; tests in BUILD_STATUS |
| Usefulness (20) | README §2; scenarios model real cold-chain / pharma / blood-bank coordination failures |
| Documentation & reproducibility (15) | README quick start (`make setup && make dev`), Makefile, deterministic benchmark, JSON snapshots in `data/snapshots/` |
| Creativity (10) | commitments-as-graph protocol; solver assumption cores turned into "who must concede"; honest infeasibility with repair buttons |
