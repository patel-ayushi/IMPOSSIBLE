# Scenarios

All data is synthetic and defined in `backend/impossible/domain/scenarios.py`, as inputs only. Outcomes below were measured by `make demo` / `make bench` and are asserted by the test suite. Shift starts 06:00. Times are clock times.

## 1. The Last Truck (Medium) — `last-truck`

Cold-chain hub (Metro Cold Hub): vaccine order O1 (critical, 40 u, due 10:00), FreshMart O2 (high, 60 u, due 11:00, +2 h authorisable), Harbor Cafe O3 (normal, 30 u, due 10:30, +3 h, partial ≥ 15, deferrable). Frozen stock 70 vs demand 90. Reefer-01 (80 u), Reefer-02 (45 u, maintenance until 08:00), DryVan-07 (not refrigerated). PolarFoods is cheap but needs a reefer pickup; ArcticExpress delivers but is expensive. Budget $1,700 + $400 contingency.

- **Round 0 conflicts (Cypher, cross-checked by the validator):** Reefer-01 double-booked (NOVA pickup 08:00–10:00 vs ATLAS O3 trip), O3 departs before PolarFoods stock is ready, funded spend $1,780 > $1,700.
- **Measured outcome:** FEASIBLE in 2 rounds + one LEDGER improvement round. The verified plan covers all 3 orders on time (they are marked delivered only when the plan is executed); spend $1,840 (contingency used); objective 1,840 (= global optimum).
- **Disruptions:** *Reefer-01 breaks down* → graph finds 3 direct + 5 dependent commitments → **proven INFEASIBLE** (Reefer-02's 45 u can't carry FreshMart's 60 u) with repair "restore Reefer-01". *Budget cut −$300* → FEASIBLE, spend $1,790.

## 2. The Vanishing Inventory (Hard) — `vanishing-inventory`

Two DCs. Insulin North 70 / South 40 vs demand 105 across City General (critical 50), Lakeside (high 30, partial ≥ 20), Westside (normal 25, partial ≥ 10, deferrable), plus a dry-goods order for Metro Clinics. Trucks run only from their home DC. BioCold delivers to North; PharmaLink (cheaper) needs a South reefer pickup.

- **Round 0 conflicts:** Westside short 5 units (fragmented stock), and its stock is in North while ATLAS routed it from South.
- **Measured outcome:** FEASIBLE, 2 rounds, spend $1,415, all on time.
- **Disruption: North DC cold-room failure (−45 insulin)** → traversal from `L-INS-N` finds 2 direct reservations + 4 dependants (O1, O3); re-validation shows L-INS-N oversubscribed (70 reserved / 25). The replan carries over the unaffected commitments and negotiates 4 rounds. The first verified candidate defers Westside; LEDGER objects (objective 9,475 vs ~4,895 reachable); VAULT offers a customer-authorised partial → final FEASIBLE: all 4 served (O3 partial), BioCold top-up for City General, contingency $595 drawn, spend $2,795.

## 3. The Impossible Deadline (Expert) — `impossible-deadline`

Trauma centre O1 needs 75 plasma units by 10:00 (critical, no extension). Stock 60. HemaSource Express is fast ($95/u, ready 08:00); PlasmaNet is cheap ($35/u) but ready 09:30. Northside Clinic O2 (high, 30 u, non-deferrable). Reefer Alpha 80 u, Reefer Beta 40 u. Budget $2,600 + $300.

- **Measured outcome:** after 4 rounds (ATLAS's Reefer-Beta offers rejected by the validator for capacity), the blocking set contains only hard constraints → **INFEASIBLE, proven**. Irreducible blocking set: budget, critical:O1, deadline:O1, inventory:L-PLS-1, lead_time:S-PLASMANET.
- **Repairs (computed):** budget ≥ $3,315 · trauma centre accepts 11:00 · more stock.
- **Change one assumption:** *Board authorises +$600* → FEASIBLE at $3,315 (4 rounds). *Trauma centre accepts 11:00* and *emergency restock +20* are also presets.

## Reproducibility

Agent policies, CP-SAT (single worker, fixed seed, deterministic time budget) and ids are deterministic. `scripts/benchmark.py` runs each case 3× and records `deterministic: true` when every non-timing metric is identical. All 6 cases are deterministic.
