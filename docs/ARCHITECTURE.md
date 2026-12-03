# Architecture

```
 React command center (Vite, TS, Tailwind, Cytoscape)
   │  REST /api/v1/…            ▲ Server-Sent Events (/scenarios/{sid}/stream)
   ▼                            │
 FastAPI (api/app.py) ──────────┤  input validation (Pydantic), fixed query catalog, SSE fan-out
   │
 Simulation Controller (sim/controller.py)
   │  runs in background threads · pause/step/cancel gate · chaos · auto-replan on stale state
   ▼
 LangGraph workflow (negotiation/orchestrator.py)        InMemorySaver checkpoints (LangGraph-native)
   │  13 typed nodes, conditional loop, ≤ 6 rounds
   ├── Agents (agents/policies.py, optional agents/llm.py)
   ├── CP-SAT arbiter (solver/cpsat.py) + infeasibility analysis
   ├── Independent validator (solver/validator.py)
   ▼
 Graph repository (graph/repository.py) — all Cypher, parameterized
   ▼
 GraphWorker (graph/worker.py) — the ONE thread that owns the Relate connection
   ▼
 Relate embedded store: data/impossible.rl  (file-backed, WAL + snapshot, survives restarts)
```

## Key design decisions

| Decision | Why |
|---|---|
| **Single writer thread** for Relate | Relate connections are thread-affine (a cross-thread call raises `WrongThread`, which our test checks), and a file store admits one writer process. A queue of jobs on one thread makes transactions serialize naturally. |
| **Events in Relate, bus in memory** | Every event is a node with a per-scenario monotonic `seq` (incremented on the Scenario node in the same write). SSE only *notifies*. The stream sends the DB backlog first, then deduplicates by `seq`. Replay reads the same nodes. |
| **Validator separate from solver** | CP-SAT is the arbiter, not the authority. `validator.py` re-checks every candidate, and the commit transaction re-runs the Cypher conflict queries. Three independent layers. |
| **Options gate the solver** | The solver may only use decisions an agent has *offered*. Holds (agents insisting on proposals) and withheld grants are CP-SAT assumption literals, so an infeasible solve yields a blocking set that names the agents who must concede. |
| **Carry-over replanning** | After chaos, graph traversal finds impacted commitments. Everything else is carried over as held proposals, so the agreement changes only where it must. |
| **Optimistic concurrency** | Runs record the scenario version they negotiated against. Chaos bumps the version. A stale commit is refused and an auto-replan starts. |
| **Display pacing** | The UI's "Watchable" or "Cinematic" pacing inserts waits *between* workflow nodes; computation is unchanged. Benchmarks and tests use pace 0. |

## Replay and time travel (no future state)

- Replay reads the persisted Event nodes of a run. For a run caused by a disruption, it starts with that disruption's `CHAOS_INJECTED` and `IMPACT_ANALYSIS` events, linked by id from `RUN_STARTED.payload.cause_event`.
- At each cursor position the UI requests `GET /graph?run=&at_seq=`. The backend drops nodes created later, replays `status_log` to the status at that event, reopens conflicts resolved later, and undoes every `prop_log` change newer than the cursor. Resource values (lot quantities, truck service state, budget, deadlines, order status) are therefore shown as they were. Before the replanned run exists, the graph shows the previous agreement (the one the disruption hit), with its at-risk flags appearing only from the impact event onwards.
- Agent cards, story lines, resources, the lifecycle bar and the Decision tab are all derived from the events up to the cursor. The decision appears only once the replay reaches the commit. The integrity panel is explicitly labelled as *current* state.
- An older run chosen in the run selector is shown frozen at its last event, so later disruptions don't leak into it.
- Covered by `tests/test_replay_and_chaos.py` and the Playwright journey `chaos replay: starts at the disruption…`.

## LangGraph checkpointing, recovery and its limits

- LangGraph state is checkpointed with LangGraph's own `InMemorySaver` (we found no Relate-backed LangGraph checkpointer). **A negotiation therefore cannot resume mid-run after a process restart.**
- Everything that matters is in Relate as it happens: proposals, conflicts, offers, events, decisions. On startup `Controller` runs `repository.recover_interrupted_runs`. Any run still marked RUNNING is closed as `ABORTED / INTERRUPTED`, its open commitments become REJECTED, and a `RUN_INTERRUPTED` event explains it. Accepted agreements from earlier runs are untouched. Re-running is deterministic, so the same state reproduces the same result. Tested in `test_interrupted_runs_are_closed_on_restart`.
- Pause/step are in-process (`Gate` at node boundaries) and do not survive a restart.

## LangGraph workflow

```
initialize_scenario → load_graph_context → generate_independent_proposals → persist_proposals → detect_conflicts
   → validate_candidates → evaluate_global_feasibility ─┬─ accept / infeasible / unresolved → commit_final_state
                                                        ├─ improve (LEDGER objection) → generate_counteroffers
                                                        └─ retry → analyze_dependencies → select_negotiation_participants
                                                                 → generate_counteroffers → validate_candidates …
commit_final_state → generate_explanation → complete
```

State (`NegState`, a `TypedDict`) holds only JSON-able negotiation state: enabled options, active holds, rejected options, scope, round, route and outcome. Heavy objects (the World and the proposal plan) live in the per-run `RunContext`.

Termination is guaranteed. Every retry round either enables at least one new option, proves infeasibility (blocking set contains only hard constraints), detects a non-improving round (no agent made a new offer), or hits the round limit (6). Offers are never repeated (the graph history is checked).

## API (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health`, `/ready` | liveness; readiness + store path + graph size + LLM availability |
| GET | `/scenarios` | list scenarios with status/version/run count |
| POST | `/scenarios/{sid}/initialize`, `/reset` | (re)seed a scenario atomically (cancels a running negotiation) |
| GET | `/scenarios/{sid}/state` | scenario, World loaded from Relate, runs, active run, chaos presets, agents |
| GET | `/scenarios/{sid}/agents` | agent profiles + last action from events |
| POST | `/scenarios/{sid}/runs` | start a negotiation `{mode, pace, max_rounds}` |
| POST | `/scenarios/{sid}/control` | `pause` · `resume` · `step` (one LangGraph node) |
| GET | `/scenarios/{sid}/runs[/{key}]` | runs / run detail |
| GET | `/scenarios/{sid}/runs/{key}/events` | ordered persisted events (replay) |
| GET | `/scenarios/{sid}/runs/{key}/rounds` | negotiation rounds with offers and conflicts |
| GET | `/scenarios/{sid}/runs/{key}/proposals`, `/commitments`, `/conflicts` | graph state of a run |
| GET | `/scenarios/{sid}/runs/{key}/decision`, `/scenarios/{sid}/results` | decision + graph-first explanation (incl. before/after) |
| POST | `/scenarios/{sid}/runs/{key}/fulfill` | execute the current agreement: ACCEPTED → FULFILLED (409 if stale/not current/already executed) |
| GET | `/scenarios/{sid}/integrity` | live checks: ≤1 accepted agreement, no orphans, version freshness, 0 Cypher conflicts, validator vs current state |
| GET | `/scenarios/{sid}/graph?run=&at_seq=` | snapshot from Relate, optionally time-travelled to an event |
| GET | `/scenarios/{sid}/events?after=`, `/stream` | event history; SSE live stream |
| GET/POST | `/scenarios/{sid}/chaos/presets`, `/chaos` | disruptions (typed `kind`, validated target/amount) |
| GET/POST | `/queries`, `/queries/{qid}/run` | read-only Cypher catalog |
| GET | `/nodes/{id}` | node inspector |
| GET | `/scenarios/{sid}/compare`, `/evaluation` | live head-to-head; stored benchmark |

Run keys must match `run-\d+`. Chaos targets must match `[A-Za-z0-9-]+` and exist with the expected label. Amounts are bounded. There is no `eval`, no shell execution and no client-supplied Cypher.
