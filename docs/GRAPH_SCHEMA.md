# Graph schema (Relate)

All nodes carry `id` (globally unique, `"{sid}/{key}"`), `sid` (scenario) and `key`. Run-scoped nodes also carry `run`. `created_seq` / `status_log` (`"seq:STATUS"` strings) enable time-travel snapshots. Two more list properties make replay exact: `prop_log` (`"seq|property|json(old value)"`, appended by every disruption and by execution on the node it changes, so a snapshot at an earlier event restores the earlier value) and `at_risk_log` on commitments (`"seq|reason"`, appended by the impact analysis after a disruption; the commitment stays ACCEPTED, no lifecycle transition, until the replan supersedes it). Snapshots strip both logs and expose derived `at_risk` / `at_risk_reason` instead. Uniqueness constraints exist on `id` for every label, plus indexes on `run` and `sid`.

## Nodes

| Label(s) | Key properties | Created by |
|---|---|---|
| `Scenario` | name, difficulty, objective, briefing[], **version**, **event_seq**, run_count, status | seed |
| `Agent` | code (ATLAS/NOVA/VAULT/LEDGER/PULSE), role, objective, color | seed |
| `Product` | name, cold | seed |
| `Warehouse` | name | seed |
| `Resource:InventoryLot` | product, warehouse, qty, initial_qty | seed / chaos |
| `Resource:Supplier` | product, max_qty, unit_cost, lead, pickup_minutes (0 = delivers), warehouse | seed / chaos |
| `Resource:Truck` | capacity, refrigerated, avail_from, avail_to, trip_cost, home, **active** | seed / chaos |
| `Resource:Budget` | ceiling, contingency, approval_limit | seed / chaos |
| `Resource:DeliveryWindow` | order, due, latest | seed / chaos |
| `CustomerOrder` | customer, product, qty, priority, due, max_ext, min_qty (-1 = none), unit_value, penalty_per_hour, deferrable | seed / chaos |
| `Route` | origin, order, minutes, cost, label | seed |
| `Constraint` | group (e.g. `deadline:O1`), kind, hard, description | seed |
| `NegotiationRun` | n, mode, trigger, parent, status, outcome, scenario_version, rounds, duration_ms, timings | controller |
| `NegotiationRound` | n, phase | orchestrator |
| `Proposal` | agent, round, size | orchestrator |
| `Commitment` | kind (PROMISE/TRANSPORT/RESERVE/PROCURE/PICKUP/FUND), agent, order, truck, route, lot, supplier, qty, start, end, arrive, ready_at, deliver_by, ext_authorized, cost, **status**, **version**, status_log, conditions, evidence | agents / commit |
| `CounterOffer` | agent, option (action-space id), kind, hold, description, status (VALIDATED/REJECTED/USED/UNUSED/INSUFFICIENT), reason, rationale, source (policy/llm) | orchestrator |
| `Conflict` | kind, constraint, detail, claimed, available, status (OPEN/RESOLVED), detected_seq, resolved_seq | detect_conflicts |
| `Decision` | outcome (FEASIBLE/INFEASIBLE/UNRESOLVED), objective, spend, contingency, payload (JSON), explanation (JSON) | commit |
| `Event` | seq, type, agent, summary, payload (JSON), ts | everything |

## Relationships

| Type | From → To | Meaning |
|---|---|---|
| `HAS_AGENT`, `HAS_RUN`, `HAS_ROUND` | Scenario → Agent / Run; Run → Round | structure |
| `MANAGES` | Agent → Resource | role-bounded view (ATLAS→Truck, VAULT→Lot, NOVA→Supplier, LEDGER→Budget, PULSE→DeliveryWindow) |
| `RESOURCE_LOCATED_AT` | Lot/Truck → Warehouse | location |
| `STOCKS`, `SUPPLIES`, `DELIVERS_TO` | Lot/Supplier → Product/Warehouse | supply topology |
| `ORDER_REQUIRES {qty}` | CustomerOrder → Product | demand |
| `HAS_WINDOW` | CustomerOrder → DeliveryWindow | delivery promise slot |
| `ROUTE_FROM`, `ROUTE_SERVES` | Route → Warehouse / CustomerOrder | network |
| `CONSTRAINT_APPLIES_TO` | Constraint → resource/order/window | hard rules as data |
| `AGENT_MADE_PROPOSAL`, `PROPOSAL_INCLUDES`, `IN_ROUND` | Agent → Proposal → Commitment; Proposal → Round | provenance |
| `PROPOSAL_REQUIRES_RESOURCE {commitments}` | Proposal → Resource | aggregated claim |
| **`COMMITMENT_ALLOCATES_RESOURCE {qty, start, end, amount}`** | Commitment → Resource | *the* claim that conflicts are computed from |
| `FOR_ORDER` | Commitment → CustomerOrder | beneficiary |
| **`COMMITMENT_DEPENDS_ON {reason}`** | PROMISE→TRANSPORT→(RESERVE / PROCURE→PICKUP); any costed → FUND | dependency chain (derived in Cypher) |
| `USES_ROUTE`, `PICKS_UP_FROM` | TRANSPORT → Route; PICKUP → Supplier | execution detail |
| **`COMMITMENT_CONFLICTS_WITH {conflict, kind}`** | Commitment → Commitment | pairwise conflict evidence |
| `CONFLICT_INVOLVES`, `CONFLICT_ON_RESOURCE`, `VIOLATES`, `DETECTED_IN` | Conflict → Commitment / Resource / Constraint / Round | conflict evidence |
| `AGENT_MADE_OFFER` | Agent → CounterOffer | negotiation history |
| `OFFER_REVISES_COMMITMENT`, `OFFER_USES_RESOURCE` | CounterOffer → Commitment / Resource | what an offer changes |
| **`COMMITMENT_SUPERSEDES`** | accepted version → proposed version | before/after |
| `RESULTED_IN`, `DECISION_SELECTS` | Run → Decision → Commitment | outcome |
| `DECISION_ACCEPTS_OFFER`, `DECISION_REJECTS_OFFER` | Decision → CounterOffer | which concessions mattered |
| `DECISION_REVISES`, `RUN_FOLLOWS` | Decision → Decision; Run → Run | lineage across disruptions |
| `BLOCKED_BY` | Decision → Constraint | infeasibility evidence |
| `IN_RUN`, `EVENT_REFERS_TO`, `EVENT_AFFECTS`, **`EVENT_CAUSED_CONFLICT`** | Event → … | audit trail and chaos trace |

`Commitment.status` lifecycle (enforced server-side in `set_commitment_status`):
`DRAFT → PROPOSED → CONFLICTED → NEGOTIATING → ACCEPTED | REJECTED`, `ACCEPTED → FULFILLED | SUPERSEDED`.
FULFILLED is reached through `POST /api/v1/scenarios/{sid}/runs/{key}/fulfill` (`repository.fulfill_agreement`). Only the scenario's current agreement can be fulfilled, the version must be unchanged, the Python validator re-checks it against current state, and the Cypher conflict queries are re-run inside the transaction. On success it sets `CustomerOrder.status = 'DELIVERED'` (+ `delivered_qty`, `delivered_at`) and `Scenario.status = 'FULFILLED'` (the shift is closed: new negotiations and disruptions are refused until Reset).

Relate note: map-valued properties are refused (`InvalidPropertyType`), so structured payloads are stored as JSON strings.
