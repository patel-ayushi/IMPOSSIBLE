# Evaluation

Reproduce: `make bench` (= `cd backend && uv run python scripts/benchmark.py --repeats 3`). Raw output: [`benchmark_results.json`](benchmark_results.json).
Numbers below: generated 2026-11-29 10:42:44 on Darwin arm64 / Python 3.12.4, relate-db 1.3.0, 3 repeats (median timings). Every non-timing metric was identical across repeats in all 6 cases (`deterministic: true`), and identical to the first benchmark run on 2026-11-26 (re-run to verify rather than copied). Timings vary with machine load (this run was ~20-30% slower than the first).

## Setup (fair by construction)

Both systems get the same World, the **same round-0 proposals** from the same five agent policies, the same validator and the same 6-round budget.

- **IMPOSSIBLE:** the real LangGraph workflow against a throwaway in-memory Relate store: Cypher conflict detection, dependency-scoped participant selection, structured counter-offers, CP-SAT arbitration over offered options, validator, transactional commit.
- **Baseline (`evaluation/baseline.py`):** no shared graph and no global arbiter. The validator reports violations per resource to the owning agent, which repairs locally with a fixed rule (higher priority keeps the resource; the loser takes its next local alternative). It has the same levers: rerouting, delaying, buying, partials, window extensions, deferrals, contingency. It isn't sabotaged. It solves *The Last Truck*.

## Metrics

| Metric | Definition |
|---|---|
| Initial violations | hard-constraint violations in the naive merge of round-0 proposals (identical for both) |
| Invalid agreements blocked | candidate agreements the validator refused (IMPOSSIBLE: the naive merge + any rejected candidate; baseline: every round that still had violations) |
| Rounds | negotiation rounds used |
| Unfulfilled priority orders | critical/high orders not delivered in full |
| Spend / Objective | dollars; objective = spend + priority-weighted lateness penalty + priority-weighted lost value |
| Decision ms | wall time from start to verified decision (pace 0) |

## Results

| Case | System | Outcome | Rounds | Initial violations | Invalid agreements blocked | Unfulfilled priority | Spend | Objective | Decision ms |
|---|---|---|---|---|---|---|---|---|---|
| last-truck | IMPOSSIBLE | FEASIBLE | 2 | 3 | 1 | 0 | $1,840 | 1,840 | 143.8 |
| last-truck | Baseline | FEASIBLE | 2 | 3 | 2 | 0 | $1,840 | 1,890 | 0.3 |
| vanishing-inventory | IMPOSSIBLE | FEASIBLE | 2 | 2 | 1 | 0 | $1,415 | 1,415 | 126.6 |
| vanishing-inventory | Baseline | NO_VALID_AGREEMENT | 6 | 2 | 6 | - | - | - | 0.4 |
| impossible-deadline | IMPOSSIBLE | INFEASIBLE (proven) | 4 | 2 | 1 | - | - | - | 190.8 |
| impossible-deadline | Baseline | NO_VALID_AGREEMENT | 6 | 2 | 6 | - | - | - | 0.2 |
| impossible-deadline + Board authorizes +$600 budget | IMPOSSIBLE | FEASIBLE | 4 | 2 | 1 | 0 | $3,315 | 3,315 | 124.6 |
| impossible-deadline + Board authorizes +$600 budget | Baseline | NO_VALID_AGREEMENT | 6 | 2 | 6 | - | - | - | 0.2 |
| vanishing-inventory + North DC cold-room failure (-45 insulin) | IMPOSSIBLE | FEASIBLE | 4 | 8 | 1 | 0 | $2,795 | 4,895 | 235.3 |
| vanishing-inventory + North DC cold-room failure (-45 insulin) | Baseline | NO_VALID_AGREEMENT | 6 | 8 | 6 | - | - | - | 0.6 |
| last-truck + Budget cut -$300 | IMPOSSIBLE | FEASIBLE | 2 | 3 | 1 | 0 | $1,790 | 1,840 | 134.0 |
| last-truck + Budget cut -$300 | Baseline | FEASIBLE | 2 | 3 | 2 | 0 | $650 | 3,350 | 0.3 |

**Feasible-or-proven rate: IMPOSSIBLE 6/6, baseline 2/6.** Where both reach an agreement, IMPOSSIBLE's objective is lower (better) in both cases. In the budget-cut case the baseline "saves" money by deferring an order, which costs more in lost value.

### Where the baseline is better
- **Speed:** about 300-950x faster per decision in this run (IMPOSSIBLE ≈125-235 ms vs baseline ≈0.2-0.5 ms) (no database round-trips, no solver). At these scenario sizes both are far below human reaction time, but it is a real cost.
- **Impact discovery latency:** a full in-memory rescan is faster than a Cypher traversal at this scale (see below).

### Why the baseline fails on *The Vanishing Inventory*
NOVA buys the missing units from PharmaLink (South DC) while the reservation sits in North DC. ATLAS then reroutes from North, and the next round's purchase lands in South again. Without the dependency edges `TRANSPORT → RESERVE/PROCURE → location`, each local repair re-creates the other's violation until the round budget runs out. Its repair log is in `benchmark_results.json`.

## Ablation: what does dependency-scoped participant selection add?

Same IMPOSSIBLE system, but participants are taken from the solver's whole blocking set instead of the Relate blast radius (`graph_scoping=False`).

| Case | Participant selection | Outcome | Rounds | Offers | Agents negotiating | Objective |
|---|---|---|---|---|---|---|
| last-truck | graph-scoped | FEASIBLE | 2 | 11 | 5 | 1,840 |
| last-truck | unscoped | FEASIBLE | 2 | 11 | 5 | 1,840 |
| vanishing-inventory | graph-scoped | FEASIBLE | 2 | 11 | 4 | 1,415 |
| vanishing-inventory | unscoped | FEASIBLE | 3 | 19 | 5 | 1,415 |
| impossible-deadline | graph-scoped | INFEASIBLE | 4 | 14 | 5 | - |
| impossible-deadline | unscoped | INFEASIBLE | 3 | 14 | 5 | - |
| impossible-deadline + Board authorizes +$600 budget | graph-scoped | FEASIBLE | 4 | 14 | 5 | 3,315 |
| impossible-deadline + Board authorizes +$600 budget | unscoped | FEASIBLE | 2 | 12 | 5 | 3,315 |
| vanishing-inventory + North DC cold-room failure (-45 insulin) | graph-scoped | FEASIBLE | 4 | 28 | 5 | 4,895 |
| vanishing-inventory + North DC cold-room failure (-45 insulin) | unscoped | FEASIBLE | 4 | 28 | 5 | 4,895 |
| last-truck + Budget cut -$300 | graph-scoped | FEASIBLE | 2 | 13 | 5 | 1,840 |
| last-truck + Budget cut -$300 | unscoped | FEASIBLE | 2 | 13 | 5 | 1,840 |

Honest reading: graph scoping helps in **1/6** cases (Vanishing Inventory: 2 rounds / 11 offers / 4 agents instead of 3 / 19 / 5; LEDGER is not dragged in), **costs extra rounds in 2/6** (Impossible Deadline cases: the scoped search must first widen to LEDGER's contingency), and changes nothing in 3/6. Final outcomes and objectives are identical in all 6. Scoping makes negotiation more *local*, not more successful. The graph's decisive contributions are elsewhere: Cypher conflict detection, dependency-driven impact analysis and carry-over after disruptions, the in-transaction invariant, and the provenance used in every explanation. The full system is also the only one that converges where the graph-free baseline does not.

## Disruption: discovering affected commitments

| Disruption | Graph traversal (IMPOSSIBLE) | Baseline full rescan |
|---|---|---|
| last-truck: Reefer-01 breaks down | 8 affected (3 direct + 5 dependants), orders O3, O2, agents ATLAS, NOVA, PULSE, 1.8 ms | 16 examined, 3 violation(s), 0.06 ms, no dependency chain |
| vanishing-inventory: North DC cold-room failure (-45 insulin) | 6 affected (2 direct + 4 dependants), orders O3, O1, agents VAULT, PULSE, ATLAS, 1.47 ms | 18 examined, 1 violation(s), 0.06 ms, no dependency chain |

The in-memory rescan is faster at this size. The traversal's value is *what* it returns: the dependency chain that decides which commitments are carried over and which are renegotiated.

## Correctness evidence (automated)

See `docs/BUILD_STATUS.md` → Verification results for the current test counts. The backend suite includes 36 randomized perturbation cases (solver plan ⇒ validator passes; inventory never negative; capacity and budget respected), 18 irreducibility checks of infeasibility cores, exact budget-repair checks, rollback of stale and invalid commits, single-agreement integrity, FULFILLED lifecycle, restart recovery, event ordering, and API input validation.
