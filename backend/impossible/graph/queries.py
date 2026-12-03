"""Read-only Cypher catalog exposed to the frontend ("Graph Evidence Inspector").

Only these fixed, parameterized statements can be executed through the API.
Clients choose a query id and supply ``sid`` / ``run`` values that are
validated server-side; no client text is ever executed as Cypher.
"""

from __future__ import annotations

from dataclasses import dataclass

from impossible.graph.repository import BLAST_RADIUS, IMPACT_FROM_NODE  # noqa: F401  (re-exported for docs)
from impossible.negotiation.explain import Q_CONFLICT_EVIDENCE, Q_OFFERS, Q_UTILIZATION


@dataclass(frozen=True)
class CatalogQuery:
    id: str
    title: str
    question: str
    cypher: str
    needs_run: bool = True


CATALOG: list[CatalogQuery] = [
    CatalogQuery("conflict-evidence", "Conflict evidence",
                 "Which commitments, agents, resources and constraints make each conflict?", Q_CONFLICT_EVIDENCE),
    CatalogQuery("shared-resource-contention", "Shared-resource contention",
                 "Which resources are claimed by commitments of more than one agent?",
                 "MATCH (c:Commitment {run: $run})-[a:COMMITMENT_ALLOCATES_RESOURCE]->(r:Resource) "
                 "WHERE c.status <> 'REJECTED' "
                 "WITH r, collect(DISTINCT c.agent) AS agents, count(c) AS claims, sum(a.qty) AS qty, sum(a.amount) AS amount "
                 "WHERE size(agents) > 1 OR claims > 1 "
                 "RETURN r.key AS resource, coalesce(r.name, r.key) AS name, agents, claims, qty, amount ORDER BY claims DESC"),
    CatalogQuery("affected-orders", "Orders affected by conflicts",
                 "Which customer orders sit downstream of a conflicting commitment?",
                 "MATCH (x:Conflict {run: $run})-[:CONFLICT_INVOLVES]->(c:Commitment) "
                 "OPTIONAL MATCH (d:Commitment)-[:COMMITMENT_DEPENDS_ON*0..4]->(c) "
                 "MATCH (d)-[:FOR_ORDER]->(o:CustomerOrder) "
                 "RETURN o.key AS order, o.customer AS customer, o.priority AS priority, "
                 "collect(DISTINCT x.kind) AS conflict_kinds, count(DISTINCT d) AS commitments ORDER BY order"),
    CatalogQuery("dependency-impact", "Dependency blast radius",
                 "For each open conflict, which commitments, orders, resources and agents does it reach?", BLAST_RADIUS),
    CatalogQuery("dependency-paths", "Dependency paths",
                 "Show the commitment dependency chains (promise -> transport -> stock -> pickup -> funding).",
                 "MATCH p = (a:Commitment {run: $run})-[:COMMITMENT_DEPENDS_ON*1..4]->(b:Commitment) "
                 "WHERE NOT ()-[:COMMITMENT_DEPENDS_ON]->(a) AND a.status <> 'REJECTED' "
                 "RETURN [n IN nodes(p) | n.kind + ' ' + n.order + n.supplier] AS chain, length(p) AS hops "
                 "ORDER BY hops DESC LIMIT 25"),
    CatalogQuery("negotiation-history", "Negotiation history",
                 "What did each agent offer, in which round, and what happened to it?", Q_OFFERS),
    CatalogQuery("must-change", "Proposals that had to change",
                 "Which proposed commitments were revised (COMMITMENT_SUPERSEDES) or rejected?",
                 "MATCH (o:Commitment {run: $run}) WHERE o.status IN ['REJECTED', 'SUPERSEDED'] "
                 "OPTIONAL MATCH (n:Commitment)-[:COMMITMENT_SUPERSEDES]->(o) "
                 "OPTIONAL MATCH (x:Conflict)-[:CONFLICT_INVOLVES]->(o) "
                 "RETURN o.agent AS agent, o.kind AS kind, o.description AS proposed, n.description AS revised_to, "
                 "collect(DISTINCT x.kind) AS conflicts ORDER BY agent, kind"),
    CatalogQuery("why-feasible", "Why the agreement satisfies constraints",
                 "Accepted utilization of every resource versus its physical limit.", Q_UTILIZATION),
    CatalogQuery("invariant-check", "Invariant: accepted commitments never conflict",
                 "Pairs of ACCEPTED commitments that overlap on the same truck (should be empty).",
                 "MATCH (c1:Commitment {run: $run, status: 'ACCEPTED'})-[a1:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck)"
                 "<-[a2:COMMITMENT_ALLOCATES_RESOURCE]-(c2:Commitment {run: $run, status: 'ACCEPTED'}) "
                 "WHERE c1.id < c2.id AND a1.start < a2.end AND a2.start < a1.end "
                 "RETURN t.name AS truck, c1.key AS a, c2.key AS b"),
    CatalogQuery("before-after", "Before vs after negotiation",
                 "Proposed version vs accepted version of each revised commitment.",
                 "MATCH (n:Commitment {run: $run, status: 'ACCEPTED'})-[:COMMITMENT_SUPERSEDES]->(o:Commitment) "
                 "RETURN n.agent AS agent, n.kind AS kind, o.version AS from_version, n.version AS to_version, "
                 "o.description AS before, n.description AS after ORDER BY agent"),
    CatalogQuery("chaos-trace", "Disruption trace",
                 "Which disruptions touched which nodes, and which conflicts did they cause?",
                 "MATCH (e:Event {sid: $sid, type: 'CHAOS_INJECTED'})-[:EVENT_AFFECTS]->(n) "
                 "OPTIONAL MATCH (e)-[:EVENT_CAUSED_CONFLICT]->(x:Conflict) "
                 "RETURN e.seq AS seq, e.summary AS disruption, labels(n) AS target_labels, n.key AS target, "
                 "count(x) AS conflicts_caused ORDER BY seq DESC", needs_run=False),
    CatalogQuery("agent-views", "Agent bounded views",
                 "Which resources does each agent manage (its role-bounded view)?",
                 "MATCH (a:Agent {sid: $sid})-[:MANAGES]->(r) "
                 "RETURN a.code AS agent, a.role AS role, collect(coalesce(r.name, r.key)) AS manages ORDER BY agent",
                 needs_run=False),
    CatalogQuery("run-lineage", "Run lineage",
                 "How negotiation runs follow each other after disruptions, with their decisions.",
                 "MATCH (r:NegotiationRun {sid: $sid}) OPTIONAL MATCH (r)-[:RUN_FOLLOWS]->(p:NegotiationRun) "
                 "OPTIONAL MATCH (r)-[:RESULTED_IN]->(d:Decision) "
                 "RETURN r.key AS run, r.trigger AS trigger, r.status AS status, d.outcome AS outcome, d.spend AS spend, "
                 "p.key AS follows ORDER BY r.n", needs_run=False),
    CatalogQuery("graph-overview", "Graph overview",
                 "Node labels and counts stored for this scenario.",
                 "MATCH (n {sid: $sid}) UNWIND labels(n) AS label RETURN label, count(*) AS nodes ORDER BY nodes DESC",
                 needs_run=False),
]

BY_ID = {q.id: q for q in CATALOG}
