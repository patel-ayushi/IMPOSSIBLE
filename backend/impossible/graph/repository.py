"""Relate graph repository.

Every function takes the worker-owned Relate connection as its first argument
and must only be executed through ``GraphWorker.run`` (single writer, one
thread). All Cypher is parameterized; no user string is ever interpolated into
a query. Labels and relationship types used in f-strings come exclusively from
the fixed constants in this module.
"""

from __future__ import annotations

import json
import time
from typing import Any

from impossible.agents.policies import PROFILES
from impossible.domain.commitments import ACTIVE_STATUSES, ALLOWED_TRANSITIONS, CommitmentDraft
from impossible.domain.models import (
    Budget,
    CustomerOrder,
    InventoryLot,
    Product,
    Route,
    ScenarioSpec,
    Supplier,
    Truck,
    Warehouse,
    World,
)
from impossible.graph.worker import transaction
from impossible.solver.cpsat import hard_groups
from impossible.solver.infeasibility import describe_group

SCHEMA_LABELS = ["Scenario", "Agent", "CustomerOrder", "Product", "Warehouse", "InventoryLot", "Supplier", "Truck",
                 "Route", "Budget", "DeliveryWindow", "Constraint", "NegotiationRun", "NegotiationRound", "Proposal",
                 "Commitment", "CounterOffer", "Conflict", "Decision", "Event"]


def gid(sid: str, key: str) -> str:
    return f"{sid}/{key}"


def rows(conn: Any, q: str, params: dict | None = None) -> list[dict]:
    return [dict(r) for r in conn.execute(q, params or {}).fetchall()]


def one(conn: Any, q: str, params: dict | None = None) -> dict | None:
    r = rows(conn, q, params)
    return r[0] if r else None


# =================================================================== schema


def init_schema(conn: Any) -> None:
    for label in SCHEMA_LABELS:
        conn.execute(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
    for label in ["Commitment", "Conflict", "CounterOffer", "Event", "NegotiationRound", "Proposal"]:
        conn.execute(f"CREATE INDEX {label.lower()}_run IF NOT EXISTS FOR (n:{label}) ON (n.run)")
    for label in ["CustomerOrder", "Truck", "InventoryLot", "Supplier", "Constraint", "Agent"]:
        conn.execute(f"CREATE INDEX {label.lower()}_sid IF NOT EXISTS FOR (n:{label}) ON (n.sid)")


# =================================================================== seeding


def seed_scenario(conn: Any, spec: ScenarioSpec) -> dict:
    """(Re)create one scenario's world subgraph atomically."""
    sid = spec.key
    with transaction(conn):
        # keep event sequence numbers and run keys monotonic across resets
        prev = one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.event_seq AS seq, s.run_count AS runs, s.version AS v",
                   {"sid": sid}) or {}
        conn.execute("MATCH (n {sid: $sid}) DETACH DELETE n", {"sid": sid})
        conn.execute(
            "CREATE (s:Scenario {id: $sid, sid: $sid, key: $sid, name: $name, difficulty: $difficulty, tagline: $tagline,"
            " objective: $objective, briefing: $briefing, version: $v0, event_seq: $seq0, run_count: $runs0, status: 'READY',"
            " seeded_at: $now, spec_json: $spec})",
            {"sid": sid, "name": spec.name, "difficulty": spec.difficulty, "tagline": spec.tagline,
             "objective": spec.objective, "briefing": spec.briefing, "now": time.time(),
             "spec": spec.model_dump_json(), "seq0": prev.get("seq") or 0, "runs0": prev.get("runs") or 0,
             "v0": (prev.get("v") or 0) + 1},
        )
        conn.execute(
            "MATCH (s:Scenario {id: $sid}) UNWIND $agents AS a "
            "CREATE (s)-[:HAS_AGENT]->(:Agent {id: $sid + '/' + a.code, sid: $sid, key: a.code, code: a.code, name: a.name,"
            " role: a.role, objective: a.objective, color: a.color})",
            {"sid": sid, "agents": [p.__dict__ for p in PROFILES.values()]},
        )
        conn.execute(
            "UNWIND $items AS p CREATE (:Product {id: $sid + '/' + p.id, sid: $sid, key: p.id, name: p.name, cold: p.cold})",
            {"sid": sid, "items": [p.model_dump() for p in spec.products]})
        conn.execute(
            "UNWIND $items AS w CREATE (:Warehouse {id: $sid + '/' + w.id, sid: $sid, key: w.id, name: w.name})",
            {"sid": sid, "items": [w.model_dump() for w in spec.warehouses]})
        conn.execute(
            "UNWIND $items AS l MATCH (w:Warehouse {id: $sid + '/' + l.warehouse}), (p:Product {id: $sid + '/' + l.product}) "
            "CREATE (n:Resource:InventoryLot {id: $sid + '/' + l.id, sid: $sid, key: l.id, product: l.product,"
            " warehouse: l.warehouse, qty: l.qty, initial_qty: l.qty, name: 'Lot ' + l.id}) "
            "CREATE (n)-[:RESOURCE_LOCATED_AT]->(w) CREATE (n)-[:STOCKS]->(p)",
            {"sid": sid, "items": [x.model_dump() for x in spec.lots]})
        conn.execute(
            "UNWIND $items AS s MATCH (w:Warehouse {id: $sid + '/' + s.warehouse}), (p:Product {id: $sid + '/' + s.product}) "
            "CREATE (n:Resource:Supplier {id: $sid + '/' + s.id, sid: $sid, key: s.id, name: s.name, product: s.product,"
            " max_qty: s.max_qty, unit_cost: s.unit_cost, lead: s.lead, pickup_minutes: s.pm, warehouse: s.warehouse}) "
            "CREATE (n)-[:SUPPLIES]->(p) CREATE (n)-[:DELIVERS_TO]->(w)",
            {"sid": sid, "items": [{**x.model_dump(), "pm": x.pickup_minutes or 0} for x in spec.suppliers]})
        conn.execute(
            "UNWIND $items AS t MATCH (w:Warehouse {id: $sid + '/' + t.home}) "
            "CREATE (n:Resource:Truck {id: $sid + '/' + t.id, sid: $sid, key: t.id, name: t.name, capacity: t.capacity,"
            " refrigerated: t.refrigerated, avail_from: t.avail_from, avail_to: t.avail_to, trip_cost: t.trip_cost,"
            " home: t.home, active: t.active}) CREATE (n)-[:RESOURCE_LOCATED_AT]->(w)",
            {"sid": sid, "items": [x.model_dump() for x in spec.trucks]})
        conn.execute(
            "UNWIND $items AS o MATCH (p:Product {id: $sid + '/' + o.product}) "
            "CREATE (n:CustomerOrder {id: $sid + '/' + o.id, sid: $sid, key: o.id, customer: o.customer, product: o.product,"
            " qty: o.qty, priority: o.priority, due: o.due, initial_due: o.due, max_ext: o.max_ext, min_qty: o.min_q,"
            " unit_value: o.unit_value, penalty_per_hour: o.penalty_per_hour, deferrable: o.deferrable,"
            " name: o.id + ' ' + o.customer}) "
            "CREATE (n)-[:ORDER_REQUIRES {qty: o.qty}]->(p) "
            "CREATE (dw:Resource:DeliveryWindow {id: $sid + '/DW-' + o.id, sid: $sid, key: 'DW-' + o.id, order: o.id,"
            " due: o.due, latest: o.due + o.max_ext, name: 'Window ' + o.id}) CREATE (n)-[:HAS_WINDOW]->(dw)",
            {"sid": sid, "items": [{**x.model_dump(), "min_q": -1 if x.min_qty is None else x.min_qty} for x in spec.orders]})
        conn.execute(
            "UNWIND $items AS r MATCH (w:Warehouse {id: $sid + '/' + r.origin}), (o:CustomerOrder {id: $sid + '/' + r.order}) "
            "CREATE (n:Route {id: $sid + '/' + r.id, sid: $sid, key: r.id, origin: r.origin, order: r.order,"
            " minutes: r.minutes, cost: r.cost, label: r.label, name: r.label}) "
            "CREATE (n)-[:ROUTE_FROM]->(w) CREATE (n)-[:ROUTE_SERVES]->(o)",
            {"sid": sid, "items": [x.model_dump() for x in spec.routes]})
        b = spec.budget
        conn.execute(
            "CREATE (:Resource:Budget {id: $sid + '/budget', sid: $sid, key: 'budget', name: 'Budget', ceiling: $c,"
            " initial_ceiling: $c, contingency: $k, approval_limit: $a, horizon: $h})",
            {"sid": sid, "c": b.ceiling, "k": b.contingency, "a": b.approval_limit, "h": spec.horizon})
        # agents manage resources (role-bounded views are read through these edges)
        for code, label in (("ATLAS", "Truck"), ("VAULT", "InventoryLot"), ("NOVA", "Supplier"),
                            ("LEDGER", "Budget"), ("PULSE", "DeliveryWindow")):
            conn.execute(
                f"MATCH (a:Agent {{id: $aid}}), (r:{label} {{sid: $sid}}) CREATE (a)-[:MANAGES]->(r)",
                {"aid": gid(sid, code), "sid": sid})
        # hard constraints as first-class nodes
        world = world_from_seed(spec)
        cons = []
        for g in hard_groups(world):
            kind, _, target = g.partition(":")
            target_key = {"budget": "budget", "deadline": f"DW-{target}", "critical": target}.get(kind, target)
            cons.append({"key": f"C-{g}", "group": g, "kind": kind, "target": target_key,
                         "description": describe_group(world, g)})
        for t in spec.trucks:
            cons.append({"key": f"C-exclusivity:{t.id}", "group": f"exclusivity:{t.id}", "kind": "exclusivity",
                         "target": t.id, "description": f"{t.name} can perform one trip at a time"})
        conn.execute(
            "UNWIND $items AS c MATCH (t {id: $sid + '/' + c.target}) "
            "CREATE (n:Constraint {id: $sid + '/' + c.key, sid: $sid, key: c.key, group: c.group, kind: c.kind,"
            " hard: true, description: c.description, name: c.kind}) CREATE (n)-[:CONSTRAINT_APPLIES_TO]->(t)",
            {"sid": sid, "items": cons})
    counts = one(conn, "MATCH (n {sid: $sid}) RETURN count(n) AS nodes", {"sid": sid}) or {}
    rels = one(conn, "MATCH (a {sid: $sid})-[r]->() RETURN count(r) AS rels", {"sid": sid}) or {}
    return {"nodes": counts.get("nodes", 0), "relationships": rels.get("rels", 0)}


def world_from_seed(spec: ScenarioSpec) -> World:
    from impossible.domain.models import world_from_spec
    return world_from_spec(spec)


def scenario_exists(conn: Any, sid: str) -> bool:
    return one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.id AS id", {"sid": sid}) is not None


# =================================================================== world loading


def load_world(conn: Any, sid: str) -> World:
    s = one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.version AS version", {"sid": sid})
    if s is None:
        raise KeyError(f"scenario {sid} not initialized")
    def all_of(label: str) -> list[dict]:
        return [r["p"] for r in rows(conn, f"MATCH (n:{label} {{sid: $sid}}) RETURN properties(n) AS p", {"sid": sid})]
    products = {p["key"]: Product(id=p["key"], name=p["name"], cold=p["cold"]) for p in all_of("Product")}
    warehouses = {w["key"]: Warehouse(id=w["key"], name=w["name"]) for w in all_of("Warehouse")}
    lots = {l["key"]: InventoryLot(id=l["key"], product=l["product"], warehouse=l["warehouse"], qty=l["qty"])
            for l in all_of("InventoryLot")}
    suppliers = {x["key"]: Supplier(id=x["key"], name=x["name"], product=x["product"], max_qty=x["max_qty"],
                                    unit_cost=x["unit_cost"], lead=x["lead"],
                                    pickup_minutes=x["pickup_minutes"] or None, warehouse=x["warehouse"])
                 for x in all_of("Supplier")}
    trucks = {t["key"]: Truck(id=t["key"], name=t["name"], capacity=t["capacity"], refrigerated=t["refrigerated"],
                              avail_from=t["avail_from"], avail_to=t["avail_to"], trip_cost=t["trip_cost"],
                              home=t["home"], active=t["active"]) for t in all_of("Truck")}
    routes = {r["key"]: Route(id=r["key"], origin=r["origin"], order=r["order"], minutes=r["minutes"], cost=r["cost"],
                              label=r["label"]) for r in all_of("Route")}
    orders = {o["key"]: CustomerOrder(id=o["key"], customer=o["customer"], product=o["product"], qty=o["qty"],
                                      priority=o["priority"], due=o["due"], max_ext=o["max_ext"],
                                      min_qty=None if o["min_qty"] < 0 else o["min_qty"], unit_value=o["unit_value"],
                                      penalty_per_hour=o["penalty_per_hour"], deferrable=o["deferrable"])
              for o in all_of("CustomerOrder")}
    b = all_of("Budget")[0]
    return World(sid=sid, version=s["version"], products=products, warehouses=warehouses, lots=lots,
                 suppliers=suppliers, trucks=trucks, routes=routes, orders=orders,
                 budget=Budget(ceiling=b["ceiling"], contingency=b["contingency"], approval_limit=b["approval_limit"]),
                 horizon=b["horizon"])


def scenario_summary(conn: Any, sid: str) -> dict | None:
    return one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.id AS id, s.name AS name, s.difficulty AS difficulty,"
                     " s.tagline AS tagline, s.objective AS objective, s.briefing AS briefing, s.version AS version,"
                     " s.status AS status, s.run_count AS run_count, s.event_seq AS event_seq, s.latest_run AS latest_run,"
                     " s.accepted_run AS accepted_run",
               {"sid": sid})


# =================================================================== events


def emit_event(conn: Any, sid: str, run: str | None, etype: str, summary: str, agent: str | None = None,
               payload: dict | None = None, links: list[str] | None = None) -> dict:
    """Append one ordered event. ``seq`` is monotonic per scenario (stored on the Scenario node)."""
    r = one(conn, "MATCH (s:Scenario {id: $sid}) SET s.event_seq = s.event_seq + 1 RETURN s.event_seq AS seq",
            {"sid": sid})
    assert r is not None
    seq = r["seq"]
    eid = gid(sid, f"e{seq:06d}")
    ts = time.time()
    conn.execute(
        "CREATE (e:Event {id: $id, sid: $sid, run: $run, seq: $seq, type: $type, agent: $agent, summary: $summary,"
        " payload: $payload, ts: $ts, created_seq: $seq})",
        {"id": eid, "sid": sid, "run": run or "", "seq": seq, "type": etype, "agent": agent or "",
         "summary": summary, "payload": json.dumps(payload or {}, default=str), "ts": ts})
    if run:
        conn.execute("MATCH (e:Event {id: $e}), (r:NegotiationRun {id: $run}) CREATE (e)-[:IN_RUN]->(r)",
                     {"e": eid, "run": run})
    for target in links or []:
        conn.execute("MATCH (e:Event {id: $e}), (t {id: $t}) CREATE (e)-[:EVENT_REFERS_TO]->(t)",
                     {"e": eid, "t": target})
    return {"id": eid, "seq": seq, "run": run or "", "type": etype, "agent": agent or "", "summary": summary,
            "payload": payload or {}, "ts": ts}


def list_events(conn: Any, sid: str, run: str | None = None, after_seq: int = 0, limit: int = 2000) -> list[dict]:
    q = ("MATCH (e:Event {sid: $sid}) WHERE e.seq > $after AND ($run = '' OR e.run = $run) "
         "RETURN e.id AS id, e.seq AS seq, e.run AS run, e.type AS type, e.agent AS agent, e.summary AS summary,"
         " e.payload AS payload, e.ts AS ts ORDER BY e.seq LIMIT $limit")
    out = rows(conn, q, {"sid": sid, "after": after_seq, "run": run or "", "limit": limit})
    for r in out:
        r["payload"] = json.loads(r["payload"]) if r["payload"] else {}
    return out


# =================================================================== runs


def create_run(conn: Any, sid: str, mode: str, trigger: str, parent_run: str | None, version: int) -> str:
    with transaction(conn):
        r = one(conn, "MATCH (s:Scenario {id: $sid}) SET s.run_count = s.run_count + 1, s.latest_run = $sid + '/run-' +"
                      " toString(s.run_count + 1), s.status = 'NEGOTIATING' RETURN s.run_count AS n, s.event_seq AS seq",
                {"sid": sid})
        assert r is not None
        run = gid(sid, f"run-{r['n']}")
        conn.execute(
            "MATCH (s:Scenario {id: $sid}) CREATE (s)-[:HAS_RUN]->(:NegotiationRun {id: $run, sid: $sid, key: $key, n: $n,"
            " mode: $mode, trigger: $trigger, parent: $parent, status: 'RUNNING', scenario_version: $v, started: $now,"
            " created_seq: $seq + 1, rounds: 0})",
            {"sid": sid, "run": run, "key": f"run-{r['n']}", "n": r["n"], "mode": mode, "trigger": trigger,
             "parent": parent_run or "", "v": version, "now": time.time(), "seq": r["seq"]})
        if parent_run:
            conn.execute("MATCH (a:NegotiationRun {id: $a}), (b:NegotiationRun {id: $b}) CREATE (a)-[:RUN_FOLLOWS]->(b)",
                         {"a": run, "b": parent_run})
    return run


def set_run(conn: Any, run: str, **props: Any) -> None:
    conn.execute("MATCH (r:NegotiationRun {id: $run}) SET r += $props", {"run": run, "props": props})


def get_run(conn: Any, run: str) -> dict | None:
    r = one(conn, "MATCH (r:NegotiationRun {id: $run}) RETURN properties(r) AS p", {"run": run})
    return r["p"] if r else None


def list_runs(conn: Any, sid: str) -> list[dict]:
    return [r["p"] for r in rows(conn, "MATCH (r:NegotiationRun {sid: $sid}) RETURN properties(r) AS p ORDER BY r.n",
                                 {"sid": sid})]


def latest_decided_run(conn: Any, sid: str) -> str | None:
    r = one(conn, "MATCH (r:NegotiationRun {sid: $sid}) WHERE r.status = 'COMMITTED' RETURN r.id AS id ORDER BY r.n DESC"
                  " LIMIT 1", {"sid": sid})
    return r["id"] if r else None


def create_round(conn: Any, sid: str, run: str, n: int, phase: str, seq: int) -> str:
    rid = f"{run}/round-{n}"
    conn.execute(
        "MATCH (r:NegotiationRun {id: $run}) MERGE (k:NegotiationRound {id: $rid}) "
        "ON CREATE SET k.sid = $sid, k.run = $run, k.n = $n, k.phase = $phase, k.created_seq = $seq, k.name = 'Round ' + toString($n) "
        "MERGE (r)-[:HAS_ROUND]->(k) SET r.rounds = $n",
        {"run": run, "rid": rid, "sid": sid, "n": n, "phase": phase, "seq": seq})
    return rid


# =================================================================== commitments


def _commit_params(sid: str, run: str, d: CommitmentDraft, key: str, status: str, seq: int, version: int = 1) -> dict:
    return {
        "id": f"{run}/{key}", "sid": sid, "run": run, "key": key, "ckey": d.key, "kind": d.kind, "agent": d.agent,
        "order": d.order or "", "truck": d.truck or "", "route": d.route or "", "lot": d.lot or "",
        "supplier": d.supplier or "", "qty": d.qty, "start": d.start if d.start is not None else -1,
        "end": d.end if d.end is not None else -1, "arrive": d.arrive if d.arrive is not None else -1,
        "ready_at": d.ready_at if d.ready_at is not None else -1,
        "deliver_by": d.deliver_by if d.deliver_by is not None else -1, "ext_authorized": d.ext_authorized,
        "cost": d.cost, "funds": d.funds or "", "description": d.description, "conditions": d.conditions,
        "evidence": d.evidence, "status": status, "version": version, "status_log": [f"{seq}:DRAFT", f"{seq}:{status}"],
        "created_seq": seq, "name": f"{d.kind} {d.order or d.supplier or ''}".strip(),
        "allocs": [a.model_dump() for a in d.allocations],
    }


CREATE_COMMITMENT = (
    "UNWIND $items AS c "
    "CREATE (n:Commitment {id: c.id, sid: c.sid, run: c.run, key: c.key, ckey: c.ckey, kind: c.kind, agent: c.agent,"
    " order: c.order, truck: c.truck, route: c.route, lot: c.lot, supplier: c.supplier, qty: c.qty, start: c.start,"
    " end: c.end, arrive: c.arrive, ready_at: c.ready_at, deliver_by: c.deliver_by, ext_authorized: c.ext_authorized,"
    " cost: c.cost, funds: c.funds, description: c.description, conditions: c.conditions, evidence: c.evidence,"
    " status: c.status, version: c.version, status_log: c.status_log, created_seq: c.created_seq, name: c.name}) "
    "WITH n, c UNWIND c.allocs AS a "
    "MATCH (r:Resource {id: c.sid + '/' + a.resource}) "
    "CREATE (n)-[:COMMITMENT_ALLOCATES_RESOURCE {qty: a.qty, start: a.start, end: a.end, amount: a.amount}]->(r)"
)


def persist_proposal(conn: Any, sid: str, run: str, round_id: str, agent: str, drafts: list[CommitmentDraft],
                     seq: int, start_index: int) -> list[str]:
    """Write an agent's Proposal and its PROPOSED commitments + resource allocations."""
    pid = f"{round_id}/proposal-{agent}"
    items = [_commit_params(sid, run, d, f"c{start_index + i:03d}", "PROPOSED", seq) for i, d in enumerate(drafts)]
    with transaction(conn):
        conn.execute(
            "MATCH (a:Agent {id: $aid}), (k:NegotiationRound {id: $round}) "
            "CREATE (a)-[:AGENT_MADE_PROPOSAL]->(p:Proposal {id: $pid, sid: $sid, run: $run, agent: $agent, round: 0,"
            " size: $n, created_seq: $seq, name: $agent + ' proposal'})-[:IN_ROUND]->(k)",
            {"aid": gid(sid, agent), "round": round_id, "pid": pid, "sid": sid, "run": run, "agent": agent,
             "n": len(drafts), "seq": seq})
        if items:
            conn.execute(CREATE_COMMITMENT, {"items": items})
            conn.execute(
                "MATCH (p:Proposal {id: $pid}) UNWIND $ids AS cid MATCH (c:Commitment {id: cid}) "
                "CREATE (p)-[:PROPOSAL_INCLUDES]->(c)", {"pid": pid, "ids": [i["id"] for i in items]})
            conn.execute(
                "MATCH (p:Proposal {id: $pid})-[:PROPOSAL_INCLUDES]->(:Commitment)-[:COMMITMENT_ALLOCATES_RESOURCE]->(r) "
                "WITH p, r, count(*) AS n CREATE (p)-[:PROPOSAL_REQUIRES_RESOURCE {commitments: n}]->(r)",
                {"pid": pid})
    return [i["id"] for i in items]


def link_commitments(conn: Any, sid: str, run: str) -> int:
    """Derive FOR_ORDER and DEPENDS_ON edges from commitment semantics - in Cypher."""
    with transaction(conn):
        conn.execute(
            "MATCH (c:Commitment {run: $run}) WHERE c.order <> '' AND NOT (c)-[:FOR_ORDER]->() "
            "MATCH (o:CustomerOrder {id: $sid + '/' + c.order}) CREATE (c)-[:FOR_ORDER]->(o)", {"run": run, "sid": sid})
        conn.execute(
            "MATCH (p:Commitment {run: $run, kind: 'PROMISE'}), (t:Commitment {run: $run, kind: 'TRANSPORT'}) "
            "WHERE p.order = t.order AND NOT (p)-[:COMMITMENT_DEPENDS_ON]->(t) "
            "CREATE (p)-[:COMMITMENT_DEPENDS_ON {reason: 'delivery needs transport'}]->(t)", {"run": run})
        conn.execute(
            "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT'}), (s:Commitment {run: $run}) "
            "WHERE s.kind IN ['RESERVE', 'PROCURE'] AND s.order = t.order AND NOT (t)-[:COMMITMENT_DEPENDS_ON]->(s) "
            "CREATE (t)-[:COMMITMENT_DEPENDS_ON {reason: 'transport needs stock'}]->(s)", {"run": run})
        conn.execute(
            "MATCH (p:Commitment {run: $run, kind: 'PROCURE'}), (k:Commitment {run: $run, kind: 'PICKUP'}) "
            "WHERE p.supplier = k.supplier AND NOT (p)-[:COMMITMENT_DEPENDS_ON]->(k) "
            "CREATE (p)-[:COMMITMENT_DEPENDS_ON {reason: 'purchase needs pickup'}]->(k)", {"run": run})
        conn.execute(
            "MATCH (f:Commitment {run: $run, kind: 'FUND'}), (c:Commitment {run: $run}) "
            "WHERE c.ckey = f.funds AND c.kind <> 'FUND' AND NOT (c)-[:COMMITMENT_DEPENDS_ON]->(f) "
            "CREATE (c)-[:COMMITMENT_DEPENDS_ON {reason: 'spend needs funding'}]->(f)", {"run": run})
        conn.execute(
            "MATCH (k:Commitment {run: $run, kind: 'PICKUP'}) WHERE NOT (k)-[:PICKS_UP_FROM]->() "
            "MATCH (s:Supplier {id: $sid + '/' + k.supplier}) CREATE (k)-[:PICKS_UP_FROM]->(s)", {"run": run, "sid": sid})
        conn.execute(
            "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT'}) WHERE NOT (t)-[:USES_ROUTE]->() "
            "MATCH (r:Route {id: $sid + '/' + t.route}) CREATE (t)-[:USES_ROUTE]->(r)", {"run": run, "sid": sid})
    r = one(conn, "MATCH (:Commitment {run: $run})-[d:COMMITMENT_DEPENDS_ON]->() RETURN count(d) AS n", {"run": run})
    return r["n"] if r else 0


def costed_commitments(conn: Any, run: str) -> list[dict]:
    """LEDGER's view: every cost-bearing request other agents put into the graph."""
    return rows(conn, "MATCH (a:Agent)-[:AGENT_MADE_PROPOSAL]->(:Proposal)-[:PROPOSAL_INCLUDES]->(c:Commitment {run: $run}) "
                      "WHERE c.cost > 0 AND c.kind <> 'FUND' RETURN c.ckey AS key, c.kind AS kind, c.agent AS agent,"
                      " c.order AS order, c.supplier AS supplier, c.cost AS cost ORDER BY c.key", {"run": run})


def set_commitment_status(conn: Any, ids: list[str], status: str, seq: int) -> int:
    """Lifecycle transition with server-side validation of allowed transitions."""
    if not ids:
        return 0
    allowed_from = [s for s, nxt in ALLOWED_TRANSITIONS.items() if status in nxt]
    r = one(conn, "UNWIND $ids AS cid MATCH (c:Commitment {id: cid}) WHERE c.status IN $from "
                  "SET c.status = $status, c.status_log = c.status_log + [toString($seq) + ':' + $status] "
                  "RETURN count(c) AS n", {"ids": ids, "from": allowed_from, "status": status, "seq": seq})
    return r["n"] if r else 0


def commitments(conn: Any, run: str, statuses: list[str] | None = None) -> list[dict]:
    q = ("MATCH (c:Commitment {run: $run}) WHERE $any OR c.status IN $st "
         "OPTIONAL MATCH (c)-[a:COMMITMENT_ALLOCATES_RESOURCE]->(r) "
         "WITH c, collect({resource: r.key, label: labels(r), qty: a.qty, start: a.start, end: a.end, amount: a.amount}) AS allocs "
         "RETURN properties(c) AS c, allocs ORDER BY c.key")
    out = []
    for r in rows(conn, q, {"run": run, "any": statuses is None, "st": statuses or []}):
        c = r["c"]
        c["allocations"] = [a for a in r["allocs"] if a.get("resource")]
        out.append(c)
    return out


def drafts_for_run(conn: Any, run: str, statuses: list[str]) -> list[CommitmentDraft]:
    from impossible.domain.commitments import AllocationEdge
    out = []
    for c in commitments(conn, run, statuses):
        allocs = []
        for a in c["allocations"]:
            label = next(l for l in a["label"] if l != "Resource")
            allocs.append(AllocationEdge(label=label, resource=a["resource"], qty=a["qty"] or 0, start=a["start"] or 0,
                                         end=a["end"] or 0, amount=a["amount"] or 0))
        def opt(v: int) -> int | None:
            return None if v == -1 else v
        out.append(CommitmentDraft(
            key=c["ckey"], kind=c["kind"], agent=c["agent"], order=c["order"] or None, truck=c["truck"] or None,
            route=c["route"] or None, lot=c["lot"] or None, supplier=c["supplier"] or None, qty=c["qty"],
            start=opt(c["start"]), end=opt(c["end"]), arrive=opt(c["arrive"]), ready_at=opt(c["ready_at"]),
            deliver_by=opt(c["deliver_by"]), ext_authorized=c["ext_authorized"], cost=c["cost"],
            funds=c["funds"] or None, description=c["description"], conditions=c["conditions"],
            evidence=c["evidence"], allocations=allocs))
    return out


# =================================================================== conflict detection (Cypher)

CONFLICT_QUERIES: dict[str, str] = {
    "TRUCK_DOUBLE_BOOKED": (
        "MATCH (c1:Commitment {run: $run})-[a1:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck)"
        "<-[a2:COMMITMENT_ALLOCATES_RESOURCE]-(c2:Commitment {run: $run}) "
        "WHERE c1.id < c2.id AND c1.status IN $active AND c2.status IN $active AND a1.start < a2.end AND a2.start < a1.end "
        "RETURN t.id AS resource, [c1.id, c2.id] AS commitments, 'exclusivity:' + t.key AS constraint, "
        "t.name + ' is claimed twice: ' + c1.agent + ' ' + c1.kind + ' ' + toString(a1.start) + '-' + toString(a1.end) + "
        "' overlaps ' + c2.agent + ' ' + c2.kind + ' ' + toString(a2.start) + '-' + toString(a2.end) + ' (minutes)' AS detail, "
        "null AS claimed, null AS available"),
    "TRUCK_UNAVAILABLE": (
        "MATCH (c:Commitment {run: $run})-[a:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck) "
        "WHERE c.status IN $active AND (t.active = false OR a.start < t.avail_from OR a.end > t.avail_to) "
        "RETURN t.id AS resource, [c.id] AS commitments, 'truck_window:' + t.key AS constraint, "
        "CASE WHEN t.active = false THEN t.name + ' is out of service' ELSE t.name + ' is only available ' + "
        "toString(t.avail_from) + '-' + toString(t.avail_to) END AS detail, a.end AS claimed, t.avail_to AS available"),
    "TRUCK_CAPACITY": (
        "MATCH (c:Commitment {run: $run})-[a:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck) "
        "WHERE c.status IN $active AND a.qty > t.capacity "
        "RETURN t.id AS resource, [c.id] AS commitments, 'capacity:' + t.key AS constraint, "
        "toString(a.qty) + ' units exceed ' + t.name + ' capacity ' + toString(t.capacity) AS detail, "
        "a.qty AS claimed, t.capacity AS available"),
    "STOCK_OVERSUBSCRIBED": (
        "MATCH (c:Commitment {run: $run})-[a:COMMITMENT_ALLOCATES_RESOURCE]->(l:InventoryLot) WHERE c.status IN $active "
        "WITH l, sum(a.qty) AS claimed, collect(c.id) AS cs WHERE claimed > l.qty "
        "RETURN l.id AS resource, cs AS commitments, 'inventory:' + l.key AS constraint, "
        "'Lot ' + l.key + ' holds ' + toString(l.qty) + ' units but ' + toString(claimed) + ' are reserved' AS detail, "
        "claimed AS claimed, l.qty AS available"),
    "SUPPLIER_OVERSUBSCRIBED": (
        "MATCH (c:Commitment {run: $run})-[a:COMMITMENT_ALLOCATES_RESOURCE]->(s:Supplier) WHERE c.status IN $active "
        "WITH s, sum(a.qty) AS claimed, collect(c.id) AS cs WHERE claimed > s.max_qty "
        "RETURN s.id AS resource, cs AS commitments, 'supplier_capacity:' + s.key AS constraint, "
        "s.name + ' can supply ' + toString(s.max_qty) + ' but ' + toString(claimed) + ' are ordered' AS detail, "
        "claimed AS claimed, s.max_qty AS available"),
    "BUDGET_EXCEEDED": (
        "MATCH (c:Commitment {run: $run})-[a:COMMITMENT_ALLOCATES_RESOURCE]->(b:Budget) WHERE c.status IN $active "
        "WITH b, sum(a.amount) AS claimed, collect(c.id) AS cs "
        "OPTIONAL MATCH (d:Decision {run: $run}) "
        "WITH b, claimed, cs, b.ceiling + CASE WHEN $contingency OR coalesce(d.contingency, false) "
        "THEN b.contingency ELSE 0 END AS cap WHERE claimed > cap "
        "RETURN b.id AS resource, cs AS commitments, 'budget' AS constraint, "
        "'Funded spend $' + toString(claimed) + ' exceeds authorized budget $' + toString(cap) AS detail, "
        "claimed AS claimed, cap AS available"),
    "DEPENDENCY_TIMING": (
        "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT'})-[:COMMITMENT_DEPENDS_ON]->(p:Commitment {kind: 'PROCURE'})"
        "-[:COMMITMENT_ALLOCATES_RESOURCE]->(s:Supplier) WHERE t.status IN $active AND p.status IN $active "
        "OPTIONAL MATCH (p)-[:COMMITMENT_DEPENDS_ON]->(k:Commitment {kind: 'PICKUP'}) WHERE k.status IN $active "
        "WITH t, p, s, k, CASE WHEN s.pickup_minutes = 0 THEN s.lead ELSE coalesce(k.end, 1000000) END AS ready "
        "WHERE t.start < ready "
        "RETURN s.id AS resource, CASE WHEN k IS NULL THEN [t.id, p.id] ELSE [t.id, p.id, k.id] END AS commitments, "
        "'lead_time:' + s.key AS constraint, "
        "'Transport of ' + t.order + ' departs at ' + toString(t.start) + ' but ' + s.name + ' stock is ready at ' + "
        "toString(ready) AS detail, t.start AS claimed, ready AS available"),
    "PICKUP_TOO_EARLY": (
        "MATCH (k:Commitment {run: $run, kind: 'PICKUP'})-[:PICKS_UP_FROM]->(s:Supplier) "
        "WHERE k.status IN $active AND k.start + s.pickup_minutes / 2 < s.lead "
        "RETURN s.id AS resource, [k.id] AS commitments, 'lead_time:' + s.key AS constraint, "
        "'Pickup reaches ' + s.name + ' before goods are ready (' + toString(s.lead) + ')' AS detail, "
        "k.start AS claimed, s.lead AS available"),
    "DEADLINE_MISSED": (
        "MATCH (p:Commitment {run: $run, kind: 'PROMISE'})-[:COMMITMENT_DEPENDS_ON]->(t:Commitment {kind: 'TRANSPORT'}), "
        "(p)-[:FOR_ORDER]->(o:CustomerOrder) WHERE p.status IN $active AND t.status IN $active "
        "WITH p, t, o, o.due + CASE WHEN p.ext_authorized THEN o.max_ext ELSE 0 END AS latest WHERE t.arrive > latest "
        "MATCH (o)-[:HAS_WINDOW]->(w) "
        "RETURN w.id AS resource, [p.id, t.id] AS commitments, 'deadline:' + o.key AS constraint, "
        "o.customer + ' expects ' + o.key + ' by ' + toString(latest) + ' but transport arrives ' + toString(t.arrive) AS detail, "
        "t.arrive AS claimed, latest AS available"),
    "UNCOVERED_DEMAND": (
        "MATCH (p:Commitment {run: $run, kind: 'PROMISE'})-[:FOR_ORDER]->(o:CustomerOrder) WHERE p.status IN $active "
        "OPTIONAL MATCH (s:Commitment {run: $run})-[:FOR_ORDER]->(o) WHERE s.kind IN ['RESERVE', 'PROCURE'] AND s.status IN $active "
        "WITH p, o, collect(s) AS src WITH p, o, src, reduce(q = 0, x IN src | q + x.qty) AS covered WHERE covered < p.qty "
        "MATCH (o)-[:HAS_WINDOW]->(w) "
        "RETURN w.id AS resource, [p.id] + [x IN src | x.id] AS commitments, 'coverage:' + o.key AS constraint, "
        "o.key + ' promises ' + toString(p.qty) + ' units but only ' + toString(covered) + ' are sourced' AS detail, "
        "p.qty AS claimed, covered AS available"),
    "ROUTING_INVALID": (
        "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT'})-[:COMMITMENT_DEPENDS_ON]->(s:Commitment {kind: 'RESERVE'})"
        "-[:COMMITMENT_ALLOCATES_RESOURCE]->(l:InventoryLot), (t)-[:USES_ROUTE]->(r:Route) "
        "WHERE t.status IN $active AND s.status IN $active AND l.warehouse <> r.origin "
        "RETURN l.id AS resource, [t.id, s.id] AS commitments, 'origin:' + t.order AS constraint, "
        "'Stock for ' + t.order + ' sits in ' + l.warehouse + ' but the truck leaves from ' + r.origin AS detail, "
        "null AS claimed, null AS available"),
    "POLICY_VIOLATION": (
        "MATCH (o:CustomerOrder {sid: $sid}) WHERE o.priority = 'critical' AND NOT EXISTS { "
        "MATCH (c:Commitment {run: $run, kind: 'PROMISE'})-[:FOR_ORDER]->(o) WHERE c.status IN $active AND c.qty = o.qty } "
        "MATCH (o)-[:HAS_WINDOW]->(w) "
        "RETURN w.id AS resource, [] AS commitments, 'critical:' + o.key AS constraint, "
        "'Critical order ' + o.key + ' has no full delivery commitment' AS detail, o.qty AS claimed, 0 AS available"),
}


def detect_conflicts(conn: Any, sid: str, run: str, statuses: list[str] | None = None,
                     contingency: bool = False) -> list[dict]:
    """Run every conflict query against the commitment graph. Returns raw evidence rows."""
    out = []
    params = {"run": run, "sid": sid, "active": statuses or ACTIVE_STATUSES, "contingency": contingency}
    for kind, q in CONFLICT_QUERIES.items():
        t0 = time.perf_counter()
        for r in rows(conn, q, params):
            r["kind"] = kind
            r["query_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            out.append(r)
    return out


def persist_conflicts(conn: Any, sid: str, run: str, round_id: str, conflicts: list[dict], seq: int,
                      caused_by_event: str | None = None) -> list[str]:
    ids = []
    with transaction(conn):
        base = one(conn, "MATCH (x:Conflict {run: $run}) RETURN count(x) AS n", {"run": run})
        n0 = base["n"] if base else 0
        for i, c in enumerate(conflicts):
            cid = f"{run}/x{n0 + i + 1:03d}"
            ids.append(cid)
            conn.execute(
                "MATCH (k:NegotiationRound {id: $round}) "
                "CREATE (x:Conflict {id: $id, sid: $sid, run: $run, kind: $kind, constraint: $constraint, detail: $detail,"
                " claimed: $claimed, available: $available, status: 'OPEN', detected_seq: $seq, resolved_seq: -1,"
                " created_seq: $seq, name: $kind})-[:DETECTED_IN]->(k)",
                {"round": round_id, "id": cid, "sid": sid, "run": run, "kind": c["kind"], "constraint": c["constraint"],
                 "detail": c["detail"], "claimed": c.get("claimed") if c.get("claimed") is not None else -1,
                 "available": c.get("available") if c.get("available") is not None else -1, "seq": seq})
            if c.get("resource"):
                conn.execute("MATCH (x:Conflict {id: $id}), (r {id: $r}) CREATE (x)-[:CONFLICT_ON_RESOURCE]->(r)",
                             {"id": cid, "r": c["resource"]})
            conn.execute("MATCH (x:Conflict {id: $id}), (k:Constraint {id: $k}) CREATE (x)-[:VIOLATES]->(k)",
                         {"id": cid, "k": gid(sid, f"C-{c['constraint']}")})
            if c["commitments"]:
                conn.execute("MATCH (x:Conflict {id: $id}) UNWIND $cs AS cid MATCH (c:Commitment {id: cid}) "
                             "CREATE (x)-[:CONFLICT_INVOLVES]->(c)", {"id": cid, "cs": c["commitments"]})
                cs = c["commitments"]
                for a in range(len(cs)):
                    for b in range(a + 1, len(cs)):
                        conn.execute(
                            "MATCH (a:Commitment {id: $a}), (b:Commitment {id: $b}) "
                            "CREATE (a)-[:COMMITMENT_CONFLICTS_WITH {conflict: $x, kind: $kind}]->(b)",
                            {"a": cs[a], "b": cs[b], "x": cid, "kind": c["kind"]})
            if caused_by_event:
                conn.execute("MATCH (e:Event {id: $e}), (x:Conflict {id: $x}) CREATE (e)-[:EVENT_CAUSED_CONFLICT]->(x)",
                             {"e": caused_by_event, "x": cid})
        involved = sorted({c for x in conflicts for c in x["commitments"]})
        set_commitment_status(conn, involved, "CONFLICTED", seq)
    return ids


def resolve_conflicts(conn: Any, run: str, seq: int, resolution: str) -> int:
    r = one(conn, "MATCH (x:Conflict {run: $run, status: 'OPEN'}) SET x.status = 'RESOLVED', x.resolved_seq = $seq,"
                  " x.resolution = $res RETURN count(x) AS n", {"run": run, "seq": seq, "res": resolution})
    return r["n"] if r else 0


# =================================================================== dependency / impact analysis


BLAST_RADIUS = (
    "MATCH (x:Conflict {run: $run, status: 'OPEN'})-[:CONFLICT_INVOLVES]->(c:Commitment) "
    "OPTIONAL MATCH (d:Commitment {run: $run})-[:COMMITMENT_DEPENDS_ON*1..4]->(c) "
    "WITH x, collect(DISTINCT c) + collect(DISTINCT d) AS cs UNWIND cs AS k "
    "OPTIONAL MATCH (k)-[:FOR_ORDER]->(o:CustomerOrder) "
    "OPTIONAL MATCH (k)-[:COMMITMENT_ALLOCATES_RESOURCE]->(r:Resource) "
    "OPTIONAL MATCH (a:Agent)-[:AGENT_MADE_PROPOSAL]->(:Proposal)-[:PROPOSAL_INCLUDES]->(k) "
    "RETURN x.id AS conflict, x.kind AS kind, collect(DISTINCT k.id) AS commitments, collect(DISTINCT o.key) AS orders, "
    "collect(DISTINCT r.key) AS resources, collect(DISTINCT a.code) AS agents"
)


def blast_radius(conn: Any, run: str) -> list[dict]:
    return rows(conn, BLAST_RADIUS, {"run": run})


IMPACT_FROM_NODE = (
    "MATCH (n {id: $node}) "
    "OPTIONAL MATCH (c:Commitment {run: $run})-[:COMMITMENT_ALLOCATES_RESOURCE|FOR_ORDER]->(n) WHERE c.status IN $st "
    "WITH n, collect(DISTINCT c) AS direct "
    "UNWIND (CASE WHEN size(direct) = 0 THEN [null] ELSE direct END) AS c "
    "OPTIONAL MATCH path = (d:Commitment {run: $run})-[:COMMITMENT_DEPENDS_ON*1..5]->(c) WHERE d.status IN $st "
    "WITH n, direct, collect(DISTINCT d) AS dependents, max(length(path)) AS depth "
    "WITH n, direct, dependents, depth, direct + dependents AS everything "
    "UNWIND (CASE WHEN size(everything) = 0 THEN [null] ELSE everything END) AS k "
    "OPTIONAL MATCH (k)-[:FOR_ORDER]->(o:CustomerOrder) "
    "RETURN [x IN direct | x.id] AS direct, [x IN dependents | x.id] AS dependents, coalesce(depth, 0) AS depth, "
    "collect(DISTINCT o.key) AS orders, collect(DISTINCT k.agent) AS agents"
)


def impact_from_node(conn: Any, run: str, node_id: str, statuses: list[str] | None = None) -> dict:
    t0 = time.perf_counter()
    r = one(conn, IMPACT_FROM_NODE, {"node": node_id, "run": run, "st": statuses or ["ACCEPTED"]})
    ms = (time.perf_counter() - t0) * 1000
    out = r or {"direct": [], "dependents": [], "depth": 0, "orders": [], "agents": []}
    out["agents"] = [a for a in out["agents"] if a]
    out["query_ms"] = round(ms, 2)
    return out


def offered_options(conn: Any, run: str, agent: str | None = None) -> list[str]:
    """Negotiation history: which options has this agent already put on the table (graph lookup)."""
    q = ("MATCH (a:Agent)-[:AGENT_MADE_OFFER]->(o:CounterOffer {run: $run}) WHERE $agent = '' OR a.code = $agent "
         "RETURN o.option AS option")
    return [r["option"] for r in rows(conn, q, {"run": run, "agent": agent or ""})]


def persist_counteroffer(conn: Any, sid: str, run: str, round_id: str, agent: str, option: dict, status: str,
                         reason: str, rationale: str, seq: int, source: str) -> str:
    base = one(conn, "MATCH (o:CounterOffer {run: $run}) RETURN count(o) AS n", {"run": run})
    oid = f"{run}/offer-{(base['n'] if base else 0) + 1:03d}"
    conn.execute(
        "MATCH (a:Agent {id: $aid}), (k:NegotiationRound {id: $round}) "
        "CREATE (a)-[:AGENT_MADE_OFFER]->(o:CounterOffer {id: $id, sid: $sid, run: $run, agent: $agent, option: $opt,"
        " kind: $kind, hold: $hold, description: $desc, status: $status, reason: $reason, rationale: $rationale,"
        " source: $source, created_seq: $seq, name: $kind})-[:IN_ROUND]->(k)",
        {"aid": gid(sid, agent), "round": round_id, "id": oid, "sid": sid, "run": run, "agent": agent,
         "opt": option["id"], "kind": option["kind"], "hold": option.get("hold", False), "desc": option["description"],
         "status": status, "reason": reason, "rationale": rationale, "source": source, "seq": seq})
    # link the offer to the commitments it revises (same order / supplier) and to the resource it touches
    conn.execute(
        "MATCH (o:CounterOffer {id: $id}), (c:Commitment {run: $run}) "
        "WHERE c.agent = $agent AND c.status IN $st AND ((c.order <> '' AND c.order = $order) OR "
        " (c.supplier <> '' AND c.supplier = $supplier AND c.order = '') OR ($kind = 'cont' AND c.kind = 'FUND')) "
        "CREATE (o)-[:OFFER_REVISES_COMMITMENT]->(c)",
        {"id": oid, "run": run, "agent": agent, "st": ACTIVE_STATUSES, "order": option.get("order") or "#",
         "supplier": option.get("supplier") or "#", "kind": option["kind"]})
    for key in (option.get("truck"), option.get("lot"), option.get("supplier"), "budget" if option["kind"] == "cont" else None):
        if key:
            conn.execute("MATCH (o:CounterOffer {id: $id}), (r:Resource {id: $r}) CREATE (o)-[:OFFER_USES_RESOURCE]->(r)",
                         {"id": oid, "r": gid(sid, key)})
    return oid


def mark_negotiating(conn: Any, run: str, agent: str, orders: list[str], suppliers: list[str], seq: int) -> int:
    ids = [r["id"] for r in rows(conn, "MATCH (c:Commitment {run: $run}) WHERE c.agent = $agent AND c.status IN "
                                       "['PROPOSED', 'CONFLICTED'] AND (c.order IN $orders OR c.supplier IN $sups) "
                                       "RETURN c.id AS id", {"run": run, "agent": agent, "orders": orders,
                                                             "sups": suppliers})]
    return set_commitment_status(conn, ids, "NEGOTIATING", seq)


# =================================================================== decision commit


def commit_agreement(conn: Any, sid: str, run: str, expected_version: int, final: list[CommitmentDraft],
                     decision: dict, used_offers: list[str], rejected_offers: list[str], seq: int,
                     previous_run: str | None) -> dict:
    """Atomically accept a verified agreement.

    Inside ONE transaction:
      1. optimistic concurrency: the scenario version must still equal the version negotiated against;
      2. proposals identical to the final plan become ACCEPTED, the rest REJECTED; new versions are created with
         COMMITMENT_SUPERSEDES edges where the plan revised a proposal;
      3. the conflict queries are re-run over ACCEPTED commitments only - any hit aborts and rolls back;
      4. the previous run's accepted commitments become SUPERSEDED.
    """
    with transaction(conn):
        check_version(conn, sid, expected_version)
        existing = {c["ckey"]: c for c in commitments(conn, run, ACTIVE_STATUSES)}
        accept_ids, new_items = [], []
        n_base = one(conn, "MATCH (c:Commitment {run: $run}) RETURN count(c) AS n", {"run": run})
        idx = (n_base["n"] if n_base else 0) + 1
        supersede_pairs = []
        for d in final:
            old = existing.get(d.key)
            same = old is not None and all(old.get(f) == v for f, v in (
                ("qty", d.qty), ("truck", d.truck or ""), ("route", d.route or ""), ("lot", d.lot or ""),
                ("supplier", d.supplier or ""), ("start", d.start if d.start is not None else -1),
                ("cost", d.cost), ("deliver_by", d.deliver_by if d.deliver_by is not None else -1)))
            if same:
                accept_ids.append(old["id"])
            else:
                key = f"c{idx:03d}"
                idx += 1
                p = _commit_params(sid, run, d, key, "ACCEPTED", seq, version=(old["version"] + 1) if old else 1)
                p["status_log"] = [f"{seq}:DRAFT", f"{seq}:PROPOSED", f"{seq}:ACCEPTED"]
                new_items.append(p)
                if old:
                    supersede_pairs.append((p["id"], old["id"]))
        rejected = [c["id"] for k, c in existing.items() if c["id"] not in accept_ids]
        set_commitment_status(conn, accept_ids, "ACCEPTED", seq)
        set_commitment_status(conn, rejected, "REJECTED", seq)
        if new_items:
            conn.execute(CREATE_COMMITMENT, {"items": new_items})
        for new, old in supersede_pairs:
            conn.execute("MATCH (n:Commitment {id: $n}), (o:Commitment {id: $o}) CREATE (n)-[:COMMITMENT_SUPERSEDES]->(o)",
                         {"n": new, "o": old})
        link_commitments_inline(conn, sid, run)
        # invariant: no conflicts may exist among ACCEPTED commitments
        violations = detect_conflicts(conn, sid, run, ["ACCEPTED"], contingency=bool(decision.get("contingency")))
        if violations:
            raise InvariantViolation(f"{len(violations)} conflicts among accepted commitments: "
                                     + "; ".join(v["detail"] for v in violations[:3]))
        did = f"{run}/decision"
        conn.execute(
            "MATCH (r:NegotiationRun {id: $run}) CREATE (r)-[:RESULTED_IN]->(d:Decision {id: $id, sid: $sid, run: $run,"
            " outcome: 'FEASIBLE', objective: $obj, spend: $spend, contingency: $cont, payload: $payload, created_seq: $seq,"
            " name: 'Decision'})",
            {"run": run, "id": did, "sid": sid, "obj": decision["costs"]["objective"], "spend": decision["costs"]["spend"],
             "cont": bool(decision.get("contingency")),
             "payload": json.dumps(decision, default=str), "seq": seq})
        conn.execute("MATCH (d:Decision {id: $d}) MATCH (c:Commitment {run: $run, status: 'ACCEPTED'}) "
                     "CREATE (d)-[:DECISION_SELECTS]->(c)", {"d": did, "run": run})
        if used_offers:
            conn.execute("MATCH (d:Decision {id: $d}) UNWIND $ids AS oid MATCH (o:CounterOffer {id: oid}) "
                         "SET o.status = 'USED' CREATE (d)-[:DECISION_ACCEPTS_OFFER]->(o)", {"d": did, "ids": used_offers})
        if rejected_offers:
            conn.execute("MATCH (d:Decision {id: $d}) UNWIND $ids AS oid MATCH (o:CounterOffer {id: oid}) "
                         "CREATE (d)-[:DECISION_REJECTS_OFFER]->(o)", {"d": did, "ids": rejected_offers})
        conn.execute("MATCH (o:CounterOffer {run: $run}) WHERE o.status = 'VALIDATED' SET o.status = 'UNUSED'", {"run": run})
        resolve_conflicts(conn, run, seq, "verified agreement committed")
        superseded = supersede_other_runs(conn, sid, run, seq)
        if previous_run:
            conn.execute("MATCH (d:Decision {id: $d}), (p:Decision {run: $p}) CREATE (d)-[:DECISION_REVISES]->(p)",
                         {"d": did, "p": previous_run})
        set_run(conn, run, status="COMMITTED", outcome="FEASIBLE", finished=time.time())
        conn.execute("MATCH (s:Scenario {id: $sid}) SET s.status = 'AGREEMENT', s.accepted_run = $run",
                     {"sid": sid, "run": run})
    return {"decision": did, "accepted": len(accept_ids) + len(new_items), "revised": len(supersede_pairs),
            "rejected": len(rejected), "superseded_previous": superseded}


def link_commitments_inline(conn: Any, sid: str, run: str) -> None:
    """Same derivations as link_commitments, usable inside an open transaction."""
    for q in (
        "MATCH (c:Commitment {run: $run}) WHERE c.order <> '' AND NOT (c)-[:FOR_ORDER]->() "
        "MATCH (o:CustomerOrder {id: $sid + '/' + c.order}) CREATE (c)-[:FOR_ORDER]->(o)",
        "MATCH (p:Commitment {run: $run, kind: 'PROMISE'}), (t:Commitment {run: $run, kind: 'TRANSPORT'}) "
        "WHERE p.order = t.order AND NOT (p)-[:COMMITMENT_DEPENDS_ON]->(t) "
        "CREATE (p)-[:COMMITMENT_DEPENDS_ON {reason: 'delivery needs transport'}]->(t)",
        "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT'}), (s:Commitment {run: $run}) "
        "WHERE s.kind IN ['RESERVE', 'PROCURE'] AND s.order = t.order AND NOT (t)-[:COMMITMENT_DEPENDS_ON]->(s) "
        "CREATE (t)-[:COMMITMENT_DEPENDS_ON {reason: 'transport needs stock'}]->(s)",
        "MATCH (p:Commitment {run: $run, kind: 'PROCURE'}), (k:Commitment {run: $run, kind: 'PICKUP'}) "
        "WHERE p.supplier = k.supplier AND NOT (p)-[:COMMITMENT_DEPENDS_ON]->(k) "
        "CREATE (p)-[:COMMITMENT_DEPENDS_ON {reason: 'purchase needs pickup'}]->(k)",
        "MATCH (f:Commitment {run: $run, kind: 'FUND'}), (c:Commitment {run: $run}) "
        "WHERE c.ckey = f.funds AND c.kind <> 'FUND' AND NOT (c)-[:COMMITMENT_DEPENDS_ON]->(f) "
        "CREATE (c)-[:COMMITMENT_DEPENDS_ON {reason: 'spend needs funding'}]->(f)",
        "MATCH (k:Commitment {run: $run, kind: 'PICKUP'}) WHERE NOT (k)-[:PICKS_UP_FROM]->() "
        "MATCH (s:Supplier {id: $sid + '/' + k.supplier}) CREATE (k)-[:PICKS_UP_FROM]->(s)",
        "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT'}) WHERE NOT (t)-[:USES_ROUTE]->() "
        "MATCH (r:Route {id: $sid + '/' + t.route}) CREATE (t)-[:USES_ROUTE]->(r)",
    ):
        conn.execute(q, {"run": run, "sid": sid})


def supersede_other_runs(conn: Any, sid: str, run: str, seq: int) -> int:
    """At most one accepted agreement per scenario: every other run's ACCEPTED commitments become SUPERSEDED."""
    prev = [r["id"] for r in rows(conn, "MATCH (c:Commitment {sid: $sid, status: 'ACCEPTED'}) WHERE c.run <> $run "
                                        "RETURN c.id AS id", {"sid": sid, "run": run})]
    return set_commitment_status(conn, prev, "SUPERSEDED", seq)


def check_version(conn: Any, sid: str, expected_version: int) -> None:
    s = one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.version AS v", {"sid": sid})
    if s is None or s["v"] != expected_version:
        raise StaleStateError(f"scenario version changed ({expected_version} -> {s and s['v']}); replanning required")


def commit_infeasible(conn: Any, sid: str, run: str, decision: dict, seq: int, outcome: str,
                      expected_version: int | None = None) -> str:
    did = f"{run}/decision"
    with transaction(conn):
        if expected_version is not None:
            check_version(conn, sid, expected_version)
        if outcome == "INFEASIBLE":
            supersede_other_runs(conn, sid, run, seq)  # the previous agreement is no longer achievable
        open_ids = [r["id"] for r in rows(conn, "MATCH (c:Commitment {run: $run}) WHERE c.status IN "
                                                "['PROPOSED','CONFLICTED','NEGOTIATING'] RETURN c.id AS id", {"run": run})]
        set_commitment_status(conn, open_ids, "REJECTED", seq)
        conn.execute(
            "MATCH (r:NegotiationRun {id: $run}) CREATE (r)-[:RESULTED_IN]->(d:Decision {id: $id, sid: $sid, run: $run,"
            " outcome: $outcome, objective: -1, spend: -1, payload: $payload, created_seq: $seq, name: 'Decision'})",
            {"run": run, "id": did, "sid": sid, "outcome": outcome, "payload": json.dumps(decision, default=str), "seq": seq})
        for g in decision.get("blocking", []):
            conn.execute("MATCH (d:Decision {id: $d}), (k:Constraint {id: $k}) CREATE (d)-[:BLOCKED_BY]->(k)",
                         {"d": did, "k": gid(sid, f"C-{g}")})
        conn.execute("MATCH (d:Decision {id: $d}) MATCH (o:CounterOffer {run: $run}) "
                     "CREATE (d)-[:DECISION_REJECTS_OFFER]->(o) SET o.status = CASE WHEN o.status = 'REJECTED' THEN"
                     " 'REJECTED' ELSE 'INSUFFICIENT' END", {"d": did, "run": run})
        set_run(conn, run, status="COMMITTED", outcome=outcome, finished=time.time())
        conn.execute("MATCH (s:Scenario {id: $sid}) SET s.status = $st", {"sid": sid, "st": outcome})
    return did


def get_decision(conn: Any, run: str) -> dict | None:
    r = one(conn, "MATCH (d:Decision {run: $run}) RETURN d.outcome AS outcome, d.payload AS payload, d.id AS id",
            {"run": run})
    if not r:
        return None
    return {"id": r["id"], "outcome": r["outcome"], **json.loads(r["payload"])}


class StaleStateError(RuntimeError):
    pass


class InvariantViolation(RuntimeError):
    pass


# =================================================================== chaos mutations

CHAOS_MUTATIONS: dict[str, str] = {
    "remove_truck": "MATCH (t:Truck {id: $node}) SET t.active = false RETURN t.name AS name, 'out of service' AS change",
    "restore_truck": "MATCH (t:Truck {id: $node}) SET t.active = true RETURN t.name AS name, 'back in service' AS change",
    "reduce_inventory": "MATCH (l:InventoryLot {id: $node}) SET l.qty = CASE WHEN l.qty - $amount < 0 THEN 0 ELSE l.qty - $amount END "
                        "RETURN l.name AS name, 'qty now ' + toString(l.qty) AS change",
    "add_inventory": "MATCH (l:InventoryLot {id: $node}) SET l.qty = l.qty + $amount RETURN l.name AS name, 'qty now ' + toString(l.qty) AS change",
    "reduce_budget": "MATCH (b:Budget {id: $node}) SET b.ceiling = CASE WHEN b.ceiling - $amount < 0 THEN 0 ELSE b.ceiling - $amount END "
                     "RETURN b.name AS name, 'ceiling now $' + toString(b.ceiling) AS change",
    "increase_budget": "MATCH (b:Budget {id: $node}) SET b.ceiling = b.ceiling + $amount RETURN b.name AS name, 'ceiling now $' + toString(b.ceiling) AS change",
    # Relate evaluates every right-hand side of one SET against the values before the SET, so the new value is
    # computed first with WITH and then written to the order and its DeliveryWindow.
    "advance_deadline": "MATCH (o:CustomerOrder {id: $node})-[:HAS_WINDOW]->(w) "
                        "WITH o, w, CASE WHEN o.due - $amount < 30 THEN 30 ELSE o.due - $amount END AS nd "
                        "SET o.due = nd, w.due = nd, w.latest = nd + o.max_ext RETURN o.name AS name, 'due now ' + toString(nd) AS change",
    "extend_deadline": "MATCH (o:CustomerOrder {id: $node})-[:HAS_WINDOW]->(w) WITH o, w, o.due + $amount AS nd "
                       "SET o.due = nd, w.due = nd, w.latest = nd + o.max_ext RETURN o.name AS name, 'due now ' + toString(nd) AS change",
    "delay_supplier": "MATCH (s:Supplier {id: $node}) SET s.lead = s.lead + $amount RETURN s.name AS name, 'lead now ' + toString(s.lead) AS change",
    "raise_priority": "MATCH (o:CustomerOrder {id: $node}) WITH o, CASE o.priority WHEN 'normal' THEN 'high' ELSE 'critical' END AS np "
                      "SET o.priority = np, o.deferrable = CASE WHEN np = 'critical' THEN false ELSE o.deferrable END "
                      "RETURN o.name AS name, 'priority now ' + np AS change",
}


def apply_chaos(conn: Any, sid: str, kind: str, node_id: str, amount: int, seq_event: dict) -> dict:
    """Mutate authoritative state and bump the scenario version in one transaction."""
    q = CHAOS_MUTATIONS[kind]
    with transaction(conn):
        st = one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.status AS status", {"sid": sid})
        if st and st["status"] == "FULFILLED":
            raise LifecycleError("this scenario's plan was already executed (FULFILLED); reset to start a new shift")
        # the target plus nodes the mutation also writes (an order's DeliveryWindow), so replay can undo all of them
        touched_q = ("MATCH (n {id: $node}) OPTIONAL MATCH (n)-[:HAS_WINDOW]->(w) "
                     "RETURN properties(n) AS p, w.id AS wid, properties(w) AS wp")
        before = one(conn, touched_q, {"node": node_id})
        r = one(conn, q, {"node": node_id, "amount": amount})
        if r is None:
            raise KeyError(f"chaos target {node_id} not found")
        after = one(conn, touched_q, {"node": node_id})
        v = one(conn, "MATCH (s:Scenario {id: $sid}) SET s.version = s.version + 1 RETURN s.version AS v", {"sid": sid})
        old_p, new_p = (before or {}).get("p") or {}, (after or {}).get("p") or {}
        changed = {k: old_p.get(k) for k in new_p if k != "prop_log" and not isinstance(new_p[k], list)
                   and old_p.get(k) != new_p[k]}
        ev = emit_event(conn, sid, None, "CHAOS_INJECTED", f"{seq_event['label']}: {r['name']} {r['change']}",
                        payload={**seq_event, "change": r["change"], "version": v["v"] if v else None,
                                 "before": changed, "after": {k: new_p.get(k) for k in changed}},
                        links=[node_id])
        conn.execute("MATCH (e:Event {id: $e}), (n {id: $node}) CREATE (e)-[:EVENT_AFFECTS]->(n)",
                     {"e": ev["id"], "node": node_id})
        # Property history, so a time-travelled snapshot can show the value as it was before this event.
        if changed:
            conn.execute("MATCH (n {id: $node}) SET n.prop_log = coalesce(n.prop_log, []) + $entries",
                         {"node": node_id, "entries": [f"{ev['seq']}|{k}|{json.dumps(val)}" for k, val in changed.items()]})
        if before and after and before.get("wid"):
            ow, nw = before.get("wp") or {}, after.get("wp") or {}
            wchanged = {k: ow.get(k) for k in nw if k != "prop_log" and not isinstance(nw[k], list) and ow.get(k) != nw[k]}
            if wchanged:
                conn.execute("MATCH (n {id: $node}) SET n.prop_log = coalesce(n.prop_log, []) + $entries",
                             {"node": before["wid"], "entries": [f"{ev['seq']}|{k}|{json.dumps(v)}" for k, v in wchanged.items()]})
    return {"event": ev, "version": v["v"] if v else None, "change": r}


def record_impact(conn: Any, sid: str, base_run: str | None, keys: list[str], summary: str, payload: dict) -> dict:
    """Emit IMPACT_ANALYSIS and flag the affected ACCEPTED commitments of the current agreement as at risk.

    The flag is a property log (``at_risk_log``), not a lifecycle transition: the commitments stay ACCEPTED until
    the replan's commit supersedes them, so the lifecycle rules in ``ALLOWED_TRANSITIONS`` are unchanged.
    """
    with transaction(conn):
        ev = emit_event(conn, sid, None, "IMPACT_ANALYSIS", summary, payload=payload)
        if base_run and keys:
            conn.execute("MATCH (c:Commitment {run: $run}) WHERE c.ckey IN $keys AND c.status = 'ACCEPTED' "
                         "SET c.at_risk_log = coalesce(c.at_risk_log, []) + [toString($seq) + '|' + $why]",
                         {"run": base_run, "keys": keys, "seq": ev["seq"], "why": summary})
    return ev


# =================================================================== snapshot / inspector


SNAPSHOT_NODES = (
    "MATCH (n {sid: $sid}) WHERE NOT n:Event AND NOT n:Scenario AND NOT n:Product AND NOT n:Constraint "
    "AND (n.run IS NULL OR n.run = $run) AND NOT n:NegotiationRun AND NOT n:NegotiationRound AND NOT n:Proposal "
    "RETURN n.id AS id, labels(n) AS labels, properties(n) AS props"
)
SNAPSHOT_EDGES = (
    "MATCH (a {sid: $sid})-[r]->(b {sid: $sid}) "
    "WHERE NOT a:Event AND NOT b:Event AND NOT a:Scenario AND NOT a:Product AND NOT b:Product AND NOT a:Constraint "
    "AND NOT b:Constraint AND NOT a:NegotiationRun AND NOT b:NegotiationRun AND NOT a:NegotiationRound "
    "AND NOT b:NegotiationRound AND NOT a:Proposal AND NOT b:Proposal "
    "AND (a.run IS NULL OR a.run = $run) AND (b.run IS NULL OR b.run = $run) "
    "RETURN a.id AS source, type(r) AS type, b.id AS target, properties(r) AS props"
)


def graph_snapshot(conn: Any, sid: str, run: str | None, at_seq: int | None = None) -> dict:
    nodes = rows(conn, SNAPSHOT_NODES, {"sid": sid, "run": run or "#none"})
    edges = rows(conn, SNAPSHOT_EDGES, {"sid": sid, "run": run or "#none"})
    keep = set()
    out_nodes = []
    for n in nodes:
        p = n["props"]
        cs = p.get("created_seq")
        if at_seq is not None and cs is not None and cs > at_seq:
            continue
        if at_seq is not None and "status_log" in p:
            status = None
            for entry in p["status_log"]:
                s, _, st = entry.partition(":")
                if int(s) <= at_seq:
                    status = st
            p["status"] = status or p.get("status")
        if at_seq is not None and n["labels"] and "Conflict" in n["labels"]:
            rs = p.get("resolved_seq", -1)
            p["status"] = "RESOLVED" if (rs is not None and 0 <= rs <= at_seq) else "OPEN"
        if at_seq is not None and p.get("prop_log"):
            # undo every chaos change recorded after at_seq, newest first: no future resource state leaks into replay
            # per property, restore the value recorded by the EARLIEST change after at_seq (ties: first appended)
            restore: dict[str, tuple[int, object]] = {}
            for entry in p["prop_log"]:
                s_, key, old = entry.split("|", 2)
                if int(s_) > at_seq and (key not in restore or int(s_) < restore[key][0]):
                    restore[key] = (int(s_), json.loads(old))
            for key, (_, old) in restore.items():
                p[key] = old
        if p.get("at_risk_log"):
            hits = [e.split("|", 1) for e in p["at_risk_log"]]
            hits = [h for h in hits if at_seq is None or int(h[0]) <= at_seq]
            p["at_risk"] = bool(hits) and p.get("status") == "ACCEPTED"
            p["at_risk_reason"] = hits[-1][1] if hits else None
        p.pop("prop_log", None)
        p.pop("at_risk_log", None)
        keep.add(n["id"])
        label = next((l for l in n["labels"] if l != "Resource"), n["labels"][0] if n["labels"] else "Node")
        out_nodes.append({"id": n["id"], "label": label, "labels": n["labels"], "props": p})
    # a conflict edge exists only from its Conflict node's detection onwards (the edge itself carries no seq)
    out_edges = [{"id": f"{e['source']}|{e['type']}|{e['target']}|{i}", **e} for i, e in enumerate(edges)
                 if e["source"] in keep and e["target"] in keep
                 and not (e["type"] == "COMMITMENT_CONFLICTS_WITH" and (e.get("props") or {}).get("conflict") not in keep)]
    return {"nodes": out_nodes, "edges": out_edges, "run": run, "at_seq": at_seq}


def graph_stats(conn: Any, sid: str | None = None) -> dict:
    if sid:
        n = one(conn, "MATCH (n {sid: $sid}) RETURN count(n) AS n", {"sid": sid})
        r = one(conn, "MATCH (a {sid: $sid})-[r]->() RETURN count(r) AS n", {"sid": sid})
        labels = rows(conn, "MATCH (n {sid: $sid}) UNWIND labels(n) AS l RETURN l AS label, count(*) AS n ORDER BY n DESC",
                      {"sid": sid})
        types = rows(conn, "MATCH (a {sid: $sid})-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY n DESC",
                     {"sid": sid})
    else:
        n = one(conn, "MATCH (n) RETURN count(n) AS n")
        r = one(conn, "MATCH ()-[r]->() RETURN count(r) AS n")
        labels = rows(conn, "MATCH (n) UNWIND labels(n) AS l RETURN l AS label, count(*) AS n ORDER BY n DESC")
        types = rows(conn, "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY n DESC")
    return {"nodes": n["n"] if n else 0, "relationships": r["n"] if r else 0, "labels": labels, "types": types}


def node_detail(conn: Any, node_id: str) -> dict | None:
    n = one(conn, "MATCH (n {id: $id}) RETURN labels(n) AS labels, properties(n) AS props", {"id": node_id})
    if not n:
        return None
    out_r = rows(conn, "MATCH (n {id: $id})-[r]->(m) RETURN type(r) AS type, m.id AS id, labels(m) AS labels,"
                       " coalesce(m.name, m.key, m.id) AS name, properties(r) AS props LIMIT 100", {"id": node_id})
    in_r = rows(conn, "MATCH (n {id: $id})<-[r]-(m) RETURN type(r) AS type, m.id AS id, labels(m) AS labels,"
                      " coalesce(m.name, m.key, m.id) AS name, properties(r) AS props LIMIT 100", {"id": node_id})
    return {"id": node_id, **n, "outgoing": out_r, "incoming": in_r}


# =================================================================== fulfillment, integrity, recovery


class LifecycleError(RuntimeError):
    pass


def fulfill_agreement(conn: Any, sid: str, run: str) -> dict:
    """ACCEPTED -> FULFILLED for the scenario's current agreement, atomically.

    Preconditions (checked inside the transaction): the run is the scenario's accepted run, the scenario
    is not already fulfilled, no disruption happened since the agreement (version match) and the accepted
    commitments still contain zero conflicts.
    """
    with transaction(conn):
        s = one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.version AS v, s.status AS status, "
                      "s.accepted_run AS accepted_run", {"sid": sid})
        r = one(conn, "MATCH (r:NegotiationRun {id: $run}) RETURN r.status AS status, r.outcome AS outcome, "
                      "r.scenario_version AS v", {"run": run})
        if s is None or r is None:
            raise LifecycleError("unknown scenario or run")
        if s["status"] == "FULFILLED":
            raise LifecycleError("this scenario's plan has already been executed (reset to start a new shift)")
        if s["accepted_run"] != run or r["status"] != "COMMITTED" or r["outcome"] != "FEASIBLE":
            raise LifecycleError("only the scenario's current verified agreement can be fulfilled")
        if r["v"] != s["v"]:
            raise StaleStateError(f"state changed since this agreement (v{r['v']} -> v{s['v']}); renegotiate first")
        d = one(conn, "MATCH (d:Decision {run: $run}) RETURN d.contingency AS c", {"run": run}) or {}
        if detect_conflicts(conn, sid, run, ["ACCEPTED"], contingency=bool(d.get("c"))):
            raise InvariantViolation("accepted commitments conflict; refusing to execute")
        ids = [x["id"] for x in rows(conn, "MATCH (c:Commitment {run: $run, status: 'ACCEPTED'}) RETURN c.id AS id",
                                     {"run": run})]
        ev = emit_event(conn, sid, run, "PLAN_FULFILLED", "Plan executed", payload={})
        seq = ev["seq"]
        n = set_commitment_status(conn, ids, "FULFILLED", seq)
        old_status = rows(conn, "MATCH (:Commitment {run: $run, kind: 'PROMISE', status: 'FULFILLED'})-[:FOR_ORDER]->(o:CustomerOrder) "
                                "RETURN DISTINCT o.id AS id, o.status AS status", {"run": run})
        delivered = rows(conn,
            "MATCH (p:Commitment {run: $run, kind: 'PROMISE', status: 'FULFILLED'})-[:FOR_ORDER]->(o:CustomerOrder) "
            "MATCH (t:Commitment {run: $run, kind: 'TRANSPORT', status: 'FULFILLED', order: o.key}) "
            "SET o.status = 'DELIVERED', o.delivered_qty = p.qty, o.delivered_at = t.arrive "
            "RETURN o.key AS order, p.qty AS qty, t.arrive AS arrive, o.due AS due", {"run": run})
        conn.execute("UNWIND $items AS it MATCH (o:CustomerOrder {id: it.id}) "
                     "SET o.prop_log = coalesce(o.prop_log, []) + [it.entry]",
                     {"items": [{"id": o["id"], "entry": f"{seq}|status|{json.dumps(o['status'])}"} for o in old_status]})
        conn.execute("MATCH (d:Decision {run: $run}) SET d.fulfilled = true, d.fulfilled_seq = $seq", {"run": run, "seq": seq})
        set_run(conn, run, fulfilled=True, fulfilled_seq=seq)
        conn.execute("MATCH (s:Scenario {id: $sid}) SET s.status = 'FULFILLED', s.version = s.version + 1", {"sid": sid})
        units = sum(d["qty"] for d in delivered)
        summary = (f"Plan executed: {n} commitments ACCEPTED -> FULFILLED; {len(delivered)} order(s), "
                   f"{units} units delivered")
        payload = {"fulfilled_commitments": n, "delivered": delivered}
        conn.execute("MATCH (e:Event {id: $id}) SET e.summary = $s, e.payload = $p",
                     {"id": ev["id"], "s": summary, "p": json.dumps(payload, default=str)})
        ev.update(summary=summary, payload=payload)
    return {"fulfilled_commitments": n, "delivered": delivered, "event": ev}


def accepted_runs(conn: Any, sid: str) -> list[dict]:
    return rows(conn, "MATCH (c:Commitment {sid: $sid}) WHERE c.status IN ['ACCEPTED', 'FULFILLED'] "
                      "WITH c.run AS run, collect(DISTINCT c.status) AS statuses, count(c) AS n "
                      "MATCH (r:NegotiationRun {id: run}) "
                      "RETURN run, statuses, n, r.status AS run_status, r.scenario_version AS version ORDER BY r.n",
                {"sid": sid})


def recover_interrupted_runs(conn: Any) -> list[str]:
    """Runs still RUNNING at process start were interrupted (LangGraph checkpoints are in-memory): close them."""
    stuck = rows(conn, "MATCH (r:NegotiationRun) WHERE r.status = 'RUNNING' RETURN r.id AS id, r.sid AS sid")
    for r in stuck:
        with transaction(conn):
            seq_row = one(conn, "MATCH (s:Scenario {id: $sid}) RETURN s.event_seq + 1 AS q", {"sid": r["sid"]})
            seq = seq_row["q"] if seq_row else 0
            open_ids = [x["id"] for x in rows(conn, "MATCH (c:Commitment {run: $run}) WHERE c.status IN "
                                                    "['PROPOSED','CONFLICTED','NEGOTIATING'] RETURN c.id AS id", {"run": r["id"]})]
            set_commitment_status(conn, open_ids, "REJECTED", seq)
            set_run(conn, r["id"], status="ABORTED", outcome="INTERRUPTED", finished=time.time())
            emit_event(conn, r["sid"], r["id"], "RUN_INTERRUPTED",
                       "Server restarted while this negotiation was running; it was closed without a decision. "
                       "Start a new negotiation (deterministic: same state gives the same result).")
            conn.execute("MATCH (s:Scenario {id: $sid}) WHERE s.status = 'NEGOTIATING' "
                         "SET s.status = CASE WHEN s.accepted_run IS NULL THEN 'READY' ELSE 'AGREEMENT' END",
                         {"sid": r["sid"]})
    return [r["id"] for r in stuck]
