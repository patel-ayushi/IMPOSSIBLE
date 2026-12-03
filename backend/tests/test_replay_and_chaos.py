"""Replay never leaks future state; disruptions flag, diff and explain the recovery from recorded data."""

from impossible.agents.policies import AGENTS
from impossible.domain.models import world_from_spec
from impossible.domain.scenarios import SCENARIOS
from impossible.graph import repository as repo

from tests.conftest import run_to_end


def _node(snap, key, label):
    return next(n for n in snap["nodes"] if n["label"] == label and n["props"].get("key") == key)


def _explanation(c, run):
    import json
    r = c.worker.run(lambda cn: repo.one(cn, "MATCH (d:Decision {run: $r}) RETURN d.explanation AS e", {"r": run}))
    return json.loads(r["e"])


def _events(c, sid, etype):
    return [e for e in c.worker.run(lambda cn: repo.list_events(cn, sid)) if e["type"] == etype]


def test_time_travel_restores_resource_values_before_a_disruption(controller):
    sid = "vanishing-inventory"
    run1, _ = run_to_end(controller, sid)
    last_seq_before = max(e["seq"] for e in controller.worker.run(lambda c: repo.list_events(c, sid)))
    controller.inject(sid, "reduce_inventory", "L-INS-N", 45, "cold-room failure", auto_replan=False)
    controller.inject(sid, "remove_truck", "T2", 0, "reefer lost", auto_replan=False)
    live = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1))
    past = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1, last_seq_before))
    assert _node(live, "L-INS-N", "InventoryLot")["props"]["qty"] == _node(past, "L-INS-N", "InventoryLot")["props"]["qty"] - 45
    assert _node(live, "T2", "Truck")["props"]["active"] is False
    assert _node(past, "T2", "Truck")["props"]["active"] is True, "replay must not show a future breakdown"
    # between the two disruptions: the lot is already reduced, the truck is still in service
    chaos = _events(controller, sid, "CHAOS_INJECTED")
    mid = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1, chaos[0]["seq"]))
    assert _node(mid, "L-INS-N", "InventoryLot")["props"]["qty"] == _node(live, "L-INS-N", "InventoryLot")["props"]["qty"]
    assert _node(mid, "T2", "Truck")["props"]["active"] is True
    assert chaos[0]["payload"]["before"]["qty"] - chaos[0]["payload"]["after"]["qty"] == 45
    assert all("prop_log" not in n["props"] for n in live["nodes"])


def test_disruption_flags_affected_commitments_and_explains_old_vs_new(controller):
    sid = "vanishing-inventory"
    run1, _ = run_to_end(controller, sid)
    out = controller.inject(sid, "reduce_inventory", "L-INS-N", 45, "cold-room failure")
    impact = _events(controller, sid, "IMPACT_ANALYSIS")[-1]
    # flagged at risk in the old agreement from the impact event onwards (and not before it)
    now = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1, impact["seq"]))
    before = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1, impact["seq"] - 1))
    risky = {n["props"]["ckey"] for n in now["nodes"] if n["props"].get("at_risk")}
    assert risky and risky <= set(out["impacted_keys"]) and "RESERVE:O1:L-INS-N" in risky
    assert not any(n["props"].get("at_risk") for n in before["nodes"])
    a = controller.wait(sid)
    assert a.error is None and a.result["outcome"] == "FEASIBLE"
    run2 = out["replan_run"]
    started = next(e for e in _events(controller, sid, "RUN_STARTED") if e["run"] == run2)
    assert started["payload"]["cause_event"] == out["event"]["id"]
    x = _explanation(controller, run2)
    ac = x["after_chaos"]
    assert ac["events"][0]["seq"] == out["event"]["seq"], "explains the disruption that caused this run"
    assert ac["previous_plan"] and ac["new_plan"] and ac["previous_plan"] != ac["new_plan"]
    changed_agents = {k for k, v in ac["agent_changes"].items() if v}
    assert "VAULT" in changed_agents, "the reservation on the damaged lot had to change"
    # once superseded, the old commitments are no longer shown as at risk (they are history)
    live_old = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1))
    assert not any(n["props"].get("at_risk") for n in live_old["nodes"])


def test_headline_says_covered_not_delivered_and_states_the_budget_cap(controller):
    run, _ = run_to_end(controller, "last-truck")
    x = _explanation(controller, run)
    assert "delivered" not in x["headline"] and "covers 3 of 3" in x["headline"]
    b = x["budget"]
    assert b["max_permitted"] == b["base"] + b["contingency"] == 2100
    assert b["spend"] <= b["cap_for_this_plan"]


def test_agents_respond_to_deadline_and_budget_changes():
    base = world_from_spec(SCENARIOS["last-truck"])
    promise = {d.order: d for d in AGENTS["PULSE"].propose(base) if d.kind == "PROMISE"}
    moved = world_from_spec(SCENARIOS["last-truck"])
    moved.orders["O1"].due -= 45
    promise2 = {d.order: d for d in AGENTS["PULSE"].propose(moved) if d.kind == "PROMISE"}
    assert promise2["O1"].description != promise["O1"].description, "PULSE promises the new deadline"
    atlas = [d for d in AGENTS["ATLAS"].propose(moved) if d.kind == "TRANSPORT" and d.order == "O1"]
    assert atlas and atlas[0].end is not None
    # LEDGER reviews each request against the per-request limit: a lower limit changes its funding decisions
    from impossible.domain.commitments import plan_to_drafts  # noqa: F401  (import check)
    reqs = [d for code in ("ATLAS", "NOVA") for d in AGENTS[code].propose(base) if d.cost > 0]
    strict = world_from_spec(SCENARIOS["last-truck"])
    strict.budget.approval_limit = 50
    ev_base = {f.evidence for f in AGENTS["LEDGER"].propose_funding(base, reqs)}
    ev_strict = {f.evidence for f in AGENTS["LEDGER"].propose_funding(strict, reqs)}
    assert ev_base != ev_strict and any(e.startswith("ABOVE") for e in ev_strict)


def test_replay_before_execution_does_not_show_orders_delivered(controller):
    run, _ = run_to_end(controller, "last-truck")
    before = max(e["seq"] for e in controller.worker.run(lambda c: repo.list_events(c, "last-truck")))
    controller.fulfill("last-truck", run.split("/")[-1])
    live = controller.worker.run(lambda c: repo.graph_snapshot(c, "last-truck", run))
    past = controller.worker.run(lambda c: repo.graph_snapshot(c, "last-truck", run, before))
    assert {n["props"].get("status") for n in live["nodes"] if n["label"] == "CustomerOrder"} == {"DELIVERED"}
    assert "DELIVERED" not in {n["props"].get("status") for n in past["nodes"] if n["label"] == "CustomerOrder"}
    assert "FULFILLED" not in {n["props"]["status"] for n in past["nodes"] if n["label"] == "Commitment"}


def test_conflict_edges_do_not_appear_before_their_conflict_is_detected(controller):
    run, _ = run_to_end(controller, "last-truck")
    evs = controller.worker.run(lambda c: repo.list_events(c, "last-truck", run))
    persisted = next(e for e in evs if e["type"] == "PERSISTED")["seq"]
    early = controller.worker.run(lambda c: repo.graph_snapshot(c, "last-truck", run, persisted))
    live = controller.worker.run(lambda c: repo.graph_snapshot(c, "last-truck", run))
    assert any(e["type"] == "COMMITMENT_CONFLICTS_WITH" for e in live["edges"])
    assert not any(e["type"] == "COMMITMENT_CONFLICTS_WITH" for e in early["edges"]), "no red edges before detection"


def test_relaxations_flag_nothing_at_risk_and_deadline_window_is_time_travelled(controller):
    sid = "last-truck"
    run1, _ = run_to_end(controller, sid)
    controller.inject(sid, "add_inventory", "L-FRZ-1", 10, "restock", auto_replan=False)
    impact = _events(controller, sid, "IMPACT_ANALYSIS")[-1]
    assert impact["payload"]["positive"] is True and impact["payload"]["at_risk_keys"] == []
    snap = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1))
    assert not any(n["props"].get("at_risk") for n in snap["nodes"])
    # deadline change: the order and its DeliveryWindow both get history
    before_seq = impact["seq"]
    controller.inject(sid, "advance_deadline", "O1", 20, "earlier", auto_replan=False)
    win = lambda s: controller.worker.run(lambda c: repo.one(
        c, "MATCH (:CustomerOrder {id: 'last-truck/O1'})-[:HAS_WINDOW]->(w) RETURN w.id AS id", {}))
    wid = win(None)["id"]
    past = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1, before_seq))
    now = controller.worker.run(lambda c: repo.graph_snapshot(c, sid, run1))
    pw = next((n for n in past["nodes"] if n["id"] == wid), None)
    nw = next((n for n in now["nodes"] if n["id"] == wid), None)
    if pw and nw:  # the window node is part of the snapshot
        assert pw["props"]["due"] == nw["props"]["due"] + 20
    log = controller.worker.run(lambda c: repo.one(c, "MATCH (w {id: $id}) RETURN w.prop_log AS l", {"id": wid}))
    assert log["l"] and any("|due|" in e for e in log["l"])


def test_prop_log_restores_the_earliest_value_on_ties():
    # two changes of one property at the same event seq: the value before the event is the first one recorded
    snap_props = {"prop_log": ["5|status|\"OPEN\"", "5|status|\"DELIVERED\""], "status": "X"}
    import impossible.graph.repository as r
    class FakeConn:  # graph_snapshot only needs rows(); exercise the undo logic directly through it
        pass
    nodes = [{"id": "s/O1", "labels": ["CustomerOrder"], "props": dict(snap_props)}]
    orig = r.rows
    try:
        r.rows = lambda conn, q, params=None: nodes if "labels(n)" in q else []
        out = r.graph_snapshot(FakeConn(), "s", None, 4)
    finally:
        r.rows = orig
    assert out["nodes"][0]["props"]["status"] == "OPEN"


def test_deadline_and_priority_mutations_write_the_new_value_everywhere(controller):
    sid = "last-truck"
    controller.inject(sid, "advance_deadline", "O1", 20, "earlier", auto_replan=False)
    r = controller.worker.run(lambda c: repo.one(
        c, "MATCH (o:CustomerOrder {id: 'last-truck/O1'})-[:HAS_WINDOW]->(w) RETURN o.due AS od, w.due AS wd, w.latest AS wl, o.max_ext AS mx", {}))
    assert r["od"] == r["wd"] == 220 and r["wl"] == 220 + r["mx"]
    controller.inject(sid, "raise_priority", "O2", 0, "escalate", auto_replan=False)   # high -> critical
    o = controller.worker.run(lambda c: repo.one(c, "MATCH (o:CustomerOrder {id: 'last-truck/O2'}) RETURN o.priority AS p, o.deferrable AS d", {}))
    assert o["p"] == "critical" and o["d"] is False
