"""Constraint tests: the solver never returns a plan the independent validator rejects, and infeasibility is honest."""

import random
from collections import defaultdict

import pytest

from impossible.domain.models import Delivery, Plan, world_from_spec
from impossible.domain.scenarios import SCENARIOS
from impossible.solver.cpsat import SolveRequest, hard_groups, solve
from impossible.solver.infeasibility import analyze
from impossible.solver.options import option_universe
from impossible.solver.validator import validate


def full(world, **kw):
    return solve(SolveRequest(world=world, enabled=set(option_universe(world)), hard_assumptions=False, **kw))


def perturb(world, rng: random.Random):
    w = world.model_copy(deep=True)
    for lot in w.lots.values():
        lot.qty = max(0, lot.qty + rng.randint(-40, 20))
    for t in w.trucks.values():
        if rng.random() < 0.2:
            t.active = False
    w.budget.ceiling = max(300, w.budget.ceiling + rng.randint(-900, 600))
    for o in w.orders.values():
        o.due = max(60, o.due + rng.randint(-90, 60))
    for s in w.suppliers.values():
        s.lead += rng.randint(0, 120)
    return w


CASES = [(sid, seed) for sid in SCENARIOS for seed in range(12)]


@pytest.mark.parametrize("sid,seed", CASES)
def test_solver_plans_always_pass_validator(sid, seed):
    world = perturb(world_from_spec(SCENARIOS[sid]), random.Random(seed))
    r = full(world)
    if r.plan is None:
        assert r.status == "INFEASIBLE"
        return
    assert validate(world, r.plan) == []
    # explicit physical checks
    used = defaultdict(int)
    for a in r.plan.allocations:
        assert a.qty >= 0
        used[a.lot] += a.qty
    for lot, q in used.items():
        assert q <= world.lots[lot].qty, "inventory can never go negative"
    for d in r.plan.deliveries.values():
        if d.fulfilled:
            assert d.qty <= world.trucks[d.truck].capacity
            assert world.trucks[d.truck].active
    assert r.costs.spend <= world.budget.ceiling + world.budget.contingency


@pytest.mark.parametrize("sid,seed", [c for c in CASES if c[1] < 6])
def test_infeasible_results_are_irreducible_and_honest(sid, seed):
    world = perturb(world_from_spec(SCENARIOS[sid]), random.Random(100 + seed))
    rep = analyze(world)
    if rep.feasible_with_all_options:
        assert full(world).plan is not None
        return
    groups = hard_groups(world)
    blocking = set(rep.blocking)
    assert blocking, "an infeasible verdict must name its blocking constraints"
    # with only the blocking set enforced it is still infeasible ...
    r = full(world, relax={g for g in groups if g not in blocking})
    assert r.status == "INFEASIBLE"
    # ... and dropping any single member restores feasibility (irreducible)
    for g in blocking:
        r = full(world, relax={x for x in groups if x not in blocking} | {g})
        assert r.status in ("OPTIMAL", "FEASIBLE"), f"{g} is not necessary"


def test_impossible_deadline_is_proven_infeasible_with_repairs():
    world = world_from_spec(SCENARIOS["impossible-deadline"])
    rep = analyze(world)
    assert not rep.feasible_with_all_options
    assert {"budget", "deadline:O1", "critical:O1"} <= set(rep.blocking)
    budget = next(r for r in rep.repairs if r.group == "budget")
    assert budget.feasible and budget.required > budget.current
    # applying exactly the suggested budget makes it feasible; one dollar less does not
    w = world.model_copy(deep=True)
    w.budget.ceiling = budget.required - w.budget.contingency
    assert full(w).plan is not None
    w.budget.ceiling -= 1
    assert full(w).status == "INFEASIBLE"


def test_validator_catches_each_hard_constraint():
    world = world_from_spec(SCENARIOS["last-truck"])
    good = full(world).plan
    assert validate(world, good) == []
    kinds = lambda p: {v.kind for v in validate(world, p)}  # noqa: E731

    p = good.model_copy(deep=True)
    p.allocations[0].qty += 500
    assert "STOCK_OVERSUBSCRIBED" in kinds(p) or "POLICY_VIOLATION" in kinds(p)

    p = good.model_copy(deep=True)
    d = p.deliveries["O1"]
    p.deliveries["O1"] = d.model_copy(update={"depart": 600, "arrive": 600 + world.routes[d.route].minutes,
                                              "late": 600 + world.routes[d.route].minutes - 240})
    assert "DEADLINE_MISSED" in kinds(p)

    p = good.model_copy(deep=True)
    p.deliveries["O1"] = Delivery(order="O1", fulfilled=False)
    p.allocations = [a for a in p.allocations if a.order != "O1"]
    assert "POLICY_VIOLATION" in kinds(p)

    w2 = world.model_copy(deep=True)
    w2.budget.ceiling = 100
    assert "BUDGET_EXCEEDED" in {v.kind for v in validate(w2, good)}

    w3 = world.model_copy(deep=True)
    for t in w3.trucks.values():
        t.capacity = 10
    assert "TRUCK_CAPACITY" in {v.kind for v in validate(w3, good)}


def test_empty_plan_is_invalid():
    world = world_from_spec(SCENARIOS["last-truck"])
    plan = Plan(deliveries={o: Delivery(order=o, fulfilled=False) for o in world.orders})
    assert any(v.kind == "POLICY_VIOLATION" for v in validate(world, plan))


def test_solver_is_deterministic():
    world = world_from_spec(SCENARIOS["vanishing-inventory"])
    a, b = full(world), full(world)
    assert a.plan.model_dump() == b.plan.model_dump()
