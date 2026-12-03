# Agent & commitment protocol

## The five agents

| Agent | Role | Objective | Bounded view (also `MANAGES` edges) | Round-0 policy (deterministic) | Concession preference (cheapest for itself first) |
|---|---|---|---|---|---|
| **ATLAS** | Logistics | min lateness, then transport cost | trucks, routes, order qty/due/cold-chain | per order by (priority, due): least-late, then cheapest compatible truck and route at its earliest free slot. **Assumes stock is on the dock** (it can't see lead times) | release departure holds (lowest-priority orders first) → alternate trucks and routes by estimated lateness and cost |
| **NOVA** | Procurement | material availability at acceptable cost | suppliers, per-product stock and demand totals | buys the forecast shortfall (demand − stock) from the **cheapest** capable supplier; for pickup suppliers, books the **largest** compatible truck (consolidated pickup) at the earliest ready slot; attributes purchases to the lowest-priority orders | release pickup/purchase holds → alternate pickup trucks (by trip cost) → alternate suppliers (by unit cost) |
| **VAULT** | Warehouse | serve high-priority orders without exceeding stock | lots, order demand | priority allocation; best-fit single lot; never over-reserves its own stock | release reservation holds → reallocation from other lots → customer-authorised partials |
| **LEDGER** | Finance | maximise feasible business value within budget | budget | reads every costed commitment the others wrote **into Relate** and approves each one against its per-request limit (each request looks reasonable on its own) | release the pre-authorised contingency reserve; raises **objections** when a materially better agreement is reachable |
| **PULSE** | Delivery | preserve the most valuable service commitments | orders, windows, penalties | promises every customer full quantity by the contractual time | customer-authorised window extensions (lowest priority first) → deferral of contractually deferrable orders |

Every round-0 policy is locally reasonable. The *combination* is what breaks: ATLAS and NOVA both book Reefer-01, ATLAS schedules departures before NOVA's stock is ready, and LEDGER's individually approved requests exceed the ceiling. Nothing is scripted per scenario. Change the numbers and the conflicts change.

## Commitment kinds

| Kind | Owner | Allocates | Depends on |
|---|---|---|---|
| PROMISE | PULSE | DeliveryWindow (qty, deliver_by) | TRANSPORT of the same order |
| TRANSPORT | ATLAS | Truck interval [depart, depart + 2·route] (qty) | RESERVE / PROCURE of the same order; FUND |
| RESERVE | VAULT | InventoryLot (qty) | — |
| PROCURE | NOVA | Supplier (qty) | PICKUP of that supplier (if any); FUND |
| PICKUP | NOVA | Truck interval | FUND |
| FUND | LEDGER | Budget (amount) | — |

Dependencies are derived **in Cypher** (`repository.link_commitments`), not in Python.

## Lifecycle

```
DRAFT ─► PROPOSED ─► CONFLICTED ─► NEGOTIATING ─► ACCEPTED ─► FULFILLED
                  └──────────────┴──────────────► REJECTED       └► SUPERSEDED (after a disruption replan)
```

- Conflicting *proposals* are allowed. Conflicting *accepted* allocations are not: the commit transaction re-runs every conflict query over ACCEPTED commitments and rolls back on any hit (`InvariantViolation`, tested).
- The accepted plan is written as new commitment versions (`version+1`, `COMMITMENT_SUPERSEDES` → proposal) wherever it differs from what was proposed. Identical proposals simply transition to ACCEPTED.
- After a disruption, the graph impact traversal flags the affected ACCEPTED commitments **at risk** (`at_risk_log`, not a status change) and names their owners as the agents who must revisit their promises.
- A disruption never edits accepted commitments in place. The next run's commit marks them SUPERSEDED (every other run's ACCEPTED commitments are superseded, so at most one agreement is ever ACCEPTED per scenario; `GET …/integrity` verifies this live).
- **Execution:** `POST …/runs/{key}/fulfill` moves the current agreement's commitments ACCEPTED → FULFILLED in one transaction, after re-validation (refused if a disruption happened since the agreement, if the run is not the current agreement, or if anything conflicts).

## Counter-offers (structured, typed)

An offer is an **action-space option id** (see `solver/options.py`):

| Option | Owner | Meaning |
|---|---|---|
| `fix:O` · `fixres:O:L` · `fixsup:O:S` · `fixpick:S` | ATLAS / VAULT / NOVA | *hold*: "I insist on my proposal". Conceding = allowing re-planning |
| `tr:O:T:R` | ATLAS | ship order O on truck T via route R |
| `lot:O:L` · `partial:O` | VAULT | source from lot L · ship a customer-authorised partial |
| `sup:O:S` · `pick:S:T` | NOVA | buy from supplier S · collect with truck T |
| `ext:O` · `defer:O` | PULSE | use the authorised window extension · defer a deferrable order |
| `cont` | LEDGER | release the pre-authorised contingency |

Each offer is persisted as a `CounterOffer` node (`AGENT_MADE_OFFER`, `OFFER_REVISES_COMMITMENT`, `OFFER_USES_RESOURCE`) and screened by `negotiation/engine.screen_option`. For example: "Reefer Beta holds 40 units; O1 needs at least 75" → REJECTED, and the rejection is recorded in the graph. Rejected options become permanently forbidden in the solver for that run. Offers are never repeated (graph history lookup).

**Votes and objections.** After the solver proposes a verified candidate, every agent votes (ACCEPT / ACCEPT_WITH_RESERVATIONS, with reasons computed from the plan). LEDGER may object once per run when a full-space arbitration shows a ≥3% better objective. The agents owning the needed options then concede them. Votes cannot override hard constraints; those are enforced by the solver, validator and commit transaction.

## Explainability: the ten questions

The Decision tab and `GET …/decision` answer, from Relate queries and solver evidence (`negotiation/explain.py`):
1. what made the proposals incompatible, 2. which nodes and relationships revealed it, 3. which resources were oversubscribed, 4. which commitments depended on them (variable-length traversal), 5. which alternatives were considered (every CounterOffer with status), 6. why the selected plan is feasible (per-resource utilisation from ACCEPTED allocations + 0-row invariant + validator), 7. which agents conceded what (offers linked by `DECISION_ACCEPTS_OFFER`), 8. cost of the recovery (spend, penalties, lost value, global optimum, price of negotiation), 9. what changed after a disruption (plan diff vs. the previous decision, impacted commitments), 10. what happens without graph coordination (naive merge violations + baseline result).

The optional LLM summary is labelled "LLM summary of graph evidence" and is generated only from that JSON.
