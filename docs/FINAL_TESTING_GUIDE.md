# Final testing guide (macOS)

A step-by-step runbook to start IMPOSSIBLE on a Mac, test every feature by hand, run the automated suites, and prepare the 2-minute demo. Every expected result below was observed on 2026-11-29 on the code in this repository (see the PASS/FAIL checklist at the end).

---

## 1. Required software

| Tool | Version used | Check | Install |
|---|---|---|---|
| macOS | 15 / 26 (Apple Silicon) | — | — |
| uv (Python manager) | any recent | `uv --version` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Python | 3.12 (uv installs it) | `cd backend && uv run python --version` | automatic |
| Node.js + npm | 20 or newer | `node --version` | `brew install node` |
| Chromium for E2E | installed by Playwright | — | `make e2e` installs it |

No database server is needed: Relate (`relate-db`) is embedded and stores everything in one file, `data/impossible.rl`.

## 2. Environment variables (all optional)

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Enables the optional **LLM-assisted** mode. Leave unset for the free, deterministic policy mode. |
| `IMPOSSIBLE_LLM_MODEL` | `claude-opus-5-5` | Model for LLM-assisted mode |
| `IMPOSSIBLE_LLM_MAX_CALLS` | `40` | Cap on LLM calls per negotiation run |
| `IMPOSSIBLE_DB` | `data/impossible.rl` | Location of the Relate store |
| `IMPOSSIBLE_API` | `http://127.0.0.1:8787` | Where the Vite dev server proxies `/api` |

See `.env.example`. Never commit a real key (`.env` is git-ignored).

## 3. Start without a paid Anthropic key (default)

Nothing to configure. The default mode is **Policy-driven**: five deterministic agent policies negotiate from the graph state. No LLM is called, and the UI says so ("policy-driven run · no LLM calls"). In the mode selector, **LLM-assisted** stays disabled and reads "(no API key)".

## 4. Exact start commands

From the project folder (the one containing `Makefile`):

```bash
make setup
```

```bash
make dev
```

`make dev` starts the backend on port **8787** and the frontend on port **5173**. Wait for `Backend ready on http://127.0.0.1:8787`, then open:

**http://localhost:5173**

Alternatives (two terminals):

```bash
make backend
```

```bash
make frontend
```

Production-style (one server, after `make build`): **http://127.0.0.1:8787** serves the built UI and the API. API docs (OpenAPI): http://127.0.0.1:8787/docs

## 5. Stop and restart safely

- Stop: press `Ctrl+C` in the terminal running `make dev` (this stops both servers).
- Check that nothing still holds the store:

```bash
lsof -nP -iTCP:8787 -sTCP:LISTEN
```

- Relate admits **one writer process per store**. Stop the server before running anything else that opens `data/impossible.rl` for writing (`make demo`). `scripts/cypher.py` is read-only and works either way: it queries a point-in-time copy while the server holds the lock.
- Restart: `make dev` again. Everything persists: runs, events, agreements, fulfilled plans. On startup, any run that was mid-negotiation is closed as `INTERRUPTED` (its open commitments are rejected; accepted agreements are untouched).
- Clean slate for one scenario: the **Reset scenario** button (re-seeds that scenario; event numbers and run numbers keep increasing).
- Clean slate for everything: stop the server, then delete `data/impossible.rl` and its companion files yourself if you really want to (this permanently erases all recorded runs). `make dev` re-seeds on start.

## 6. Test the three scenarios

Use **pacing = Watchable** to follow along, or **Instant** for speed. Leave mode on **Policy-driven**.

### 6.1 The Last Truck (Medium)
1. Select **The Last Truck · Medium** → **Reset scenario** → **UNLEASH THE AGENTS**.
2. Expected while running: the story panel (right) explains each recorded event in plain language. Examples: "ATLAS and NOVA booked the same truck for overlapping times." and "LEDGER approved each request on its own, but together they exceed the budget ($1,780 vs $1,700)." The graph shows red conflict edges and octagons, and the agent cards show *conflicted / negotiating*.
3. Expected result: **Verified agreement: plan covers 3 of 3 orders, spend $1,840 of $2,100 permitted, 2 negotiation round(s)**. The lifecycle shows `Proposed ✓ → Verified ✓ → Accepted (current) → Executing → Fulfilled`, and the note says orders are **scheduled, not delivered**.
4. **Resources** tab: the truck timeline (overlaps in red while proposals conflict), stock meters, and the budget card **Base $1,700 + Contingency $400 = Max permitted $2,100** with "uses $140 of the released contingency".

### 6.2 The Vanishing Inventory (Hard)
1. Select it → **Reset scenario** → **UNLEASH**.
2. Expected: **plan covers 4 of 4 orders, spend $1,415 of $2,200 permitted, 2 negotiation round(s)**.

### 6.3 The Impossible Deadline (Expert)
1. Select it → **Reset scenario** → **UNLEASH**.
2. Expected: **Proven infeasible**, naming three blocking constraints: budget ceiling $2,600 (+$300 contingency), critical order O1 in full, and the 10:00 deadline / PlasmaNet ready time. Agent cards show *no agreement*, and the lifecycle shows "stopped: proven infeasible (nothing accepted)". Nothing is committed.
3. **Decision** tab → "Change one assumption and retry": three repairs computed by the solver. Click **Apply & renegotiate** on "budget of at least $3,315 (+$415)".
4. Expected: a new run reaches **plan covers 2 of 2 orders, spend $3,315 of $3,315 permitted**.

### 6.4 All five agents
In every run, the story shows a proposal from **ATLAS, NOVA, VAULT, PULSE** and LEDGER's review of the costed requests, then counter-offers, and finally one vote per agent. The agent cards (left) show each agent's status, its counter-offers per round, and its vote.

## 7. Test the Chaos Engine

1. On *The Vanishing Inventory* with a verified agreement, open **Chaos Engine** → click **North DC cold-room failure (-45 insulin)**.
2. Expected immediately (Impact analysis card):
   - `cold-room failure: … qty now 25 · qty 70 → 25`
   - `Graph traversal from L-INS-N: 2 direct and 4 dependent commitments affected; 1 accepted assumption(s) now invalid`
   - "agents who must revisit promises: **VAULT, PULSE, ATLAS**", plus the flagged commitment keys
3. Expected afterwards: a new run starts automatically (`disruption: …`). It carries over everything that wasn't affected and reaches **plan covers 4 of 4 orders, spend $2,795 of $2,800 permitted, 4 negotiation round(s)** (O3 becomes an authorized partial).
4. **Decision** tab → section **9 · Disruption: old agreement vs new agreement**: an order-by-order table (old run → new run) and **Agents that had to change their promises**, e.g. ATLAS (truck changes), VAULT (O3 ships 25 of 40, reservations reallocated), NOVA (purchases), LEDGER (spend $1,415 → $2,795).
5. Graph: the **disruption** lens shows only at-risk commitments (dashed orange, ⚠) and their dependency chain.
6. Try a custom disruption (Custom disruption → type, target, amount → **Inject**). Results depend on the new constraints. For example, removing Reefer-01 in *The Last Truck* yields a different agreement, and stacking enough disruptions yields a proven infeasibility.

## 8. Verify real Relate graph queries

- In the app: **Graph Evidence** tab → choose a query (e.g. *Conflict evidence*, *Dependency blast radius*) → **Run**. The Cypher text is shown, and the rows come from Relate.
- Click any graph node → the inspector shows its properties and every incoming and outgoing relationship. Hover a relationship to see its type and properties; click it to pin the details.
- From the shell (read-only):

```bash
cd backend && uv run python scripts/cypher.py "MATCH (c:Commitment) WHERE c.status IN ['ACCEPTED','FULFILLED'] RETURN c.sid AS sid, c.run AS run, c.status AS status, count(*) AS n ORDER BY sid"
```

Expected: at most one run per scenario holds ACCEPTED/FULFILLED commitments.

```bash
cd backend && uv run python scripts/cypher.py "MATCH (l:InventoryLot {id: 'vanishing-inventory/L-INS-N'}) RETURN l.qty AS qty_now, l.prop_log AS history"
```

Expected after the cold-room failure: `25 | ["<seq>|qty|70"]`. This is the property history that replay uses to show the value *before* the disruption.

## 9. Test Replay

1. After the cold-room failure replan, keep that run selected and click **Replay**. Then press pause (⏸) in the replay bar under the graph.
2. Press **Previous key moment** (⏮) until the caption reads `Disruption: North DC cold-room failure … qty 70 → 25`. The graph header says "replay · run-N as it stood at event #… (the agreement the disruption hit)". The graph is the previous agreement with the lot still at 70, and nothing is at risk yet.
3. Press **Next event** (›): the caption reads "Relate traced the disruption … 7 commitment(s) of the current agreement were flagged at risk", and the header chip shows **7 at risk**.
4. Keep stepping, or press play. Conflicts appear and resolve, offers arrive, and the agent cards, resources, story lines (current line ringed) and lifecycle all follow the cursor. The Decision tab stays empty ("Replay has not reached the decision yet") until the replay reaches the commit. No future state is shown at any point.
5. Coloured ticks above the slider are key moments (disruption, impact, conflicts, blocked, objection, agreement, executed). Click a tick to jump to it. Speeds: 0.5×–4×. Press **✕** to exit.

## 10. Test Execute Plan

1. On a scenario whose latest run is a verified agreement, open **Decision** → **Execute plan**.
2. What happens (a real state transition, one Relate transaction): re-validation against current state → Cypher conflict check over ACCEPTED commitments → ACCEPTED → **FULFILLED** for every commitment → orders marked DELIVERED → scenario closed (FULFILLED).
3. Expected: the badge **executed · FULFILLED**, lifecycle all ✓, agent cards *executed*, and the story line "The plan was executed: 16 commitments moved from ACCEPTED to FULFILLED and 3 order(s) were marked delivered" (The Last Truck). The graph header shows "0 accepted · 16 fulfilled". **UNLEASH** and the Chaos Engine are disabled until **Reset scenario**.
4. Refused cases (HTTP 409, shown as an error banner): executing twice, executing an older run, or executing after a disruption changed the state.

## 11. Judge tour, scenario switching, refresh, restart

- **Judge tour** (top bar): a 7-step panel. Every number comes from the current scenario and its recorded events, and it can be closed at any time. Its buttons switch tabs, highlight a conflict's reach, or start the replay.
- **Scenario switching**: switch quickly between missions. Each mission shows only its own runs, events and graph. This was verified by checking that no request mixes scenario ids and that no request returns 404.
- **Page refresh**: reload the browser. The same run, decision and graph load from the backend.
- **Backend restart**: stop with `Ctrl+C`, run `make dev` again, reload. Integrity results and agreements are identical (verified 2026-11-29 by diffing `/integrity` for all three scenarios before and after a restart).

## 12. Automated tests

```bash
make test
```
Backend pytest + frontend type-check + vitest unit tests.

```bash
make e2e
```
Playwright journeys in Chromium on an isolated stack (ports 8788/5174, temporary Relate store; does not touch `data/impossible.rl`).

```bash
make build
```
Production frontend build.

```bash
make bench
```
Graph-coordinated vs graph-free baseline (in-memory store; safe while the server runs). Writes `docs/benchmark_results.json`.

```bash
make demo
```
Headless run of all scenarios + chaos, exporting JSON snapshots. **Stop the server first** (single writer).

## 13. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `storage locked` / `database is locked` | Another process holds `data/impossible.rl`. Stop the server (`Ctrl+C`), check `lsof -nP -iTCP:8787 -sTCP:LISTEN`, retry. |
| Port 8787 or 5173 already in use | Find the process: `lsof -nP -iTCP:8787 -sTCP:LISTEN`. Stop it, or start with `API_PORT=8790 ./scripts/dev.sh`. |
| UI shows "offline" chip | The SSE stream is not connected. Check that the backend is running; reload the page. |
| UNLEASH disabled | A run is in progress, or the scenario's plan was executed (FULFILLED). Press **Reset scenario**. |
| LLM-assisted disabled | No `ANTHROPIC_API_KEY` in the backend's environment. Policy mode needs no key. |
| Blank graph after switching lens | The lens has nothing to show for this moment (e.g. *disruption* before any disruption). Click **full graph**. |
| Playwright cannot start | Run `cd frontend && npx playwright install chromium`; make sure ports 8788/5174 are free. |

## 14. Prepare and record the 2-minute demo

1. `make dev`. Browser window 1600×1000 or larger, dark OS theme, notifications off, other tabs closed.
2. **Reset scenario** on all three missions; pacing **Watchable**; mode **Policy-driven**.
3. Follow `docs/DEMO_SCRIPT.md`:
   - Last Truck: unleash → conflicts → story → verified agreement → **Execute plan**
   - Vanishing Inventory: cold-room failure → impact → old vs new
   - Replay from the disruption (pause, ⏮, ›)
   - Impossible Deadline: proven infeasible → **Apply & renegotiate**
   - Why Relate comparison
4. Use **Replay** for clean re-takes: it reproduces the recorded events exactly.
5. Don't show or mention LLM mode unless a live key test was approved and recorded (the rules ask that key-dependent features be shown working).

---

## PASS/FAIL checklist (actual results, 2026-11-29)

Filled in from runs executed in this session. "Manual" means verified by driving the real app in a browser; "Automated" names the test.

| Area | Result | Evidence |
|---|---|---|
| The Last Truck end to end | **PASS** | Manual (UI): verified agreement, plan covers 3 of 3, $1,840 of $2,100 · Automated: E2E journey 1, `test_complete_scenario_execution[last-truck]` |
| The Vanishing Inventory end to end | **PASS** | Manual: 4 of 4, $1,415 of $2,200 · Automated: `test_complete_scenario_execution[vanishing-inventory]` |
| The Impossible Deadline (infeasible → repair) | **PASS** | Manual: proven infeasible with 3 blocking constraints, +$415 repair → 2 of 2, $3,315 · Automated: E2E "expert mission", `test_infeasible_then_authorized_change_becomes_feasible` |
| All five agents propose, negotiate, vote | **PASS** | Manual: story shows proposals/offers/votes from ATLAS, NOVA, VAULT, LEDGER, PULSE · Automated: `test_agents_*`, benchmark "agents negotiating: 5" |
| Agents react to changed inventory, trucks, budget limits, deadlines | **PASS** | `test_agents_respond_to_changed_conditions`, `test_agents_respond_to_deadline_and_budget_changes` |
| Graph queries (Cypher conflict detection, traversal, catalog) | **PASS** | Manual: Graph Evidence tab, `scripts/cypher.py` against the stopped store · Automated: `test_graph.py`, catalog queries executed in `test_disruption_triggers_graph_impact_and_different_valid_plan` |
| Solver correctness / validator approves only feasible plans | **PASS** | `test_constraints.py` (36 randomized solver-vs-validator cases, irreducibility) |
| Bounded negotiation (no infinite loop), no repeated offers | **PASS** | `test_negotiation_rounds_are_bounded`, `test_offers_are_never_repeated` |
| Budget compliance (base + contingency) | **PASS** | Manual: budget card $1,700 + $400 = $2,100 · Automated: `test_headline_says_covered_not_delivered_and_states_the_budget_cap`, budget-meter unit tests |
| At most one accepted agreement; no conflicting accepted commitments | **PASS** | Live integrity check (all scenarios ok before/after restart) · `test_only_one_accepted_agreement_per_scenario`, in-transaction invariant tests |
| Commitment lifecycle incl. Execute plan (ACCEPTED → FULFILLED) | **PASS** | Manual: 16 commitments FULFILLED, lifecycle bar all ✓ · Automated: `test_lifecycle.py`, E2E "execute the verified plan" |
| Chaos Engine: record, traverse, flag, replan, old vs new | **PASS** | Manual: cold-room failure → 2 direct + 4 dependent, 7 flagged, VAULT/PULSE/ATLAS, new plan $2,795 · Automated: `test_disruption_flags_affected_commitments_and_explains_old_vs_new`, E2E "every disruption kind", E2E "chaos replay" |
| Replay never shows future state | **PASS** | Manual: replay starts at disruption with lot at 70 and 0 at risk, next event 7 at risk, decision hidden until commit · Automated: `test_time_travel_restores_resource_values_before_a_disruption`, `test_replay_before_execution_does_not_show_orders_delivered`, E2E "chaos replay" |
| Scenario switching never mixes scenarios | **PASS** (after fix) | Bug found this session (one render used the previous scenario's run key → 404 decision request); fixed by tagging loaded data with its scenario. Manual: rapid switching, 0 wrong requests · Automated: E2E "judge tour … scenario switching" |
| Reset | **PASS** | Manual on all three scenarios · Automated: E2E journeys, `test_version_keeps_increasing_across_resets` |
| Page refresh | **PASS** | Manual: reload shows the same runs, decision and graph; no 4xx requests on a fresh load |
| Backend restart / persistence | **PASS** | Manual: stopped server, read store with read-only Cypher, restarted; `/integrity` for all three scenarios identical before/after · Automated: `test_events_are_ordered_and_restart_safe`, `test_interrupted_runs_are_closed_on_restart` |
| Graph-free baseline comparison | **PASS** | `make bench` re-run twice (3 repeats each, the second after all fixes): every non-timing number identical to the results from before this session (IMPOSSIBLE 6/6, baseline 2/6) |
| Backend test suite | **PASS** | `uv run pytest`: 111 passed |
| Frontend type-check + unit tests | **PASS** | `npx tsc -b` clean; `vitest`: 23 passed |
| Browser E2E (Playwright, Chromium) | **PASS** | `npx playwright test e2e/journey.spec.ts`: 8 passed (full journey, expert infeasible→repair, why-relate, execute plan, every disruption kind, chaos replay, judge tour + scenario isolation, pause/step/resume) |
| Pause / Step / Resume | **PASS** | Automated E2E: no progress while paused, one step advances one node, resume completes |
| Independent code review (subagent) | **PASS** | 10 findings, all fixed with regression tests (see BUILD_STATUS) |
| Frontend production build | **PASS** | `npm run build` OK (≈940 kB JS, ≈298 kB gzip) |
| Responsive (375 px) | **PASS** | Manual: no page-level horizontal scroll; graph header wraps |
| LLM-assisted mode against the live API | **NOT RUN** | No API key used (needs your approval for paid usage). Covered by mocked tests only. |
