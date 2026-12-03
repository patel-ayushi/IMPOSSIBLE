# Why Relate matters here

The graph isn't a log or a decoration. Take Relate out and five specific behaviours stop working.

## 1. Conflicts are graph patterns, not bespoke code

Agents write *claims*: `(Commitment)-[:COMMITMENT_ALLOCATES_RESOURCE {qty, start, end, amount}]->(Resource)`. One Cypher pattern finds every pair of overlapping truck claims across agents, whoever wrote them:

```cypher
MATCH (c1:Commitment {run: $run})-[a1:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck)
      <-[a2:COMMITMENT_ALLOCATES_RESOURCE]-(c2:Commitment {run: $run})
WHERE c1.id < c2.id AND c1.status IN $active AND c2.status IN $active
  AND a1.start < a2.end AND a2.start < a1.end
RETURN t.id AS resource, [c1.id, c2.id] AS commitments, …
```

Twelve such queries (`CONFLICT_QUERIES` in `graph/repository.py`) cover exclusivity, availability, capacity, stock, supplier, budget, lead-time dependencies, pickups, deadlines, coverage, routing and policy. A test asserts they find exactly the same conflicts as the independent Python validator for every scenario.

## 2. The graph decides who negotiates

`COMMITMENT_DEPENDS_ON` edges are derived in Cypher (promise → transport → reservation/purchase → pickup → funding). For each open conflict, a variable-length traversal computes the blast radius:

```cypher
MATCH (x:Conflict {run: $run, status: 'OPEN'})-[:CONFLICT_INVOLVES]->(c:Commitment)
OPTIONAL MATCH (d:Commitment {run: $run})-[:COMMITMENT_DEPENDS_ON*1..4]->(c)
…RETURN x.id, collect(DISTINCT k.id) AS commitments, collect(DISTINCT o.key) AS orders,
        collect(DISTINCT r.key) AS resources, collect(DISTINCT a.code) AS agents
```

Concessions are restricted to options inside that radius (orders and resources reached by the traversal). Only if the solver's blocking set lies wholly outside it does the scope widen, and the transcript says so. Example: in *The Last Truck*, the Reefer-01 conflict reaches PULSE's promise to Harbor Cafe through `PROMISE → TRANSPORT`, so PULSE is drawn into a conflict between ATLAS and NOVA it never saw. That is how the window extension enters the negotiation.

## 3. Shared state replaces message passing

LEDGER doesn't receive messages. It **reads every costed request other agents wrote into Relate** (`costed_commitments`) and funds them. The budget conflict then appears as an aggregate over `COMMITMENT_ALLOCATES_RESOURCE → Budget`. History works the same way: an agent's previous offers are a graph lookup (`AGENT_MADE_OFFER`), which is how repetition is prevented.

## 4. Disruptions propagate along relationships

When the North DC cold room fails, the system doesn't rescan everything. It starts at the mutated `InventoryLot` and walks `COMMITMENT_ALLOCATES_RESOURCE|FOR_ORDER` back to the commitments that rely on it, then follows `COMMITMENT_DEPENDS_ON*1..5` to their dependants:

> Graph traversal from L-INS-N: 2 direct and 4 dependent commitments affected; 1 accepted assumption(s) now invalid

Only those are renegotiated. Everything else is carried over unchanged, which keeps the new agreement stable. The chaos event is linked to the node it changed (`EVENT_AFFECTS`) and to the conflicts it caused (`EVENT_CAUSED_CONFLICT`).

## 5. Atomic, verifiable agreements

The agreement commit is one Relate transaction (`autocommit=False`). It checks the scenario version (optimistic concurrency), writes ACCEPTED/REJECTED transitions and new commitment versions linked by `COMMITMENT_SUPERSEDES`, then **re-runs the conflict queries over ACCEPTED commitments inside the same transaction**. Any row → rollback. Tests hand the repository a deliberately conflicting plan and confirm that nothing is committed.

## What this buys (measured, see EVALUATION.md)

- In 4 of the 6 benchmark cases the graph-free baseline (same agents, same validator, local repair) never reaches a valid agreement. One of the 4 is infeasible, and the baseline can't prove it. IMPOSSIBLE reaches a verified agreement or an irreducible proof in all 6.
- Where both succeed, IMPOSSIBLE's agreement scores better (1,840 vs 1,890; 1,840 vs 3,350 after a budget cut, where the baseline deferred an order).
- Impact discovery returns the *dependency chain* (direct vs. dependent, orders, agents) in ~1.3–1.8 ms. The baseline's full rescan is faster at this tiny scale (~0.06 ms) but returns only violations, not who depends on them.

- **Ablation (honest):** turning off blast-radius scoping (participants come from the solver's whole blocking set) leaves every outcome and objective unchanged. Scoping reduced offers and rounds in 1 of 6 cases and *added* a round in 2 of 6. Its value is locality (fewer agents disturbed), not success rate. See EVALUATION.md.

## Being honest about cost

Relate adds per-statement latency compared to in-memory Python. A full negotiation takes ~120–240 ms versus a fraction of a millisecond for the baseline. For these scenario sizes that is irrelevant to a human operator, but we report it rather than hide it.
