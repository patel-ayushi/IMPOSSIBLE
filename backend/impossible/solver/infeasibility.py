"""Explaining infeasibility.

1. Solve the *full* action space (every option any agent could ever offer)
   with all hard-constraint groups guarded by assumption literals.
2. Take CP-SAT's sufficient assumption set and shrink it with a deletion
   filter: a group is dropped when the remaining groups are still infeasible.
   The result is *irreducible with respect to the modeled constraint groups*
   (removing any single member restores feasibility). Physical rules that are
   never relaxable (truck exclusivity, one truck per order, stock coverage)
   stay enforced throughout. We do not claim global minimum cardinality.
3. For each member, test a single-group relaxation and quantify what the
   repair would need (e.g. the minimum budget).
"""

from __future__ import annotations

from pydantic import BaseModel

from impossible.domain.models import World
from impossible.solver.cpsat import SolveRequest, hard_groups, solve
from impossible.solver.options import option_universe
from impossible.solver.validator import fmt_t


class Repair(BaseModel):
    group: str
    feasible: bool
    summary: str
    required: int | None = None
    current: int | None = None


class InfeasibilityReport(BaseModel):
    feasible_with_all_options: bool
    blocking: list[str]
    irreducible: bool
    descriptions: dict[str, str]
    repairs: list[Repair]
    solves: int


def describe_group(world: World, g: str) -> str:
    kind, _, target = g.partition(":")
    if kind == "budget":
        b = world.budget
        return f"Budget ceiling ${b.ceiling:,} (+${b.contingency:,} contingency)"
    if kind == "deadline":
        o = world.orders[target]
        return f"{o.customer} ({o.id}) must receive goods by {fmt_t(o.due + o.max_ext)}"
    if kind == "critical":
        o = world.orders[target]
        return f"Policy: critical order {o.id} must be delivered in full ({o.qty} units)"
    if kind == "truck_window":
        t = world.trucks[target]
        return f"{t.name} availability {fmt_t(t.avail_from)}-{fmt_t(t.avail_to)}"
    if kind == "capacity":
        t = world.trucks[target]
        return f"{t.name} capacity {t.capacity} units"
    if kind == "inventory":
        lot = world.lots[target]
        return f"Lot {lot.id} holds {lot.qty} units"
    if kind == "supplier_capacity":
        s = world.suppliers[target]
        return f"{s.name} can supply at most {s.max_qty} units"
    if kind == "lead_time":
        s = world.suppliers[target]
        return f"{s.name} goods ready no earlier than {fmt_t(s.lead)}"
    return g


def analyze(world: World) -> InfeasibilityReport:
    enabled = set(option_universe(world))
    groups = hard_groups(world)
    solves = 0

    def infeasible_with(enforced: set[str]) -> bool:
        nonlocal solves
        solves += 1
        relax = {g for g in groups if g not in enforced}
        r = solve(SolveRequest(world=world, enabled=enabled, relax=relax, hard_assumptions=False,
                               deterministic_time=2.0))
        return r.status == "INFEASIBLE"

    first = solve(SolveRequest(world=world, enabled=enabled, hard_assumptions=True))
    solves += 1
    if first.status != "INFEASIBLE":
        return InfeasibilityReport(feasible_with_all_options=True, blocking=[], irreducible=True, descriptions={},
                                   repairs=[], solves=solves)
    core = [c.removeprefix("hard:") for c in first.core if c.startswith("hard:")]
    current = set(core)
    if not infeasible_with(current):  # safety: should never happen
        current = set(groups)
    for g in sorted(core):
        trial = current - {g}
        if infeasible_with(trial):
            current = trial
    blocking = sorted(current)

    repairs: list[Repair] = []
    for g in blocking:
        relax = {g}
        solves += 1
        r = solve(SolveRequest(world=world, enabled=enabled, relax=relax, hard_assumptions=False,
                               deterministic_time=2.0, objective="min_spend" if g == "budget" else "value"))
        if r.status not in ("OPTIMAL", "FEASIBLE") or r.plan is None or r.costs is None:
            repairs.append(Repair(group=g, feasible=False, summary=f"Relaxing only '{describe_group(world, g)}' is not enough"))
            continue
        kind, _, target = g.partition(":")
        if kind == "budget":
            need = r.costs.spend
            have = world.budget.ceiling + world.budget.contingency
            repairs.append(Repair(group=g, feasible=True, required=need, current=have,
                                  summary=f"Feasible with a budget of at least ${need:,} (authorized ${have:,}; +${need - have:,})"))
        elif kind == "deadline":
            dl = r.plan.deliveries[target]
            o = world.orders[target]
            repairs.append(Repair(group=g, feasible=True, required=dl.arrive, current=o.due + o.max_ext,
                                  summary=f"Feasible if {o.customer} accepts arrival at {fmt_t(dl.arrive)} "
                                          f"(currently {fmt_t(o.due + o.max_ext)})"))
        elif kind == "inventory":
            used = sum(a.qty for a in r.plan.allocations if a.lot == target)
            lot = world.lots[target]
            repairs.append(Repair(group=g, feasible=True, required=used, current=lot.qty,
                                  summary=f"Feasible with more stock in {target}: the relaxed optimum uses {used} (has {lot.qty})"))
        elif kind == "supplier_capacity":
            used = sum(p.qty for p in r.plan.purchases if p.supplier == target)
            s = world.suppliers[target]
            repairs.append(Repair(group=g, feasible=True, required=used, current=s.max_qty,
                                  summary=f"Feasible with more {s.name} capacity: the relaxed optimum buys {used} (max {s.max_qty})"))
        else:
            repairs.append(Repair(group=g, feasible=True,
                                  summary=f"Feasible if '{describe_group(world, g)}' were relaxed"))
    # scenario-level repairs: restoring an out-of-service truck is an authorized state change, not a relaxation
    for t in world.trucks.values():
        if t.active:
            continue
        w2 = world.model_copy(deep=True)
        w2.trucks[t.id].active = True
        solves += 1
        r = solve(SolveRequest(world=w2, enabled=set(option_universe(w2)), hard_assumptions=False, deterministic_time=2.0))
        repairs.append(Repair(group=f"restore:{t.id}", feasible=r.plan is not None,
                              summary=(f"Feasible if {t.name} is restored to service" if r.plan is not None
                                       else f"Restoring {t.name} alone is not enough")))
    return InfeasibilityReport(
        feasible_with_all_options=False,
        blocking=blocking,
        irreducible=True,
        descriptions={g: describe_group(world, g) for g in blocking},
        repairs=repairs,
        solves=solves,
    )
