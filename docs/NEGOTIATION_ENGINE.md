# Negotiation engine & constraint solver

## Separation of concerns

| Layer | File | Role |
|---|---|---|
| Hard-constraint satisfaction | `solver/validator.py` | pure-Python referee; never searches; checks a concrete plan |
| Agent preferences | `agents/policies.py` | proposals, concession ranking, votes |
| Economic utility | `solver/cpsat.py` objective | spend + priority-weighted lateness penalties + priority-weighted lost value |
| Negotiation proposals | `solver/options.py`, `negotiation/orchestrator.py` | which decisions are *on the table* |
| Final arbitration | CP-SAT over offered options only → validator → transactional commit with Cypher invariant |

## Hard constraints (never relaxed without a modeled authorization or an explicit scenario update)

inventory per lot · supplier capacity · supplier lead time (delivered suppliers: departure ≥ lead; pickup suppliers: truck reaches the supplier after goods are ready, departure ≥ pickup end) · truck capacity · truck availability window · truck in service · truck exclusivity (CP-SAT `NoOverlap` over delivery and pickup intervals) · cold-chain compatibility · trucks only run routes from their home DC · stock must sit at the route's origin DC · one truck per order · delivered quantity fully sourced · delivery by `due` (or `due + max_ext` only if PULSE granted `ext`) · critical orders delivered in full (policy) · non-deferrable orders delivered · partials only above the customer-authorised minimum and only if offered · budget ceiling (+ contingency only if LEDGER granted `cont`).

## Soft objective (dollars, minimised)

```
spend (trip + route + pickup trips + purchases)
+ Σ_o  w(o) · penalty_per_hour(o) · late_minutes(o) / 60
+ Σ_o  w(o) · unit_value(o) · undelivered_units(o)          w: critical 3, high 2, normal 1
(+ a 1-unit/minute tie-breaker preferring earlier departures)
```

## CP-SAT model highlights

- Per order: `f` (fulfilled), `d` (qty), `dep`, `arr`, `late`, one Boolean per (truck, route) option with an optional fixed-size interval `[dep, dep + 2·minutes]`.
- Per lot/supplier: integer allocations `x`, `y`, usage Booleans, pickup intervals.
- **Negotiation gating via assumption literals:** every grant option not yet offered is disabled under `off:<option>`, and every active hold under `<hold-id>`. Every hard-constraint group (`deadline:O1`, `budget`, `inventory:L`, `truck_window:T`, …) is guarded by `hard:<group>`. On INFEASIBLE, `SufficientAssumptionsForInfeasibility()` returns a blocking set that mixes withheld options (→ who must concede) and hard groups (→ evidence).
- Deterministic: `num_workers=1`, fixed `random_seed`, `max_deterministic_time` budget (verified identical across repeats, see EVALUATION).

## Round protocol

```
round 0   agents propose independently → Relate → Cypher conflicts → validator blocks the naive merge
probe     solve with all holds active and only proposed options → INFEASIBLE + blocking set
loop:
  analyze_dependencies    blast radius of open conflicts (Cypher *1..4 traversal) → scope (orders, resources, agents)
  select_participants     owners of withheld options in the blocking set ∩ scope (widen if empty, and say so)
  generate_counteroffers  each participant offers ≤ 2 new options by its own preference (or LLM choice);
                          validator screens each; rejected ones are forbidden for the rest of the run
  validate_candidates     CP-SAT over offered options → candidate → independent validator
  evaluate                feasible → votes → (LEDGER objection once if a ≥3% better objective is reachable) → accept
                          blocking set has no negotiable options → INFEASIBLE (proven)
                          no new offer last round → non-improving → final analysis
                          round limit (6) → UNRESOLVED (nothing committed; reports that a feasible plan exists, if one does)
commit    one Relate transaction: version check → accept/reject/new versions → Cypher invariant (0 rows) → Decision
```

## Infeasibility analysis (`solver/infeasibility.py`)

1. Solve the **full** action space (every option any agent could offer) with hard groups as assumptions.
2. Shrink the sufficient set with a **deletion filter**: drop a group if the rest is still infeasible. The result is *irreducible with respect to modeled constraint groups*: removing any member makes it feasible. This is checked by randomized tests (`test_infeasible_results_are_irreducible_and_honest`). We do not claim minimum cardinality.
3. **Repairs:** solve with each single group relaxed and quantify what it needs (minimum budget via a spend-minimising objective, earliest acceptable arrival, stock needed), plus "restore truck X" when a truck is out of service. The UI turns these into recorded chaos events ("Apply & renegotiate"). Example (Impossible Deadline): blocking = {budget, critical:O1, deadline:O1, inventory:L-PLS-1, lead_time:S-PLASMANET}; repairs: budget ≥ $3,315 (tested exact: $3,314 is infeasible), or O1 accepts 11:00.

## Disruptions (chaos)

`repository.apply_chaos` mutates the authoritative node and bumps `Scenario.version` in one transaction, recording a `CHAOS_INJECTED` event with `EVENT_AFFECTS`. Then:

1. `IMPACT_FROM_NODE` traversal returns the accepted commitments that allocate the node or are `FOR_ORDER` it, plus their transitive dependants.
2. The accepted plan is re-validated against the new state (newly invalid assumptions).
3. A new run starts with **carry-over**: unaffected accepted commitments are re-proposed as holds; agents re-plan only the impacted ones.
4. The new decision `DECISION_REVISES` the old one, and old commitments become SUPERSEDED.

If the disruption lands while a negotiation is running, that run's commit is refused (stale version) and an automatic replan starts (tested).
