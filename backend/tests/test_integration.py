"""End-to-end: scenarios, disruption + recovery, restart, event order, stale commits, API."""

import time

import pytest
from fastapi.testclient import TestClient

from impossible.api.app import create_app
from impossible.graph import repository as repo
from impossible.sim.controller import Controller

from tests.conftest import run_to_end

EXPECTED = {"last-truck": "FEASIBLE", "vanishing-inventory": "FEASIBLE", "impossible-deadline": "INFEASIBLE"}


@pytest.mark.parametrize("sid", list(EXPECTED))
def test_complete_scenario_execution(controller, sid):
    run, res = run_to_end(controller, sid)
    assert res["outcome"] == EXPECTED[sid]
    evs = controller.worker.run(lambda c: repo.list_events(c, sid, run))
    types = [e["type"] for e in evs]
    for t in ("RUN_STARTED", "PROPOSAL", "CONFLICT_DETECTED", "AGREEMENT_BLOCKED", "DEPENDENCY_ANALYSIS",
              "PARTICIPANTS_SELECTED", "COUNTEROFFER", "CANDIDATE_EVALUATED", "EXPLANATION", "RUN_COMPLETED"):
        assert t in types, t
    accepted_conflicts = controller.worker.run(lambda c: repo.detect_conflicts(c, sid, run, ["ACCEPTED"]))
    if res["outcome"] == "FEASIBLE":
        assert accepted_conflicts == [], "no accepted commitments ever conflict"
    else:
        n = controller.worker.run(lambda c: repo.one(c, "MATCH (c:Commitment {run: $r, status: 'ACCEPTED'}) RETURN count(c) AS n", {"r": run}))
        assert n["n"] == 0, "an infeasible run accepts nothing"
    dec = controller.worker.run(lambda c: repo.get_decision(c, run))
    if res["outcome"] == "INFEASIBLE":
        assert dec["blocking"] and any(r["feasible"] for r in dec["repairs"])
    else:
        assert dec["costs"]["unfulfilled_priority_orders"] == 0


def test_disruption_triggers_graph_impact_and_different_valid_plan(controller):
    sid = "vanishing-inventory"
    run1, _ = run_to_end(controller, sid)
    plan1 = controller.worker.run(lambda c: repo.get_decision(c, run1))["plan"]
    out = controller.inject(sid, "reduce_inventory", "L-INS-N", 45, "cold-room failure")
    assert "RESERVE:O1:L-INS-N" in out["impacted_keys"]
    assert any(v["kind"] == "STOCK_OVERSUBSCRIBED" for v in out["invalid"])
    assert out["impact"]["dependents"], "dependent commitments are found by traversal"
    a = controller.wait(sid)
    assert a.error is None and a.result["outcome"] == "FEASIBLE"
    run2 = out["replan_run"]
    plan2 = controller.worker.run(lambda c: repo.get_decision(c, run2))["plan"]
    assert plan1 != plan2
    old = controller.worker.run(lambda c: repo.rows(c, "MATCH (c:Commitment {run: $r}) RETURN DISTINCT c.status AS s", {"r": run1}))
    assert "SUPERSEDED" in {o["s"] for o in old} and "ACCEPTED" not in {o["s"] for o in old}
    used = controller.worker.run(lambda c: repo.one(c, "MATCH (c:Commitment {run: $r, status: 'ACCEPTED'})-[a:COMMITMENT_ALLOCATES_RESOURCE]->"
                                                       "(l:InventoryLot {key: 'L-INS-N'}) RETURN sum(a.qty) AS q", {"r": run2}))
    assert used["q"] <= 25
    caused = controller.worker.run(lambda c: repo.one(c, "MATCH (e:Event {type: 'CHAOS_INJECTED'})-[:EVENT_CAUSED_CONFLICT]->(x:Conflict {run: $r}) "
                                                         "RETURN count(x) AS n", {"r": run2}))
    assert caused["n"] > 0, "conflicts in the replan are linked to the disruption that caused them"
    from impossible.graph.queries import CATALOG
    for q in CATALOG:  # every inspector query is valid Cypher in Relate
        controller.worker.run(lambda c, q=q: repo.rows(c, q.cypher, {"sid": sid, "run": run2}))


def test_infeasible_then_authorized_change_becomes_feasible(controller):
    sid = "impossible-deadline"
    run_to_end(controller, sid)
    out = controller.inject(sid, "increase_budget", None, 600, "board authorizes +$600")
    a = controller.wait(sid)
    assert a.result["outcome"] == "FEASIBLE"
    dec = controller.worker.run(lambda c: repo.get_decision(c, out["replan_run"]))
    assert dec["costs"]["spend"] <= 3200 + 300


def test_events_are_ordered_and_restart_safe(db_path):
    c = Controller(db_path)
    c.ensure_seeded()
    run, _ = run_to_end(c, "last-truck")
    evs = c.worker.run(lambda cn: repo.list_events(cn, "last-truck"))
    c.close()
    c2 = Controller(db_path)
    evs2 = c2.worker.run(lambda cn: repo.list_events(cn, "last-truck"))
    dec = c2.worker.run(lambda cn: repo.get_decision(cn, run))
    c2.close()
    seqs = [e["seq"] for e in evs]
    assert seqs == sorted(seqs) == list(range(1, len(seqs) + 1))
    assert [e["id"] for e in evs] == [e["id"] for e in evs2]
    assert dec["outcome"] == "FEASIBLE"


def test_disruption_during_negotiation_forces_stale_replan(controller):
    sid = "last-truck"
    run1 = controller.start(sid, pace=0.15)
    time.sleep(0.6)
    controller.inject(sid, "reduce_budget", None, 50, "budget trim", auto_replan=True)
    a = controller.wait(sid)
    r1 = controller.worker.run(lambda c: repo.get_run(c, run1))
    assert r1["outcome"] == "STALE"
    for _ in range(200):
        runs = controller.worker.run(lambda c: repo.list_runs(c, sid))
        if len(runs) > 1 and runs[-1]["status"] == "COMMITTED":
            break
        time.sleep(0.1)
    assert runs[-1]["trigger"].startswith("auto-replan") and runs[-1]["status"] == "COMMITTED"
    assert runs[-1]["scenario_version"] == 2


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "api.rl"))
    with TestClient(app) as cl:
        yield cl


def test_api_contract(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    ready = client.get("/api/v1/ready").json()
    assert ready["ready"] and ready["storage"].startswith("file-backed")
    assert len(client.get("/api/v1/scenarios").json()) == 3
    r = client.post("/api/v1/scenarios/last-truck/runs", json={"pace": 0})
    assert r.status_code == 200
    key = r.json()["key"]
    for _ in range(300):
        evs = client.get(f"/api/v1/scenarios/last-truck/runs/{key}/events").json()
        if evs and evs[-1]["type"] == "RUN_COMPLETED":
            break
        time.sleep(0.05)
    d = client.get(f"/api/v1/scenarios/last-truck/runs/{key}/decision").json()
    assert d["outcome"] == "FEASIBLE" and d["explanation"]["why_feasible"]
    g = client.get(f"/api/v1/scenarios/last-truck/graph?run={key}").json()
    ids = {n["id"] for n in g["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])
    q = client.post("/api/v1/queries/invariant-check/run", json={"sid": "last-truck", "run": key}).json()
    assert q["rows"] == []
    assert client.get(f"/api/v1/scenarios/last-truck/runs/{key}/events").json()[0]["type"] == "PHASE"
    early = client.get(f"/api/v1/scenarios/last-truck/graph?run={key}&at_seq=8").json()
    assert len(early["nodes"]) < len(g["nodes"]), "time-travel snapshot reflects persisted history"


def test_api_rejects_invalid_input(client):
    assert client.get("/api/v1/scenarios/nope/state").status_code == 404
    assert client.get("/api/v1/scenarios/last-truck/runs/run-1;DROP/events").status_code in (400, 404)
    assert client.get("/api/v1/scenarios/last-truck/runs/abc/events").status_code == 400
    assert client.post("/api/v1/scenarios/last-truck/chaos", json={"kind": "explode"}).status_code == 422
    assert client.post("/api/v1/scenarios/last-truck/chaos", json={"kind": "remove_truck", "target": "T9"}).status_code == 400
    assert client.post("/api/v1/scenarios/last-truck/chaos", json={"kind": "remove_truck", "target": "T1'}) DELETE"}).status_code == 422
    assert client.post("/api/v1/queries/unknown/run", json={"sid": "last-truck"}).status_code == 404
    assert client.post("/api/v1/scenarios/last-truck/runs", json={"mode": "llm"}).status_code in (400, 200)
    assert client.get("/api/v1/nodes/<script>").status_code == 400
