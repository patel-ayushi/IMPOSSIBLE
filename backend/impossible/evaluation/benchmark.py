"""Head-to-head comparison: graph-coordinated IMPOSSIBLE vs the graph-free baseline.

Both sides get the same World, the same round-0 agent policies, the same
validator and the same round budget. IMPOSSIBLE runs the real LangGraph
workflow against a throwaway in-memory Relate store (so benchmarking never
touches the persistent demo store).
"""

from __future__ import annotations

import time

from impossible.domain.commitments import drafts_to_plan
from impossible.domain.models import Authorizations, ChaosPreset, ScenarioSpec, World
from impossible.evaluation.baseline import run_baseline
from impossible.graph import repository as repo
from impossible.sim.controller import Controller
from impossible.solver.validator import validate


def spec_from_world(world: World, key: str) -> ScenarioSpec:
    return ScenarioSpec(
        key=key, name=key, difficulty="Medium", tagline="benchmark", objective="benchmark", briefing=[],
        products=list(world.products.values()), warehouses=list(world.warehouses.values()),
        lots=list(world.lots.values()), suppliers=list(world.suppliers.values()), trucks=list(world.trucks.values()),
        routes=list(world.routes.values()), orders=list(world.orders.values()), budget=world.budget,
        horizon=world.horizon)


def _impossible_metrics(c: Controller, sid: str, run: str, wall_ms: float) -> dict:
    evs = c.worker.run(lambda cn: repo.list_events(cn, sid, run))
    count = lambda t: sum(1 for e in evs if e["type"] == t)  # noqa: E731
    dec = c.worker.run(lambda cn: repo.get_decision(cn, run)) or {}
    costs = dec.get("costs") or {}
    naive = next((e for e in evs if e["type"] in ("AGREEMENT_BLOCKED", "AGREEMENT_CHECK")), None)
    return {
        "outcome": dec.get("outcome"),
        "feasible": dec.get("outcome") == "FEASIBLE",
        "rounds": dec.get("rounds"),
        "initial_conflicts_graph": count("CONFLICT_DETECTED"),
        "initial_violations": len((naive or {}).get("payload", {}).get("violations", [])),
        "invalid_agreements_blocked": count("AGREEMENT_BLOCKED"),
        "counteroffers": count("COUNTEROFFER"),
        "counteroffers_rejected": count("COUNTEROFFER_REJECTED"),
        "unfulfilled_priority_orders": costs.get("unfulfilled_priority_orders"),
        "spend": costs.get("spend"),
        "objective": costs.get("objective"),
        "proven_infeasible": dec.get("outcome") == "INFEASIBLE",
        "blocking": dec.get("blocking"),
        "time_to_verified_decision_ms": round(wall_ms, 1),
        "agents_negotiating": sorted({a for e in evs if e["type"] == "PARTICIPANTS_SELECTED" for a in e["payload"]["participants"]}),
        "offers_total": count("COUNTEROFFER") + count("COUNTEROFFER_REJECTED"),
    }


def compare_world(world: World, chaos: ChaosPreset | None = None, label: str | None = None) -> dict:
    key = f"bench-{world.sid}"
    c = Controller(":memory:")
    try:
        c.worker.run(lambda cn: repo.seed_scenario(cn, spec_from_world(world, key)))
        from impossible.domain import scenarios as sc
        sc.SCENARIOS.setdefault(key, spec_from_world(world, key))  # allow the controller to start it
        t = time.perf_counter()
        run = c.start(key, pace=0.0)
        c.wait(key)
        imp = _impossible_metrics(c, key, run, (time.perf_counter() - t) * 1000)

        # ablation: identical system, but participants ignore the Relate blast radius
        c2 = Controller(":memory:")
        try:
            c2.worker.run(lambda cn: repo.seed_scenario(cn, spec_from_world(world, key)))
            t = time.perf_counter()
            run2 = c2.start(key, pace=0.0, graph_scoping=False)
            c2.wait(key)
            abl = _impossible_metrics(c2, key, run2, (time.perf_counter() - t) * 1000)
        finally:
            c2.close()

        b = run_baseline(world)
        base = {
            "outcome": "FEASIBLE" if b.feasible else "NO_VALID_AGREEMENT",
            "feasible": b.feasible, "rounds": b.rounds, "initial_violations": b.initial_violations,
            "invalid_agreements_blocked": b.invalid_agreements_blocked,
            "unfulfilled_priority_orders": b.costs["unfulfilled_priority_orders"] if b.costs else None,
            "spend": b.costs["spend"] if b.costs else None, "objective": b.costs["objective"] if b.costs else None,
            "proven_infeasible": False, "time_to_verified_decision_ms": round(b.wall_ms, 1), "log": b.log[-12:],
        }
        out = {"scenario": world.sid, "label": label or world.sid, "impossible": imp, "baseline": base,
               "ablation_no_graph_scoping": abl}

        # affected-commitment discovery after a disruption on the accepted plan
        if chaos is not None and imp["feasible"]:
            node_key = "budget" if chaos.kind in ("reduce_budget", "increase_budget") else chaos.target
            node_id = repo.gid(key, node_key)
            c.worker.run(lambda cn: repo.apply_chaos(cn, key, chaos.kind, node_id, chaos.amount or 0,
                                                     {"label": chaos.label, "kind": chaos.kind}))
            t = time.perf_counter()
            impact = c.worker.run(lambda cn: repo.impact_from_node(cn, run, node_id))
            graph_ms = (time.perf_counter() - t) * 1000
            # baseline: no graph -> rescan every accepted commitment against the new state
            new_world = c.worker.run(lambda cn: repo.load_world(cn, key))
            accepted = c.worker.run(lambda cn: repo.drafts_for_run(cn, run, ["ACCEPTED"]))
            dec = c.worker.run(lambda cn: repo.get_decision(cn, run)) or {}
            t = time.perf_counter()
            plan = drafts_to_plan(new_world, accepted, Authorizations(**dec["plan"]["authorizations"]))
            violations = validate(new_world, plan)
            scan_ms = (time.perf_counter() - t) * 1000
            out["disruption"] = {
                "chaos": chaos.label,
                "graph": {"affected_commitments": len(impact["direct"]) + len(impact["dependents"]),
                          "direct": len(impact["direct"]), "dependents": len(impact["dependents"]),
                          "orders": impact["orders"], "agents": impact["agents"], "ms": round(graph_ms, 2),
                          "returns_dependency_chain": True},
                "baseline_rescan": {"commitments_examined": len(accepted), "violations_found": len(violations),
                                    "ms": round(scan_ms, 2), "returns_dependency_chain": False,
                                    "orders": sorted({o for v in violations for o in v.orders})},
            }
        return out
    finally:
        from impossible.domain import scenarios as sc
        sc.SCENARIOS.pop(key, None)
        c.close()
