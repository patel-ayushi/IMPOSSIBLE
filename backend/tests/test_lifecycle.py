"""FULFILLED lifecycle, single-agreement integrity, restart recovery."""

import pytest
from fastapi.testclient import TestClient

from impossible.api.app import create_app
from impossible.graph import repository as repo
from impossible.sim.controller import Controller

from tests.conftest import run_to_end


def statuses(c, run):
    return {r["s"]: r["n"] for r in c.worker.run(lambda cn: repo.rows(
        cn, "MATCH (x:Commitment {run: $r}) RETURN x.status AS s, count(*) AS n", {"r": run}))}


def test_fulfill_executes_the_current_agreement(controller):
    run, _ = run_to_end(controller, "last-truck")
    accepted = statuses(controller, run)["ACCEPTED"]
    res = controller.fulfill("last-truck", run.split("/")[-1])
    st = statuses(controller, run)
    assert st.get("FULFILLED") == accepted == res["fulfilled_commitments"] and "ACCEPTED" not in st
    assert {d["order"] for d in res["delivered"]} == {"O1", "O2", "O3"}
    orders = controller.worker.run(lambda c: repo.rows(c, "MATCH (o:CustomerOrder {sid: 'last-truck'}) RETURN o.status AS s"))
    assert {o["s"] for o in orders} == {"DELIVERED"}
    s = controller.worker.run(lambda c: repo.scenario_summary(c, "last-truck"))
    assert s["status"] == "FULFILLED"
    log = controller.worker.run(lambda c: repo.one(c, "MATCH (x:Commitment {run: $r, status: 'FULFILLED'}) RETURN x.status_log AS l LIMIT 1", {"r": run}))
    assert log["l"][-1].endswith(":FULFILLED")
    # terminal: no second fulfillment, no new negotiation or disruption until reset
    with pytest.raises(repo.LifecycleError):
        controller.fulfill("last-truck", run.split("/")[-1])
    with pytest.raises(RuntimeError):
        controller.start("last-truck", pace=0)
    with pytest.raises(RuntimeError):
        controller.inject("last-truck", "remove_truck", "T1", 0)
    assert controller.integrity("last-truck")["ok"]
    controller.initialize("last-truck")  # reset reopens the shift
    run_to_end(controller, "last-truck")


def test_fulfill_refused_after_a_disruption(controller):
    run, _ = run_to_end(controller, "last-truck")
    controller.inject("last-truck", "reduce_budget", None, 300, "cut", auto_replan=False)
    with pytest.raises(repo.StaleStateError):
        controller.fulfill("last-truck", run.split("/")[-1])
    assert "FULFILLED" not in statuses(controller, run)


def test_fulfill_refused_for_infeasible_or_old_runs(controller):
    run, _ = run_to_end(controller, "impossible-deadline")
    with pytest.raises(repo.LifecycleError):
        controller.fulfill("impossible-deadline", run.split("/")[-1])
    r1, _ = run_to_end(controller, "vanishing-inventory")
    r2, _ = run_to_end(controller, "vanishing-inventory")
    with pytest.raises(repo.LifecycleError):
        controller.fulfill("vanishing-inventory", r1.split("/")[-1])  # superseded by r2
    controller.fulfill("vanishing-inventory", r2.split("/")[-1])


def test_integrity_reports_single_fresh_agreement(controller):
    sid = "vanishing-inventory"
    run_to_end(controller, sid)
    out = controller.inject(sid, "reduce_inventory", "L-INS-N", 45, "cold room")
    controller.wait(sid)
    rep = controller.integrity(sid)
    assert rep["ok"], rep
    assert rep["current"]["run"] == out["replan_run"] and rep["current"]["fresh"]
    names = {c["name"]: c for c in rep["checks"]}
    assert names["At most one accepted agreement per scenario"]["ok"]
    # a disruption without replanning makes the agreement stale and the validator flags it
    controller.inject(sid, "reduce_inventory", "L-INS-S", 40, "south lost", auto_replan=False)
    rep = controller.integrity(sid)
    names = {c["name"]: c for c in rep["checks"]}
    assert not names["Agreement was negotiated against the current state version"]["ok"]
    assert not names["Independent validator accepts the agreement against current state"]["ok"]


def test_interrupted_runs_are_closed_on_restart(db_path):
    c = Controller(db_path)
    c.ensure_seeded()
    world = c.worker.run(lambda cn: repo.load_world(cn, "last-truck"))
    run = c.worker.run(lambda cn: repo.create_run(cn, "last-truck", "policy", "crash test", None, world.version))
    c.close()  # simulates a crash: the run node is still RUNNING
    c2 = Controller(db_path)
    try:
        assert run in c2.recovered
        r = c2.worker.run(lambda cn: repo.get_run(cn, run))
        assert r["status"] == "ABORTED" and r["outcome"] == "INTERRUPTED"
        evs = c2.worker.run(lambda cn: repo.list_events(cn, "last-truck", run))
        assert evs[-1]["type"] == "RUN_INTERRUPTED"
        run2, res = run_to_end(c2, "last-truck")
        assert res["outcome"] == "FEASIBLE"
    finally:
        c2.close()


def test_fulfill_and_integrity_api(tmp_path):
    import time
    with TestClient(create_app(str(tmp_path / "api.rl"))) as cl:
        key = cl.post("/api/v1/scenarios/last-truck/runs", json={"pace": 0}).json()["key"]
        for _ in range(300):
            evs = cl.get(f"/api/v1/scenarios/last-truck/runs/{key}/events").json()
            if evs and evs[-1]["type"] == "RUN_COMPLETED":
                break
            time.sleep(0.05)
        d = cl.get(f"/api/v1/scenarios/last-truck/runs/{key}/decision").json()
        ba = d["explanation"]["before_after"]
        assert ba["before_violations"] > 0 and ba["after_violations"] == 0 and len(ba["orders"]) == 3
        assert cl.get("/api/v1/scenarios/last-truck/integrity").json()["ok"]
        assert cl.post(f"/api/v1/scenarios/last-truck/runs/{key}/fulfill").status_code == 200
        assert cl.post(f"/api/v1/scenarios/last-truck/runs/{key}/fulfill").status_code == 409
        assert cl.post("/api/v1/scenarios/last-truck/runs/run-99/fulfill").status_code == 409
        assert cl.post("/api/v1/scenarios/last-truck/runs/bad/fulfill").status_code == 400


def test_chaos_after_fulfillment_is_refused_inside_the_transaction(controller):
    run, _ = run_to_end(controller, "last-truck")
    controller.fulfill("last-truck", run.split("/")[-1])
    before = controller.worker.run(lambda c: repo.scenario_summary(c, "last-truck"))["version"]
    with pytest.raises(repo.LifecycleError):  # direct repository call: the guard does not depend on the controller
        controller.worker.run(lambda c: repo.apply_chaos(c, "last-truck", "remove_truck", "last-truck/T1", 0, {"label": "x"}))
    t1 = controller.worker.run(lambda c: repo.one(c, "MATCH (t:Truck {id: 'last-truck/T1'}) RETURN t.active AS a"))
    assert t1["a"] is True
    assert controller.worker.run(lambda c: repo.scenario_summary(c, "last-truck"))["version"] == before
    assert controller.integrity("last-truck")["ok"]


def test_fulfillment_event_and_status_log_share_one_sequence_number(controller):
    run, _ = run_to_end(controller, "last-truck")
    controller.fulfill("last-truck", run.split("/")[-1])
    ev = [e for e in controller.worker.run(lambda c: repo.list_events(c, "last-truck", run)) if e["type"] == "PLAN_FULFILLED"]
    assert len(ev) == 1 and ev[0]["payload"]["fulfilled_commitments"] > 0
    logs = controller.worker.run(lambda c: repo.rows(c, "MATCH (x:Commitment {run: $r, status: 'FULFILLED'}) RETURN x.status_log AS l", {"r": run}))
    assert {l["l"][-1] for l in logs} == {f"{ev[0]['seq']}:FULFILLED"}


def test_valid_agreement_can_still_be_fulfilled_after_an_interrupted_run(db_path):
    c = Controller(db_path)
    c.ensure_seeded()
    run1, _ = run_to_end(c, "last-truck")
    world = c.worker.run(lambda cn: repo.load_world(cn, "last-truck"))
    c.worker.run(lambda cn: repo.create_run(cn, "last-truck", "policy", "crash", None, world.version))
    c.close()
    c2 = Controller(db_path)
    try:
        s = c2.worker.run(lambda cn: repo.scenario_summary(cn, "last-truck"))
        assert s["status"] == "AGREEMENT" and s["accepted_run"] == run1
        assert c2.fulfill("last-truck", run1.split("/")[-1])["fulfilled_commitments"] > 0
    finally:
        c2.close()
