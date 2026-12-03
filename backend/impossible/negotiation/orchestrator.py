"""LangGraph negotiation workflow.

    initialize_scenario -> load_graph_context -> generate_independent_proposals -> persist_proposals
      -> detect_conflicts -> validate_candidates -> evaluate_global_feasibility
            accept     -> commit_final_state
            infeasible -> commit_final_state
            unresolved -> commit_final_state
            improve    -> generate_counteroffers
            retry      -> analyze_dependencies -> select_negotiation_participants -> generate_counteroffers
                          -> validate_candidates -> evaluate_global_feasibility ...
      commit_final_state -> generate_explanation -> complete

Business state and events are persisted in Relate. LangGraph's own checkpoints
use LangGraph's InMemorySaver (Relate does not ship a LangGraph checkpointer).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from impossible.agents.llm import LLMAdapter
from impossible.agents.policies import AGENTS, PROFILES
from impossible.domain.commitments import (
    CommitmentDraft,
    drafts_to_plan,
    plan_to_drafts,
)
from impossible.domain.models import Plan, World
from impossible.graph import repository as repo
from impossible.graph.worker import GraphWorker
from impossible.negotiation.engine import in_scope, options_used, screen_option
from impossible.sim.events import Gate
from impossible.solver.cpsat import SolveRequest, solve
from impossible.solver.infeasibility import analyze, describe_group
from impossible.solver.options import Option, hold_options, option_kind, option_universe, owner_of, proposal_grants
from impossible.solver.validator import compute_costs, fmt_t, validate

PROPOSAL_ORDER = ("PULSE", "VAULT", "NOVA", "ATLAS")


class NegState(TypedDict, total=False):
    run: str
    round: int
    max_rounds: int
    enabled: list[str]
    held: list[str]
    scope_orders: list[str]
    scope_resources: list[str]
    participants: list[str]
    candidates: dict  # agent -> option ids to consider
    candidate: dict | None
    core: list[str]
    route: str
    improvement_rounds: int
    improvement_targets: list[str]
    new_offers: int
    rejected: list[str]
    outcome: str
    decision_id: str


@dataclass
class RunContext:
    worker: GraphWorker
    sid: str
    run: str
    mode: str  # policy | llm
    trigger: str
    gate: Gate
    publish: Callable[[dict], None]
    parent_run: str | None = None
    impacted: set[str] = field(default_factory=set)  # commitment keys invalidated by chaos
    cause_event: str | None = None  # CHAOS_INJECTED event that triggered this run
    graph_scoping: bool = True  # ablation switch: False ignores the Relate blast radius when choosing participants
    max_rounds: int = 6
    concessions_per_round: int = 2
    llm: LLMAdapter | None = None
    # filled during the run
    world: World | None = None
    proposal: Plan | None = None
    drafts: list[CommitmentDraft] = field(default_factory=list)
    options: dict[str, Option] = field(default_factory=dict)
    candidate_plan: Plan | None = None
    round_ids: dict[int, str] = field(default_factory=dict)
    offer_ids: dict[str, str] = field(default_factory=dict)  # option id -> CounterOffer node id
    rejected_offer_ids: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    t0: float = field(default_factory=time.perf_counter)

    def db(self, fn: Callable[[Any], Any]) -> Any:
        return self.worker.run(fn)

    def emit(self, etype: str, summary: str, agent: str | None = None, payload: dict | None = None,
             links: list[str] | None = None) -> dict:
        ev = self.db(lambda c: repo.emit_event(c, self.sid, self.run, etype, summary, agent, payload, links))
        self.publish(ev)
        return ev

    def seq(self) -> int:
        s = self.db(lambda c: repo.one(c, "MATCH (s:Scenario {id: $sid}) RETURN s.event_seq AS q", {"sid": self.sid}))
        return s["q"] if s else 0


def _plan_json(world: World, plan: Plan) -> dict:
    out = []
    for d in plan.deliveries.values():
        o = world.orders[d.order]
        out.append({"order": d.order, "customer": o.customer, "priority": o.priority, "fulfilled": d.fulfilled,
                    "qty": d.qty, "of": o.qty, "truck": d.truck, "truck_name": world.trucks[d.truck].name if d.truck else None,
                    "route": d.route, "route_label": world.routes[d.route].label if d.route else None,
                    "depart": d.depart, "arrive": d.arrive, "due": o.due, "late": d.late,
                    "depart_clock": fmt_t(d.depart), "arrive_clock": fmt_t(d.arrive), "due_clock": fmt_t(o.due)})
    return {"deliveries": out, "allocations": [a.model_dump() for a in plan.allocations],
            "purchases": [p.model_dump() for p in plan.purchases], "pickups": [p.model_dump() for p in plan.pickups],
            "authorizations": plan.authorizations.model_dump()}


def build_graph(ctx: RunContext):
    def node(name: str):
        def deco(fn):
            def wrapped(state: NegState) -> dict:
                ctx.gate.wait_turn()
                t = time.perf_counter()
                ctx.emit("PHASE", name.replace("_", " ").upper(), payload={"node": name, "round": state.get("round", 0)})
                out = fn(state) or {}
                ctx.timings[name] = ctx.timings.get(name, 0) + (time.perf_counter() - t) * 1000
                return out
            wrapped.__name__ = name
            return wrapped
        return deco

    # ------------------------------------------------------------------ nodes

    @node("initialize_scenario")
    def initialize_scenario(state: NegState) -> dict:
        ctx.emit("RUN_STARTED", f"Negotiation {ctx.run.split('/')[-1]} started ({ctx.trigger})",
                 payload={"mode": ctx.mode, "trigger": ctx.trigger, "parent": ctx.parent_run, "cause_event": ctx.cause_event,
                          "max_rounds": ctx.max_rounds,
                          "mode_label": "LLM-assisted negotiation" if ctx.mode == "llm" else "Policy-driven autonomous negotiation"})
        return {"round": 0, "max_rounds": ctx.max_rounds, "improvement_rounds": 0}

    @node("load_graph_context")
    def load_graph_context(state: NegState) -> dict:
        ctx.world = ctx.db(lambda c: repo.load_world(c, ctx.sid))
        stats = ctx.db(lambda c: repo.graph_stats(c, ctx.sid))
        w = ctx.world
        views = {code: {"items": sum(len(v) if isinstance(v, list) else 1 for v in AGENTS[code].view(w).values())}
                 for code in AGENTS}
        ctx.emit("CONTEXT_LOADED",
                 f"Loaded scenario v{w.version} from Relate: {stats['nodes']} nodes, {stats['relationships']} relationships",
                 payload={"version": w.version, "graph": stats, "agent_views": views,
                          "carried_over_from": ctx.parent_run, "impacted": sorted(ctx.impacted)})
        return {}

    @node("generate_independent_proposals")
    def generate_independent_proposals(state: NegState) -> dict:
        w = ctx.world
        assert w is not None
        keep: list[CommitmentDraft] = []
        if ctx.parent_run:
            prev = ctx.db(lambda c: repo.drafts_for_run(c, ctx.parent_run, ["ACCEPTED"]))
            keep = [d for d in prev if d.kind != "FUND" and d.key not in ctx.impacted]
        drafts: list[CommitmentDraft] = []
        for code in PROPOSAL_ORDER:
            ds = AGENTS[code].propose(w, keep=keep)
            drafts += ds
            kept_n = sum(1 for d in ds if d.evidence.startswith("carried over"))
            ctx.emit("PROPOSAL", f"{code} proposes {len(ds)} commitment(s)" + (f" ({kept_n} carried over)" if kept_n else ""),
                     agent=code, payload={"commitments": [d.model_dump(include={"key", "kind", "description", "evidence", "qty", "cost"}) for d in ds]})
        ctx.drafts = drafts
        return {}

    @node("persist_proposals")
    def persist_proposals(state: NegState) -> dict:
        w = ctx.world
        assert w is not None
        seq = ctx.seq()
        rid = ctx.db(lambda c: repo.create_round(c, ctx.sid, ctx.run, 0, "independent proposals", seq))
        ctx.round_ids[0] = rid
        idx = 1
        for code in PROPOSAL_ORDER:
            mine = [d for d in ctx.drafts if d.agent == code]
            ids = ctx.db(lambda c, mine=mine, code=code, idx=idx: repo.persist_proposal(c, ctx.sid, ctx.run, rid, code, mine, seq, idx))
            idx += len(ids)
        ctx.db(lambda c: repo.link_commitments(c, ctx.sid, ctx.run))
        # LEDGER reviews the costed requests the other agents wrote into the graph.
        requests = ctx.db(lambda c: repo.costed_commitments(c, ctx.run))
        by_key = {d.key: d for d in ctx.drafts}
        funds = AGENTS["LEDGER"].propose_funding(w, [by_key[r["key"]] for r in requests if r["key"] in by_key])  # type: ignore[attr-defined]
        ctx.db(lambda c: repo.persist_proposal(c, ctx.sid, ctx.run, rid, "LEDGER", funds, seq, idx))
        deps = ctx.db(lambda c: repo.link_commitments(c, ctx.sid, ctx.run))
        ctx.drafts += funds
        ctx.emit("PROPOSAL", f"LEDGER reviewed {len(requests)} costed request(s) from the graph and funded each "
                             f"(total ${sum(f.cost for f in funds):,} vs ceiling ${w.budget.ceiling:,})",
                 agent="LEDGER", payload={"commitments": [f.model_dump(include={"key", "kind", "description", "evidence", "cost"}) for f in funds]})
        ctx.proposal = drafts_to_plan(w, ctx.drafts)
        universe = option_universe(w)
        holds = hold_options(w, ctx.proposal)
        ctx.options = {**universe, **holds}
        enabled = sorted(proposal_grants(ctx.proposal))
        ctx.emit("PERSISTED", f"{len(ctx.drafts)} commitments and {deps} dependency edges written to Relate",
                 payload={"commitments": len(ctx.drafts), "dependencies": deps, "action_space": len(universe),
                          "holds": len(holds)})
        return {"enabled": enabled, "held": sorted(holds)}

    @node("detect_conflicts")
    def detect_conflicts(state: NegState) -> dict:
        w = ctx.world
        assert w is not None and ctx.proposal is not None
        t = time.perf_counter()
        found = ctx.db(lambda c: repo.detect_conflicts(c, ctx.sid, ctx.run))
        q_ms = (time.perf_counter() - t) * 1000
        seq = ctx.seq()
        ids = ctx.db(lambda c: repo.persist_conflicts(c, ctx.sid, ctx.run, ctx.round_ids[0], found, seq,
                                                      caused_by_event=ctx.cause_event))
        for cid, x in zip(ids, found):
            ctx.emit("CONFLICT_DETECTED", x["detail"], payload={"conflict": cid, "kind": x["kind"], "constraint": x["constraint"],
                                                                "resource": x.get("resource"), "commitments": x["commitments"],
                                                                "claimed": x.get("claimed"), "available": x.get("available")},
                     links=[cid])
        violations = validate(w, ctx.proposal)
        cy_kinds = sorted({(x["kind"], x["constraint"]) for x in found})
        py_kinds = sorted({(v.kind, v.constraint) for v in violations})
        ctx.emit("AGREEMENT_BLOCKED" if violations else "AGREEMENT_CHECK",
                 (f"Accepting every proposal as-is is invalid: the deterministic validator found {len(violations)} "
                  f"hard-constraint violation(s)") if violations else "Merged proposals pass every hard constraint",
                 agent=None, payload={"violations": [v.model_dump() for v in violations], "graph_conflicts": len(found),
                                      "graph_query_ms": round(q_ms, 2),
                                      "cross_check": "match" if cy_kinds == py_kinds else "differs",
                                      "costs": compute_costs(w, ctx.proposal).model_dump()})
        return {}

    @node("analyze_dependencies")
    def analyze_dependencies(state: NegState) -> dict:
        t = time.perf_counter()
        radius = ctx.db(lambda c: repo.blast_radius(c, ctx.run))
        ms = (time.perf_counter() - t) * 1000
        orders = sorted({o for r in radius for o in r["orders"] if o})
        resources = sorted({x for r in radius for x in r["resources"] if x})
        commitments = sorted({x for r in radius for x in r["commitments"]})
        agents = sorted({a for r in radius for a in r["agents"] if a})
        core_groups = [c.removeprefix("hard:") for c in state.get("core", []) if c.startswith("hard:")]
        ctx.emit("DEPENDENCY_ANALYSIS",
                 f"Graph traversal: {len(radius)} open conflict(s) reach {len(commitments)} commitments, "
                 f"{len(orders)} order(s), {len(resources)} resource(s) and {len(agents)} agent(s)",
                 payload={"radius": radius, "orders": orders, "resources": resources, "agents": agents,
                          "query_ms": round(ms, 2), "cypher": repo.BLAST_RADIUS,
                          "solver_blocking_groups": core_groups[:30]})
        return {"scope_orders": orders, "scope_resources": resources}

    @node("select_negotiation_participants")
    def select_negotiation_participants(state: NegState) -> dict:
        core = state.get("core", [])
        negotiable = [c[4:] if c.startswith("off:") else c for c in core if not c.startswith("hard:")]
        already = set(ctx.db(lambda c: repo.offered_options(c, ctx.run)))
        negotiable = [o for o in negotiable if o in ctx.options and o not in already]
        orders, resources = set(state.get("scope_orders", [])), set(state.get("scope_resources", []))
        scoped = ([o for o in negotiable if in_scope(ctx.options[o], orders, resources)] if ctx.graph_scoping
                  else list(negotiable))
        widened = False
        if not scoped:
            scoped = negotiable
            widened = True
        cand: dict[str, list[str]] = {}
        for oid in scoped:
            cand.setdefault(owner_of(oid), []).append(oid)
        participants = sorted(cand)
        ctx.emit("PARTICIPANTS_SELECTED",
                 (f"{', '.join(participants)} must negotiate" if participants else "No agent holds a relevant concession")
                 + (" (blocking set extends beyond the original conflict radius)" if widened and participants else ""),
                 payload={"participants": participants, "candidates": {k: len(v) for k, v in cand.items()},
                          "blocking_options": len(negotiable), "in_scope": len(scoped), "widened": widened})
        return {"participants": participants, "candidates": cand}

    @node("generate_counteroffers")
    def generate_counteroffers(state: NegState) -> dict:
        w = ctx.world
        assert w is not None
        rnd = state.get("round", 0) + 1
        seq = ctx.seq()
        rid = ctx.db(lambda c: repo.create_round(c, ctx.sid, ctx.run, rnd, "negotiation", seq))
        ctx.round_ids[rnd] = rid
        enabled = set(state.get("enabled", []))
        held = set(state.get("held", []))
        cands: dict[str, list[str]] = state.get("candidates", {})
        if state.get("route") == "improve":
            cands = {}
            for oid in state.get("improvement_targets", []):
                cands.setdefault(owner_of(oid), []).append(oid)
        already = set(ctx.db(lambda c: repo.offered_options(c, ctx.run)))
        new_offers = 0
        attempted = 0
        rejected = set(state.get("rejected", []))
        conflicts_txt = "; ".join(r["kind"] for r in ctx.db(lambda c: repo.rows(
            c, "MATCH (x:Conflict {run: $run, status: 'OPEN'}) RETURN x.kind + ': ' + x.detail AS kind", {"run": ctx.run})))
        for agent in sorted(cands):
            options = [ctx.options[o] for o in cands[agent] if o not in already and o in ctx.options]
            if not options:
                ctx.emit("NO_NEW_OFFER", f"{agent} has no new concession to offer", agent=agent)
                continue
            ranked = AGENTS[agent].rank_concessions(w, options)
            k = ctx.concessions_per_round if state.get("route") != "improve" else len(ranked)
            chosen, rationale, source = ranked[:k], "", "policy"
            if ctx.mode == "llm" and ctx.llm is not None and state.get("route") != "improve":
                res = ctx.llm.choose_concessions(
                    {"name": PROFILES[agent].name, "role": PROFILES[agent].role, "objective": PROFILES[agent].objective},
                    AGENTS[agent].view(w), conflicts_txt,
                    [{"id": o.id, "description": o.description} for o in ranked[:12]], k)
                if res is not None:
                    by_id = {o.id: o for o in ranked}
                    chosen, rationale, source = [by_id[i] for i in res[0]], res[1], "llm"
                else:
                    ctx.emit("LLM_FALLBACK", f"{agent}: LLM unavailable or invalid output - deterministic policy used",
                             agent=agent)
            for op in chosen:
                attempted += 1
                ok, why = screen_option(w, op, enabled)
                status = "VALIDATED" if ok else "REJECTED"
                oid_node = ctx.db(lambda c, op=op, status=status, why=why: repo.persist_counteroffer(
                    c, ctx.sid, ctx.run, rid, agent, op.model_dump(), status, why, rationale, seq, source))
                if ok:
                    ctx.offer_ids[op.id] = oid_node
                    if op.hold:
                        held.discard(op.id)
                    else:
                        enabled.add(op.id)
                    new_offers += 1
                    verb = "concedes" if op.hold else "offers"
                    ctx.emit("COUNTEROFFER", f"{agent} {verb}: {op.description}", agent=agent,
                             payload={"offer": oid_node, "option": op.id, "kind": op.kind, "hold": op.hold,
                                      "screen": why, "rationale": rationale, "source": source, "round": rnd},
                             links=[oid_node])
                else:
                    rejected.add(op.id)
                    ctx.rejected_offer_ids.append(oid_node)
                    ctx.emit("COUNTEROFFER_REJECTED", f"Validator rejects {agent}'s offer ({op.description}): {why}",
                             agent=agent, payload={"offer": oid_node, "option": op.id, "reason": why, "round": rnd},
                             links=[oid_node])
            ctx.db(lambda c, agent=agent, chosen=chosen: repo.mark_negotiating(
                c, ctx.run, agent, [o.order for o in chosen if o.order], [o.supplier for o in chosen if o.supplier], seq))
        return {"round": rnd, "enabled": sorted(enabled), "held": sorted(held), "new_offers": attempted,
                "rejected": sorted(rejected)}

    @node("validate_candidates")
    def validate_candidates(state: NegState) -> dict:
        w = ctx.world
        assert w is not None
        enabled, held = set(state.get("enabled", [])), set(state.get("held", []))
        r = solve(SolveRequest(world=w, enabled=enabled, holds=held, proposal=ctx.proposal,
                               forbidden=set(state.get("rejected", []))))
        payload = {"status": r.status, "solver_ms": round(r.wall_ms, 1), "model": r.model_stats,
                   "enabled": len(enabled), "holds": len(held), "round": state.get("round", 0)}
        if r.plan is not None:
            violations = validate(w, r.plan)
            if violations:
                ctx.emit("AGREEMENT_BLOCKED", f"Validator rejected solver candidate ({len(violations)} violations)",
                         payload={**payload, "violations": [v.model_dump() for v in violations]})
                return {"candidate": None, "core": []}
            ctx.candidate_plan = r.plan
            costs = r.costs.model_dump() if r.costs else {}
            ctx.emit("CANDIDATE_EVALUATED",
                     f"CP-SAT found a verified candidate: spend ${costs.get('spend', 0):,}, objective {costs.get('objective', 0):,}",
                     payload={**payload, "costs": costs, "plan": _plan_json(w, r.plan)})
            return {"candidate": {"costs": costs}, "core": []}
        blocking = [c for c in r.core if c.startswith("hard:")]
        negotiable = [c for c in r.core if not c.startswith("hard:")]
        ctx.emit("CANDIDATE_EVALUATED",
                 f"No agreement inside the offered options yet ({r.status}): {len(negotiable)} withheld option(s) and "
                 f"{len(blocking)} constraint group(s) form the blocking set",
                 payload={**payload, "blocking": [c.removeprefix("hard:") for c in blocking][:30],
                          "withheld": negotiable[:40]})
        return {"candidate": None, "core": r.core}

    @node("evaluate_global_feasibility")
    def evaluate_global_feasibility(state: NegState) -> dict:
        w = ctx.world
        assert w is not None
        rnd = state.get("round", 0)
        if state.get("candidate") and ctx.candidate_plan is not None:
            plan = ctx.candidate_plan
            costs = compute_costs(w, plan)
            votes = [AGENTS[c].vote(w, plan, costs) for c in ("ATLAS", "NOVA", "VAULT", "LEDGER", "PULSE")]
            for v in votes:
                ctx.emit("VOTE", f"{v.agent}: {v.verdict.replace('_', ' ').lower()} - {v.reason}", agent=v.agent,
                         payload=v.model_dump())
            # LEDGER value review: is a materially better agreement reachable if agents concede more?
            if state.get("improvement_rounds", 0) < 1 and rnd < ctx.max_rounds:
                full = solve(SolveRequest(world=w, enabled=set(option_universe(w)), hard_assumptions=False))
                if full.plan is not None and full.costs is not None and full.costs.objective < costs.objective * 0.97:
                    assert ctx.proposal is not None
                    targets = sorted((options_used(full.plan, ctx.proposal) - set(state.get("enabled", [])))
                                     & set(ctx.options))
                    targets = [t for t in targets if not ctx.options[t].hold or t in state.get("held", [])]
                    if targets:
                        ctx.emit("OBJECTION",
                                 f"LEDGER objects: this agreement scores {costs.objective:,} (spend + penalties + lost value); "
                                 f"an arbitration over every alternative the agents could offer reaches "
                                 f"{full.costs.objective:,}. Requesting {len(targets)} further concession(s).",
                                 agent="LEDGER", payload={"current": costs.model_dump(), "reachable": full.costs.model_dump(),
                                                          "targets": targets})
                        return {"route": "improve", "improvement_targets": targets,
                                "improvement_rounds": state.get("improvement_rounds", 0) + 1}
            return {"route": "accept"}
        core = state.get("core", [])
        negotiable = [c for c in core if not c.startswith("hard:")]
        if not negotiable:
            ctx.emit("DEADLOCK", "The blocking set contains only hard constraints: no remaining concession can help",
                     payload={"blocking": [c.removeprefix("hard:") for c in core]})
            return {"route": "infeasible"}
        if rnd >= ctx.max_rounds:
            ctx.emit("ROUND_LIMIT", f"Round limit ({ctx.max_rounds}) reached without agreement")
            return {"route": "unresolved"}
        if rnd > 0 and state.get("new_offers", 1) == 0:
            ctx.emit("DEADLOCK", "No agent made a new concession in the last round (non-improving negotiation)")
            return {"route": "unresolved"}
        return {"route": "retry"}

    @node("commit_final_state")
    def commit_final_state(state: NegState) -> dict:
        w = ctx.world
        assert w is not None and ctx.proposal is not None
        route = state.get("route")
        seq = ctx.seq() + 1
        if route == "accept" and ctx.candidate_plan is not None:
            plan = ctx.candidate_plan
            final = plan_to_drafts(w, plan)
            used = options_used(plan, ctx.proposal)
            used_ids = [ctx.offer_ids[o] for o in sorted(used) if o in ctx.offer_ids]
            costs = compute_costs(w, plan)
            proposal_costs = compute_costs(w, ctx.proposal)
            decision = {"outcome": "FEASIBLE", "costs": costs.model_dump(), "plan": _plan_json(w, plan),
                        "proposal_plan": _plan_json(w, ctx.proposal),
                        "proposal_costs": proposal_costs.model_dump(), "used_options": sorted(used),
                        "contingency": plan.authorizations.contingency, "rounds": state.get("round", 0),
                        "scenario_version": w.version}
            try:
                res = ctx.db(lambda c: repo.commit_agreement(c, ctx.sid, ctx.run, w.version, final, decision, used_ids,
                                                             ctx.rejected_offer_ids, seq, ctx.parent_run))
            except repo.StaleStateError as e:
                ctx.db(lambda c: repo.set_run(c, ctx.run, status="ABORTED", outcome="STALE"))
                ctx.emit("RUN_ABORTED", f"Commit refused: {e}", payload={"reason": "stale"})
                return {"outcome": "STALE"}
            except repo.InvariantViolation as e:
                ctx.db(lambda c: repo.set_run(c, ctx.run, status="ABORTED", outcome="INVARIANT"))
                ctx.emit("RUN_ABORTED", f"Commit rolled back: {e}", payload={"reason": "invariant"})
                return {"outcome": "INVARIANT"}
            ctx.emit("COMMITTED", f"Verified agreement committed atomically: {res['accepted']} commitments accepted "
                                  f"({res['revised']} revised versions), {res['rejected']} proposals rejected",
                     payload={**res, "costs": costs.model_dump(), "plan": _plan_json(w, plan)}, links=[res["decision"]])
            return {"outcome": "FEASIBLE", "decision_id": res["decision"]}
        # infeasible / unresolved: prove it against the FULL action space
        report = analyze(w)
        if report.feasible_with_all_options:
            outcome = "UNRESOLVED"
            full = solve(SolveRequest(world=w, enabled=set(option_universe(w)), hard_assumptions=False))
            decision = {"outcome": outcome, "note": "A feasible plan exists but agents did not converge within the round "
                                                    "budget; nothing was committed.",
                        "reachable_costs": full.costs.model_dump() if full.costs else None, "blocking": [],
                        "rounds": state.get("round", 0), "scenario_version": w.version}
        else:
            outcome = "INFEASIBLE"
            decision = {"outcome": outcome, "blocking": report.blocking, "descriptions": report.descriptions,
                        "irreducible": report.irreducible, "repairs": [r.model_dump() for r in report.repairs],
                        "analysis_solves": report.solves, "rounds": state.get("round", 0), "scenario_version": w.version}
        try:
            did = ctx.db(lambda c: repo.commit_infeasible(c, ctx.sid, ctx.run, decision, seq, outcome, w.version))
        except repo.StaleStateError as e:
            ctx.db(lambda c: repo.set_run(c, ctx.run, status="ABORTED", outcome="STALE"))
            ctx.emit("RUN_ABORTED", f"Decision refused: {e}", payload={"reason": "stale"})
            return {"outcome": "STALE"}
        if outcome == "INFEASIBLE":
            ctx.emit("INFEASIBLE",
                     "No agreement exists under current assumptions. Blocking constraints: "
                     + "; ".join(report.descriptions[g] for g in report.blocking),
                     payload=decision, links=[did])
        else:
            ctx.emit("UNRESOLVED", decision["note"], payload=decision, links=[did])
        return {"outcome": outcome, "decision_id": did}

    @node("generate_explanation")
    def generate_explanation(state: NegState) -> dict:
        from impossible.negotiation.explain import build_explanation
        if state.get("outcome") in ("STALE", "INVARIANT"):
            return {}
        exp = build_explanation(ctx)
        if ctx.mode == "llm" and ctx.llm is not None:
            s = ctx.llm.summarize({k: exp[k] for k in ("headline", "initial_conflicts", "concessions", "cost", "outcome") if k in exp})
            if s is not None:
                exp["llm_summary"] = {"headline": s.headline, "summary": s.summary, "label": "LLM summary of graph evidence"}
        ctx.db(lambda c: repo.one(c, "MATCH (d:Decision {run: $run}) SET d.explanation = $e RETURN d.id AS id",
                                  {"run": ctx.run, "e": __import__("json").dumps(exp, default=str)}))
        ctx.emit("EXPLANATION", exp["headline"], payload={"available": True})
        return {}

    @node("complete")
    def complete(state: NegState) -> dict:
        total = (time.perf_counter() - ctx.t0) * 1000
        ctx.db(lambda c: repo.set_run(c, ctx.run, duration_ms=round(total), timings=__import__("json").dumps(
            {k: round(v, 1) for k, v in ctx.timings.items()})))
        ctx.emit("RUN_COMPLETED", f"Run finished: {state.get('outcome')} after {state.get('round', 0)} negotiation round(s)",
                 payload={"outcome": state.get("outcome"), "rounds": state.get("round", 0), "duration_ms": round(total),
                          "timings_ms": {k: round(v, 1) for k, v in ctx.timings.items()}})
        return {}

    # ------------------------------------------------------------------ wiring

    g = StateGraph(NegState)
    for fn in (initialize_scenario, load_graph_context, generate_independent_proposals, persist_proposals,
               detect_conflicts, analyze_dependencies, select_negotiation_participants, generate_counteroffers,
               validate_candidates, evaluate_global_feasibility, commit_final_state, generate_explanation, complete):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "initialize_scenario")
    g.add_edge("initialize_scenario", "load_graph_context")
    g.add_edge("load_graph_context", "generate_independent_proposals")
    g.add_edge("generate_independent_proposals", "persist_proposals")
    g.add_edge("persist_proposals", "detect_conflicts")
    g.add_edge("detect_conflicts", "validate_candidates")
    g.add_edge("analyze_dependencies", "select_negotiation_participants")
    g.add_edge("select_negotiation_participants", "generate_counteroffers")
    g.add_edge("generate_counteroffers", "validate_candidates")
    g.add_edge("validate_candidates", "evaluate_global_feasibility")
    g.add_conditional_edges("evaluate_global_feasibility", lambda s: s.get("route", "retry"), {
        "accept": "commit_final_state", "infeasible": "commit_final_state", "unresolved": "commit_final_state",
        "improve": "generate_counteroffers", "retry": "analyze_dependencies"})
    g.add_edge("commit_final_state", "generate_explanation")
    g.add_edge("generate_explanation", "complete")
    g.add_edge("complete", END)
    return g.compile(checkpointer=InMemorySaver())


def run_negotiation(ctx: RunContext) -> dict:
    app = build_graph(ctx)
    final: dict = {}
    config = {"configurable": {"thread_id": ctx.run}, "recursion_limit": 120}
    for update in app.stream({"run": ctx.run}, config=config, stream_mode="updates"):
        for _, v in update.items():
            if isinstance(v, dict):
                final.update(v)
    return final
