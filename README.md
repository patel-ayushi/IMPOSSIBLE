# IMPOSSIBLE — The Autonomous AI Negotiation Arena

**Five AI agents. Conflicting promises. One shared reality.**

IMPOSSIBLE is a working, reproducible arena where five specialised operations agents (logistics, procurement, warehouse, finance, delivery) make locally reasonable promises that are collectively impossible. Then they negotiate their way back to a plan that physically works. Every promise is a node in an embedded **Relate** graph database. Conflicts are found with Cypher. The graph decides who has to negotiate and what each disruption breaks. A deterministic OR-Tools CP-SAT arbiter and an independent validator make sure nothing infeasible is ever committed. When no agreement exists, the system proves it, names the blocking constraints, and lets you change one assumption and retry.

Built for the **Relate by Neo4j Hackathon 2026**. Repository: https://github.com/patel-ayushi/IMPOSSIBLE (GitHub topics: `relate`, `relate-neo4j-hackathon`).

> When AI agents disagree, the graph remembers the truth.

![Live conflicts: two agents claim Reefer-01, the budget is oversubscribed, and the graph pulls the customer promise into the negotiation](docs/screenshots/01-live-conflicts.png)

| | |
|---|---|
| ![Verified agreement with live integrity check](docs/screenshots/02-verified-agreement.png) | ![A conflict's dependency blast radius, highlighted from persisted graph evidence](docs/screenshots/03-blast-radius.png) |
| ![Cold-room failure: graph impact analysis and replanning](docs/screenshots/06-chaos-impact.png) | ![Proven infeasible with one-click repairs](docs/screenshots/08-proven-infeasible.png) |
| ![Replay paused on the disruption: the previous agreement as it stood, 7 commitments flagged at risk](docs/screenshots/10-replay-disruption-at-risk.png) | ![Judge tour step 6: how a disruption changed the result, from live data](docs/screenshots/11-judge-tour.png) |

*Screenshots of the running app, captured by `SCREENSHOTS=1 npx playwright test e2e/screenshots.spec.ts`.*

---

## 1. What it does

1. Pick a mission (three included). Press **UNLEASH THE AGENTS**.
2. ATLAS, NOVA, VAULT, LEDGER and PULSE each propose commitments from their own bounded view: trucks, stock, purchases, funding, customer promises.
3. The proposals go into Relate as `Commitment` nodes with `COMMITMENT_ALLOCATES_RESOURCE` / `COMMITMENT_DEPENDS_ON` edges.
4. Cypher pattern queries find the real conflicts: double-booked trucks, oversubscribed stock or budget, stock that won't be ready before departure, missed deadlines, uncovered demand. An independent validator checks the same plan and must agree.
5. A variable-length traversal computes each conflict's blast radius. The owners of the blocking options inside that radius are selected to negotiate.
6. Agents put structured, typed counter-offers on the table (reschedule, swap trucks, change supplier, reallocate stock, release the contingency budget, use a customer-authorised window or partial delivery). The validator screens each one.
7. CP-SAT arbitrates over the offered options only. If no agreement exists yet, its blocking set drives the next round. LEDGER can object to an expensive agreement and ask for more concessions.
8. The verified agreement is committed in **one Relate transaction**. That transaction checks the scenario version and re-runs every conflict query over the ACCEPTED commitments (must be 0 rows) before it commits.
9. If nothing works, an **irreducible** set of blocking constraints is reported, with one-click "change one assumption and renegotiate" repairs.
10. A verified agreement is a **plan**: orders are *scheduled, not delivered*. **Execute plan** moves it from ACCEPTED to FULFILLED in one transaction, after re-validation, and only then marks orders DELIVERED. A lifecycle bar shows Proposed → Verified → Accepted → Executing → Fulfilled, and a live **integrity check** shows that at most one agreement is accepted per scenario and that it still holds against the current state.
11. The **Chaos Engine** lets you break things mid-flight (remove a truck, destroy stock, cut the budget, move a deadline, delay a supplier). The change is recorded in Relate with its before/after values. The graph traces exactly which commitments depend on the changed node and flags them **at risk**, names the agents who must revisit their promises, and starts a new negotiation. Unaffected commitments are carried over. The decision then compares the **old agreement with the new one**, order by order and agent by agent.
12. **Replay** reads the persisted events back, starting with the disruption that caused a replan. At every step the graph is rebuilt as it was at that moment: commitment statuses, conflicts, at-risk flags and even resource values from before a disruption (property history in Relate). No future state leaks in. A **story** view explains each recorded event in plain language next to the technical transcript, and an optional **Judge tour** walks through the 7 key ideas using the live scenario data.

Everything you see in the UI comes from the backend's Relate state. The live view and the replay come from the same persisted, ordered event log. The graph can be time-travelled to any event (`?at_seq=`).

## 2. Who benefits

Any organisation that lets several automated agents (or teams with their own systems) commit shared resources: 3PLs, cold-chain and pharma distribution, manufacturing supply, field service, hospital logistics. The pattern is general. Agents make *promises* against *shared resources*, and someone has to catch the moment those promises stop being jointly satisfiable — before customers do.

## 3. How the graph solves the coordination problem

| Coordination question | Answered by (real Cypher in `backend/impossible/graph/repository.py`) |
|---|---|
| Which promises compete for the same truck at the same time? | `(c1)-[a1:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck)<-[a2]-(c2) WHERE a1.start < a2.end AND a2.start < a1.end` |
| Is a lot, supplier or budget oversubscribed? | aggregate `sum(a.qty)` / `sum(a.amount)` per resource vs. its limit |
| Will stock be ready before the truck leaves? | `(t:TRANSPORT)-[:COMMITMENT_DEPENDS_ON]->(p:PROCURE)-[:…]->(s:Supplier)`, plus optional `PICKUP` |
| Who and what does this conflict reach? | `(d)-[:COMMITMENT_DEPENDS_ON*1..4]->(c)` from `CONFLICT_INVOLVES` |
| What breaks if this truck, lot or supplier changes? | `IMPACT_FROM_NODE` traversal from the mutated node |
| What has this agent already offered? | `(:Agent)-[:AGENT_MADE_OFFER]->(:CounterOffer {run})` (no repeated offers) |
| Is the final state safe? | every conflict query re-run over `status: 'ACCEPTED'`, inside the commit transaction |

See [docs/WHY_RELATE.md](docs/WHY_RELATE.md) and the in-app **Why Relate Matters** and **Graph Evidence** tabs.

## 4. Why Relate

- **Embedded and file-backed.** A single `data/impossible.rl` file, `pip install relate-db`, no server to run. Judges clone and go.
- **Cypher.** Overlap detection, aggregation, variable-length dependency traversal, `EXISTS {}` subqueries, list comprehensions and `shortestPath` all run in the embedded engine (verified against `relate-db 1.3.0`).
- **Real transactions.** `autocommit=False` → `commit()` / `rollback()` give us atomic agreement commits with an in-transaction invariant check.
- **Agent-native.** Commitments, conflicts, offers, decisions and events form one connected, queryable history. That history is the coordination substrate, not a log on the side.

## 5. Storage

**File-backed and persistent.** The authoritative store is `data/impossible.rl` (override with `IMPOSSIBLE_DB`). It survives restarts (tested). Benchmarks and the comparison endpoint use separate throwaway `:memory:` stores, so they never touch your demo data. Relate allows one writable process per store, so the app routes every database call through a single writer thread ([backend/impossible/graph/worker.py](backend/impossible/graph/worker.py)).

## 6. Install

Requirements: **Python 3.12+ via [uv](https://docs.astral.sh/uv/)** and **Node.js 20+**. No API keys, no Docker.

```bash
git clone https://github.com/patel-ayushi/IMPOSSIBLE.git impossible && cd impossible
```

```bash
make setup        # = ./scripts/setup.sh  (uv sync + npm ci + Relate self-check)
```

## 7. Run

```bash
make dev          # backend on :8787 + frontend on :5173
```

Open **http://localhost:5173**. The first backend start seeds all three scenarios into `data/impossible.rl`. The OpenAPI docs are at http://127.0.0.1:8787/docs.

Single-process alternative: `make build && make backend`, then open http://127.0.0.1:8787 (FastAPI serves the built UI).

## 8. Run a scenario

1. Choose **The Last Truck** (Medium), **The Vanishing Inventory** (Hard) or **The Impossible Deadline** (Expert).
2. Press **UNLEASH THE AGENTS**. Pacing: *Instant*, *Watchable* (default) or *Cinematic*. Pacing only adds display delay between workflow nodes; the computation is identical.
3. **Pause** / **Step** run exactly one LangGraph node at a time.
4. When it finishes, the **Decision** tab explains the outcome (all ten explainability questions; see [docs/AGENT_PROTOCOL.md](docs/AGENT_PROTOCOL.md)).
5. In the **Chaos Engine** tab, inject a preset or custom disruption. A new negotiation starts from the mutated state.
6. Press **Replay** to scrub through the recorded events with the graph shown *as of* each event (⏮ ⏭ jump between key moments, ‹ › step one event, coloured ticks mark disruptions, conflicts and agreements).
7. In the Decision tab: **show blast radius in graph** highlights a conflict's dependency reach (from persisted traversal results); **Before vs after** compares the round-0 proposals with the verified agreement; **Execute plan** fulfills it.
8. Graph lenses (**full graph · conflicts · agreement · disruption**) show focused subsets of the same Relate snapshot. Hover a commitment to light up its dependency chain; hover or click a relationship for its type and properties; click a node to inspect it.
9. **Judge tour** (top bar) gives a 7-step guided explanation using this scenario's real data. The full step-by-step test runbook is [docs/FINAL_TESTING_GUIDE.md](docs/FINAL_TESTING_GUIDE.md).

Headless (no browser): `make demo` (stop the server first: one process per store).

## 9. Inspect the graph and run real Cypher

- In the app: **Graph Evidence** tab → 14 parameterized, read-only catalog queries executed against Relate, with the Cypher shown. Click any graph node for the node inspector (properties plus incoming and outgoing relationships).
- From the shell (read-only connection; if the server holds the lock, it queries a point-in-time copy):

```bash
cd backend && uv run python scripts/cypher.py "MATCH (a:Agent {sid: 'last-truck'})-[:AGENT_MADE_OFFER]->(o:CounterOffer) RETURN a.code AS agent, o.description AS offer, o.status AS status"
```

- JSON snapshots read from Relate (graph + events per run) are written to `data/snapshots/` by `make demo`.

## 10. Tests

```bash
make test         # 111 backend tests (pytest) + type-check + 23 frontend unit tests (vitest)
make e2e          # 8 Playwright browser journeys on an isolated stack (temp Relate store, ports 8788/5174)
make bench        # head-to-head benchmark -> docs/benchmark_results.json
```

The suite covers persistence across restart, the FULFILLED lifecycle, single-agreement integrity, interrupted-run recovery, injection-safe parameters, Cypher-vs-validator agreement, dependency paths, thread affinity and serialized writes, stale-version and invariant rollbacks, lifecycle transitions, 36 randomized solver/validator property cases, irreducibility of infeasible cores, LLM output containment, bounded rounds, no repeated offers, crash safety (no half-commits), chaos recovery, ordered events and API input validation.

## 11. Optional LLM assistance

**Provider:** Anthropic. **Model:** `claude-opus-5-5` by default (override with `IMPOSSIBLE_LLM_MODEL`). **Where judges enter their key:** export `ANTHROPIC_API_KEY` (or put it in a `.env` you source) before `make dev`. Then choose **LLM-assisted** in the mode selector (it stays disabled without a key). Calls are capped by `IMPOSSIBLE_LLM_MAX_CALLS` (default 40 per run) and `IMPOSSIBLE_LLM_MAX_TOKENS`. Claude (default `claude-opus-5-5`, configurable) chooses which of an agent's graph-derived candidate concessions to offer and writes the rationale, using structured outputs. It also summarizes the final graph evidence, clearly labelled as such. Its output is validated: unknown option ids are dropped, counts are capped, calls are budgeted, and refusals or errors fall back to the deterministic policy, with a visible `LLM_FALLBACK` event. The LLM never writes Cypher, never changes state, and is never the mathematical source of truth. A Claude Code subscription does not imply API access. This mode is optional, and it was **not exercised against the live API during development** (no key was used). It is covered by mocked tests.

## 12. What works without paid keys

Everything. The default mode is **Policy-driven autonomous negotiation**: deterministic agent policies make decisions from graph state and real constraints. Same seeds, same results. We do not describe these decisions as LLM-generated.

## 13. Measured results (from `make bench`, 3 repeats, Apple Silicon)

| Case | System | Outcome | Rounds | Invalid agreements blocked | Objective |
|---|---|---|---|---|---|
| The Last Truck | IMPOSSIBLE | FEASIBLE | 2 | 1 | 1,840 |
| | Graph-free baseline | FEASIBLE | 2 | 2 | 1,890 |
| The Vanishing Inventory | IMPOSSIBLE | FEASIBLE | 2 | 1 | 1,415 |
| | Graph-free baseline | no valid agreement | 6 | 6 | – |
| The Impossible Deadline | IMPOSSIBLE | **proven INFEASIBLE** | 4 | 1 | – |
| | Graph-free baseline | no valid agreement (cannot prove why) | 6 | 6 | – |
| Deadline + authorised +$600 | IMPOSSIBLE | FEASIBLE | 4 | 1 | 3,315 |
| | Graph-free baseline | no valid agreement | 6 | 6 | – |

**Ablation (honest):** disabling the graph's blast-radius scoping of participants leaves every outcome and objective unchanged. It reduced rounds and offers in 1 of 6 cases and added a round in 2. The graph's decisive roles are conflict detection, dependency-driven impact and carry-over, the transactional invariant and the explanations. Participant scoping mainly keeps negotiation local.

The baseline is **faster per decision** (≈0.2–0.5 ms vs ≈120–240 ms). It has no database and no solver, and we report that plainly. Full table, metric definitions and disruption-discovery numbers: [docs/EVALUATION.md](docs/EVALUATION.md).

## 14. Known limitations

- One truck carries one order per trip (no split or multi-stop loads). Lateness is measured against the original promise. Time is in integer minutes over a 12-hour shift.
- Infeasibility cores are *irreducible with respect to the modeled constraint groups* (deletion filter). We do not claim minimum cardinality. Physical rules (truck exclusivity, one truck per order, stock coverage) are never relaxed.
- One concurrent negotiation per scenario. Relate admits one writer process per store, so the CLI queries a copy while the server runs.
- LLM mode is implemented and tested with mocks, but was not run against the live Anthropic API during development.
- LangGraph checkpoints use LangGraph's `InMemorySaver`; we found no Relate LangGraph checkpointer, so we do not claim one. A run cannot resume mid-negotiation after a restart. On startup, interrupted runs are closed as `INTERRUPTED` (open commitments rejected, accepted agreements untouched), and re-running is deterministic. All business state and events are in Relate.
- After **Execute plan**, the scenario's shift is closed (FULFILLED). Further negotiation or disruption requires Reset. Stock levels are not decremented on execution; orders are marked DELIVERED. Execution is one atomic transaction: the lifecycle bar's *Executing* stage is shown while that request is in flight, and there is no persisted in-transit state (no per-truck dispatch tracking).
- The story panel narrates recorded events with fixed sentence templates per event type, filled from each event's payload. It is not LLM-generated, and it says nothing that isn't in the event.
- The relatedb.ai docs site could not be fetched from the build environment (TLS errors), so Relate APIs were verified against the GitHub docs and the installed package. The Devpost rules were read in a browser on 2026-11-29: see [docs/HACKATHON_RULES_CHECK.md](docs/HACKATHON_RULES_CHECK.md).

## 15. Licenses and AI-assisted development

MIT licensed (see `LICENSE`). Third-party: relate-db (Apache-2.0), LangGraph (MIT), Google OR-Tools (Apache-2.0), FastAPI (MIT), Pydantic (MIT), Uvicorn (BSD-3), sse-starlette (BSD-3), Anthropic Python SDK (MIT), React (MIT), Vite (MIT), Tailwind CSS (MIT), Cytoscape.js (MIT), Motion/framer-motion (MIT), Lucide (ISC), Vitest (MIT), Playwright (Apache-2.0). No third-party code was copied into this repository. No datasets were used; all scenario data is synthetic and defined in `backend/impossible/domain/scenarios.py`.

**AI Assistance:** Claude Code was used to assist with development and testing.

---

## 16. Relate capabilities, third-party tools and AI tools used (submission statement)

- **Relate:** embedded Python binding `relate-db` 1.3.0, file-backed `.rl` store, Cypher (pattern matching, aggregation, variable-length paths, `EXISTS {}` subqueries, list comprehensions, `MERGE`, `UNWIND`), uniqueness constraints and indexes, explicit transactions (`autocommit=False`, commit/rollback), read-only connections (`read_only=True`, used by `scripts/cypher.py`).
- **Third-party tools:** LangGraph, Google OR-Tools CP-SAT, FastAPI, Pydantic, Uvicorn, sse-starlette, React, Vite, Tailwind CSS, Cytoscape.js, Motion, Lucide, Vitest, Playwright, pytest, uv.
- **AI tools:** Claude Code was used to assist with development and testing. Optional runtime use of the Anthropic API in LLM-assisted mode (judge-supplied key).

Docs: [Architecture](docs/ARCHITECTURE.md) · [Graph schema](docs/GRAPH_SCHEMA.md) · [Agent protocol](docs/AGENT_PROTOCOL.md) · [Negotiation engine](docs/NEGOTIATION_ENGINE.md) · [Scenarios](docs/SCENARIOS.md) · [Why Relate](docs/WHY_RELATE.md) · [Evaluation](docs/EVALUATION.md) · [Demo script](docs/DEMO_SCRIPT.md) · [Devpost draft](docs/DEVPOST_SUBMISSION.md) · [Build status](docs/BUILD_STATUS.md) · [Rules check](docs/HACKATHON_RULES_CHECK.md) · [Submission checklist](docs/SUBMISSION_CHECKLIST.md)
