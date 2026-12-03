"""Simulation controller: owns the graph worker, active runs, chaos and replay."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from impossible.agents.llm import LLMAdapter
from impossible.domain.models import ChaosPreset
from impossible.domain.scenarios import SCENARIOS
from impossible.graph import repository as repo
from impossible.graph.worker import GraphWorker
from impossible.negotiation.orchestrator import RunContext, run_negotiation
from impossible.sim.events import Cancelled, EventBus, Gate
from impossible.solver.validator import validate

log = logging.getLogger("impossible.controller")

CHAOS_TARGET_LABEL = {
    "remove_truck": "Truck", "restore_truck": "Truck", "reduce_inventory": "InventoryLot",
    "add_inventory": "InventoryLot", "reduce_budget": "Budget", "increase_budget": "Budget",
    "advance_deadline": "CustomerOrder", "extend_deadline": "CustomerOrder", "delay_supplier": "Supplier",
    "raise_priority": "CustomerOrder",
}


@dataclass
class ActiveRun:
    sid: str
    run: str
    thread: threading.Thread
    gate: Gate
    mode: str
    started: float
    result: dict | None = None
    error: str | None = None


POSITIVE_CHAOS = {"restore_truck", "add_inventory", "increase_budget", "extend_deadline"}


class Controller:
    def __init__(self, db_path: str | Path, pace: float = 0.0):
        self.db_path = str(db_path)
        self.worker = GraphWorker(self.db_path)
        self.bus = EventBus()
        self.pace = pace
        self.active: dict[str, ActiveRun] = {}
        self._lock = threading.Lock()
        self.llm = LLMAdapter()
        self.worker.run(repo.init_schema)
        self.recovered = self.worker.run(repo.recover_interrupted_runs)
        if self.recovered:
            log.warning("closed %d interrupted run(s) after restart", len(self.recovered))

    # ------------------------------------------------------------ scenarios

    def ensure_seeded(self) -> None:
        for key, spec in SCENARIOS.items():
            if not self.worker.run(lambda c, k=key: repo.scenario_exists(c, k)):
                self.worker.run(lambda c, s=spec: repo.seed_scenario(c, s))

    def initialize(self, sid: str) -> dict:
        spec = SCENARIOS[sid]
        with self._lock:
            self.cancel(sid)
            if self.is_running(sid):
                raise RuntimeError("the running negotiation did not stop in time; retry the reset")
            counts = self.worker.run(lambda c: repo.seed_scenario(c, spec))
        ev = self.worker.run(lambda c: repo.emit_event(c, sid, None, "SCENARIO_INITIALIZED",
                                                      f"{spec.name} seeded into Relate ({counts['nodes']} nodes, "
                                                      f"{counts['relationships']} relationships)", payload=counts))
        self.bus.publish(sid, ev)
        return counts

    def is_running(self, sid: str) -> bool:
        a = self.active.get(sid)
        return bool(a and a.thread.is_alive())

    # ------------------------------------------------------------ runs

    def start(self, sid: str, mode: str = "policy", trigger: str = "manual", parent: str | None = None,
              impacted: set[str] | None = None, pace: float | None = None, max_rounds: int = 6,
              cause_event: str | None = None, graph_scoping: bool = True) -> str:
        if sid not in SCENARIOS:
            raise KeyError(sid)
        with self._lock:
            if self.is_running(sid):
                raise RuntimeError("a negotiation is already running for this scenario")
            if not self.worker.run(lambda c: repo.scenario_exists(c, sid)):
                self.worker.run(lambda c: repo.seed_scenario(c, SCENARIOS[sid]))
            if (self.worker.run(lambda c: repo.scenario_summary(c, sid)) or {}).get("status") == "FULFILLED":
                raise RuntimeError("this scenario's plan was already executed (FULFILLED); reset to start a new shift")
            if mode == "llm" and not self.llm.configured():
                raise ValueError("LLM mode requires ANTHROPIC_API_KEY; use policy mode")
            world = self.worker.run(lambda c: repo.load_world(c, sid))
            run = self.worker.run(lambda c: repo.create_run(c, sid, mode, trigger, parent, world.version))
            gate = Gate(self.pace if pace is None else pace)
            ctx = RunContext(worker=self.worker, sid=sid, run=run, mode=mode, trigger=trigger, gate=gate,
                             publish=lambda ev: self.bus.publish(sid, ev), parent_run=parent,
                             impacted=impacted or set(), max_rounds=max_rounds, cause_event=cause_event,
                             graph_scoping=graph_scoping,
                             llm=LLMAdapter() if mode == "llm" else None)
            active = ActiveRun(sid=sid, run=run, thread=None, gate=gate, mode=mode, started=time.time())  # type: ignore[arg-type]

            def target() -> None:
                try:
                    active.result = run_negotiation(ctx)
                    if active.result.get("outcome") == "STALE":
                        self._auto_replan(sid, mode, "stale state after disruption")
                    elif ctx.world is not None and not gate.cancelled:
                        # a disruption landed after the decision was written: the decision is already outdated
                        now = self.worker.run(lambda c: (repo.scenario_summary(c, sid) or {}).get("version"))
                        if now is not None and now != ctx.world.version:
                            self._emit(sid, run, "RUN_OUTDATED", f"State changed (v{ctx.world.version} -> v{now}) "
                                                                 "while this run finished; replanning")
                            self._auto_replan(sid, mode, "state changed during completion")
                except Cancelled:
                    self.worker.run(lambda c: repo.one(c, "MATCH (r:NegotiationRun {id: $run}) WHERE r.status = 'RUNNING' "
                                                          "SET r.status = 'CANCELLED', r.outcome = 'CANCELLED' RETURN r.id AS id",
                                                       {"run": run}))
                    self._emit(sid, run, "RUN_CANCELLED", "Negotiation cancelled")
                except Exception as e:  # pragma: no cover - surfaced to UI
                    log.exception("run failed")
                    active.error = f"{type(e).__name__}: {e}"
                    try:
                        self.worker.run(lambda c: repo.set_run(c, run, status="FAILED", outcome="ERROR", error=active.error))
                        self._emit(sid, run, "RUN_FAILED", f"Run failed: {active.error}")
                    except Exception:
                        pass

            th = threading.Thread(target=target, name=f"negotiation-{run}", daemon=True)
            active.thread = th
            self.active[sid] = active
            th.start()
            return run

    def _auto_replan(self, sid: str, mode: str, why: str) -> None:
        def later() -> None:
            for _ in range(100):
                if not self.is_running(sid):
                    break
                time.sleep(0.05)
            try:
                self.start(sid, mode=mode, trigger=f"auto-replan: {why}", parent=self._latest_committed(sid))
            except Exception as e:  # pragma: no cover
                log.warning("auto replan failed: %s", e)
        threading.Thread(target=later, daemon=True).start()

    def _latest_committed(self, sid: str) -> str | None:
        return self.worker.run(lambda c: repo.one(
            c, "MATCH (r:NegotiationRun {sid: $sid, status: 'COMMITTED', outcome: 'FEASIBLE'}) RETURN r.id AS id "
               "ORDER BY r.n DESC LIMIT 1", {"sid": sid}) or {}).get("id")

    def _emit(self, sid: str, run: str | None, etype: str, summary: str, payload: dict | None = None) -> dict:
        ev = self.worker.run(lambda c: repo.emit_event(c, sid, run, etype, summary, None, payload))
        self.bus.publish(sid, ev)
        return ev

    def wait(self, sid: str, timeout: float = 120.0) -> ActiveRun | None:
        a = self.active.get(sid)
        if a:
            a.thread.join(timeout)
        return a

    def control(self, sid: str, action: str) -> dict:
        a = self.active.get(sid)
        if not a or not a.thread.is_alive():
            raise RuntimeError("no running negotiation")
        {"pause": a.gate.pause, "resume": a.gate.resume, "step": a.gate.step}[action]()
        return {"run": a.run, "mode": a.gate.mode}

    def cancel(self, sid: str) -> None:
        a = self.active.get(sid)
        if a and a.thread.is_alive():
            a.gate.cancel()
            a.thread.join(10)

    # ------------------------------------------------------------ chaos

    def inject(self, sid: str, kind: str, target: str | None, amount: int | None, label: str | None = None,
               auto_replan: bool = True, mode: str = "policy") -> dict:
        if kind not in repo.CHAOS_MUTATIONS:
            raise ValueError(f"unknown chaos kind {kind}")
        node_key = "budget" if CHAOS_TARGET_LABEL[kind] == "Budget" else target
        if not node_key:
            raise ValueError("target required")
        node_id = repo.gid(sid, node_key)
        exists = self.worker.run(lambda c: repo.one(c, f"MATCH (n:{CHAOS_TARGET_LABEL[kind]} {{id: $id}}) RETURN n.id AS id",
                                                   {"id": node_id}))
        if not exists:
            raise ValueError(f"target {node_key} is not a {CHAOS_TARGET_LABEL[kind]} in {sid}")
        amount = int(amount or 0)
        if amount < 0 or amount > 100_000:
            raise ValueError("amount out of range")
        with self._lock:  # serialized with fulfill/reset; the FULFILLED guard is enforced inside the transaction
            res = self.worker.run(lambda c: repo.apply_chaos(c, sid, kind, node_id, amount,
                                                             {"label": label or kind, "kind": kind, "target": node_key,
                                                              "amount": amount}))
        self.bus.publish(sid, res["event"])
        # impact analysis over the current agreement
        base_run = self._latest_committed(sid)
        impact: dict = {"direct": [], "dependents": [], "orders": [], "agents": [], "query_ms": 0}
        impacted_keys: set[str] = set()
        invalid: list[dict] = []
        if base_run:
            impact = self.worker.run(lambda c: repo.impact_from_node(c, base_run, node_id))
            ids = impact["direct"] + impact["dependents"]
            if ids:
                keys = self.worker.run(lambda c: repo.rows(c, "UNWIND $ids AS i MATCH (c:Commitment {id: i}) RETURN c.ckey AS k",
                                                           {"ids": ids}))
                impacted_keys = {k["k"] for k in keys}
            world = self.worker.run(lambda c: repo.load_world(c, sid))
            from impossible.domain.commitments import drafts_to_plan
            from impossible.domain.models import Authorizations
            accepted = self.worker.run(lambda c: repo.drafts_for_run(c, base_run, ["ACCEPTED"]))
            dec = self.worker.run(lambda c: repo.get_decision(c, base_run)) or {}
            auth = Authorizations(**dec.get("plan", {}).get("authorizations", {})) if dec.get("plan") else None
            plan = drafts_to_plan(world, accepted, auth)
            invalid = [v.model_dump() for v in validate(world, plan)]
            # an order whose promise is no longer satisfiable: include all its commitments
            for v in invalid:
                for o in v.get("orders", []):
                    impacted_keys |= {d.key for d in accepted if d.order == o and d.kind != "FUND"}
        summary = (f"Graph traversal from {node_key}: {len(impact['direct'])} direct and {len(impact['dependents'])} "
                   f"dependent commitments affected; {len(invalid)} accepted assumption(s) now invalid")
        # A relaxation (more stock, budget, time or trucks) breaks nothing: its affected commitments are reopened for
        # renegotiation (they may improve) but only commitments the validator shows are now invalid are "at risk".
        positive = kind in POSITIVE_CHAOS
        at_risk = sorted(impacted_keys) if not positive else sorted(
            {k for v in invalid for o in v.get("orders", []) for k in impacted_keys if o in k.split(":")})
        payload = {**impact, "node": node_id, "node_key": node_key, "invalid": invalid,
                   "impacted_keys": sorted(impacted_keys), "at_risk_keys": at_risk, "positive": positive,
                   "base_run": base_run, "cypher": repo.IMPACT_FROM_NODE, "cause_event": res["event"]["id"]}
        ev = self.worker.run(lambda c: repo.record_impact(c, sid, base_run, at_risk, summary, payload))
        self.bus.publish(sid, ev)
        out = {"event": res["event"], "version": res["version"], "impact": impact, "invalid": invalid,
               "impacted_keys": sorted(impacted_keys), "replan_run": None}
        if auto_replan:
            if self.is_running(sid):
                out["note"] = "running negotiation will be refused at commit (stale version) and replanned"
            else:
                try:
                    out["replan_run"] = self.start(sid, mode=mode, trigger=f"disruption: {label or kind}",
                                                   parent=base_run, impacted=impacted_keys, cause_event=res["event"]["id"])
                except RuntimeError:  # another run started in between; it will be refused as stale and replanned
                    out["note"] = "a negotiation started concurrently; it will detect the new state version and replan"
        return out

    # ------------------------------------------------------------ fulfillment & integrity

    def _accepted_plan(self, sid: str, run: str):
        from impossible.domain.commitments import drafts_to_plan
        from impossible.domain.models import Authorizations
        world = self.worker.run(lambda c: repo.load_world(c, sid))
        accepted = self.worker.run(lambda c: repo.drafts_for_run(c, run, ["ACCEPTED", "FULFILLED"]))
        dec = self.worker.run(lambda c: repo.get_decision(c, run)) or {}
        auth = Authorizations(**dec["plan"]["authorizations"]) if dec.get("plan") else None
        return world, drafts_to_plan(world, accepted, auth), dec

    def fulfill(self, sid: str, run_key: str) -> dict:
        """Execute the current agreement: every ACCEPTED commitment becomes FULFILLED (after re-validation)."""
        run = repo.gid(sid, run_key)
        with self._lock:
            if self.is_running(sid):
                raise RuntimeError("a negotiation is running; wait for it to finish")
            summary = self.worker.run(lambda c: repo.scenario_summary(c, sid)) or {}
            r = self.worker.run(lambda c: repo.get_run(c, run)) or {}
            if summary.get("status") == "FULFILLED":
                raise repo.LifecycleError("this scenario's plan has already been executed (reset to start a new shift)")
            if r.get("status") != "COMMITTED" or r.get("outcome") != "FEASIBLE":
                raise repo.LifecycleError("only a verified agreement can be fulfilled")
            if r.get("scenario_version") != summary.get("version"):
                raise repo.StaleStateError(f"state changed since this agreement (v{r.get('scenario_version')} -> "
                                           f"v{summary.get('version')}); renegotiate first")
            world, plan, dec = self._accepted_plan(sid, run)
            violations = validate(world, plan)
            if violations:
                raise repo.LifecycleError("the accepted plan no longer satisfies current constraints: "
                                          + "; ".join(v.detail for v in violations[:3]))
            res = self.worker.run(lambda c: repo.fulfill_agreement(c, sid, run))
            self.bus.publish(sid, res["event"])
        return {k: v for k, v in res.items() if k != "event"}

    def integrity(self, sid: str) -> dict:
        """Independent checks that the persisted state holds at most one valid agreement for the current version."""
        checks = []
        summary = self.worker.run(lambda c: repo.scenario_summary(c, sid)) or {}
        acc = self.worker.run(lambda c: repo.accepted_runs(c, sid))
        checks.append({"name": "At most one accepted agreement per scenario", "ok": len(acc) <= 1,
                       "detail": f"{len(acc)} run(s) hold ACCEPTED/FULFILLED commitments: "
                                 + (", ".join(a["run"].split("/")[-1] for a in acc) or "none")})
        orphan = [a for a in acc if a["run_status"] != "COMMITTED"]
        checks.append({"name": "Accepted commitments belong to a committed run", "ok": not orphan,
                       "detail": "ok" if not orphan else f"orphaned: {[a['run'] for a in orphan]}"})
        current = {"run": None, "fresh": None}
        if acc:
            a = acc[-1]
            run = a["run"]
            dec = self.worker.run(lambda c: repo.get_decision(c, run)) or {}
            fresh = a["version"] == summary.get("version") or summary.get("status") == "FULFILLED"
            current = {"run": run, "fresh": fresh}
            checks.append({"name": "Agreement was negotiated against the current state version", "ok": fresh,
                           "detail": f"agreement v{a['version']}, state v{summary.get('version')}"
                                     + (" (plan executed - fulfillment closes the shift)" if summary.get("status") == "FULFILLED"
                                        else "" if fresh else " - a disruption is pending replanning")})
            cy = self.worker.run(lambda c: repo.detect_conflicts(c, sid, run, ["ACCEPTED", "FULFILLED"],
                                                                 contingency=bool(dec.get("contingency"))))
            checks.append({"name": "Cypher conflict queries over the agreement return 0 rows", "ok": not cy,
                           "detail": f"{len(cy)} conflict row(s)" + (": " + cy[0]["detail"] if cy else "")})
            if summary.get("status") != "FULFILLED":
                world, plan, _ = self._accepted_plan(sid, run)
                vs = validate(world, plan)
                checks.append({"name": "Independent validator accepts the agreement against current state",
                               "ok": not vs, "detail": f"{len(vs)} violation(s)" + (": " + vs[0].detail if vs else "")})
        else:
            checks.append({"name": "Agreement exists", "ok": True, "detail": "no agreement yet (nothing to violate)"})
        statuses = self.worker.run(lambda c: repo.rows(c, "MATCH (c:Commitment {sid: $sid}) RETURN c.status AS s, count(*) AS n "
                                                          "ORDER BY s", {"sid": sid}))
        return {"ok": all(c["ok"] for c in checks if c["name"] != "Agreement was negotiated against the current state version"),
                "checks": checks, "current": current, "version": summary.get("version"),
                "scenario_status": summary.get("status"), "commitment_status_counts": statuses}

    def presets(self, sid: str) -> list[ChaosPreset]:
        return SCENARIOS[sid].chaos_presets

    def close(self) -> None:
        for sid in list(self.active):
            self.cancel(sid)
        self.worker.close()
