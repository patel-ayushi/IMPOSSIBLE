"""Google OR-Tools CP-SAT arbitration model.

The model encodes every hard constraint of the World plus the negotiation
state:

* grant options that are not yet offered are disabled through assumption
  literals ``off:<option>``;
* holds (agents insisting on their original proposal) are assumption
  literals ``<hold-id>``;
* hard-constraint groups are guarded by literals ``hard:<group>`` so that an
  infeasible result yields a *sufficient* set of blocking constraints
  (OR-Tools ``SufficientAssumptionsForInfeasibility``).

The solver is run single-threaded with a deterministic time budget so results
are reproducible across machines.

Objective (all terms in dollars, minimized):
    spend (transport + procurement)
  + sum_o  w(o) * penalty_per_hour(o) * late_minutes(o) / 60
  + sum_o  w(o) * unit_value(o) * undelivered_units(o)
with priority weights critical=3, high=2, normal=1.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from impossible.domain.models import (
    PRIORITY_WEIGHT,
    Allocation,
    Authorizations,
    CostBreakdown,
    Delivery,
    Pickup,
    Plan,
    Purchase,
    World,
)
from impossible.solver.options import option_universe
from impossible.solver.validator import compute_costs


@dataclass
class SolveRequest:
    world: World
    enabled: set[str]  # grant options currently offered
    holds: set[str] = field(default_factory=set)  # hold ids still insisted on
    proposal: Plan | None = None  # the plan holds refer to
    hard_assumptions: bool = True
    relax: set[str] = field(default_factory=set)  # hard groups to drop (what-if analysis)
    forbidden: set[str] = field(default_factory=set)  # options rejected by the validator: never usable
    budget_override: int | None = None
    objective: str = "value"  # value | min_spend
    deterministic_time: float = 4.0


@dataclass
class SolveResult:
    status: str  # OPTIMAL | FEASIBLE | INFEASIBLE | UNKNOWN
    plan: Plan | None
    costs: CostBreakdown | None
    core: list[str]
    wall_ms: float
    num_assumptions: int
    model_stats: dict


def hard_groups(world: World) -> list[str]:
    g = ["budget"]
    for o in world.orders.values():
        g.append(f"deadline:{o.id}")
        if o.priority == "critical":
            g.append(f"critical:{o.id}")
    for t in world.trucks.values():
        g += [f"truck_window:{t.id}", f"capacity:{t.id}"]
    for lot in world.lots.values():
        g.append(f"inventory:{lot.id}")
    for s in world.suppliers.values():
        g += [f"supplier_capacity:{s.id}", f"lead_time:{s.id}"]
    return g


def solve(req: SolveRequest) -> SolveResult:
    t0 = time.perf_counter()
    w = req.world
    H = w.horizon
    m = cp_model.CpModel()
    universe = option_universe(w)

    lits: dict[str, cp_model.IntVar] = {}

    def lit(name: str) -> cp_model.IntVar:
        if name not in lits:
            lits[name] = m.NewBoolVar(name)
        return lits[name]

    def hard(group: str) -> cp_model.IntVar:
        return lit(f"hard:{group}")

    def off(option_id: str) -> list:
        """Enforcement literals for 'option not offered'. Forbidden options are disabled unconditionally."""
        if option_id in req.forbidden:
            return []
        return [lit(f"off:{option_id}")]

    prop = req.proposal
    orders = list(w.orders.values())

    # ---------------- transport
    f: dict[str, cp_model.IntVar] = {}
    d: dict[str, cp_model.IntVar] = {}
    dep: dict[str, cp_model.IntVar] = {}
    arr: dict[str, cp_model.IntVar] = {}
    late: dict[str, cp_model.IntVar] = {}
    a: dict[tuple[str, str, str], cp_model.IntVar] = {}
    truck_ivs: dict[str, list] = {t: [] for t in w.trucks}
    spend_terms = []

    for o in orders:
        f[o.id] = m.NewBoolVar(f"f_{o.id}")
        d[o.id] = m.NewIntVar(0, o.qty, f"d_{o.id}")
        dep[o.id] = m.NewIntVar(0, H, f"dep_{o.id}")
        arr[o.id] = m.NewIntVar(0, 2 * H, f"arr_{o.id}")
        late[o.id] = m.NewIntVar(0, 2 * H, f"late_{o.id}")
        opts = [u for u in universe.values() if u.kind == "tr" and u.order == o.id]
        travel_terms = []
        for u in opts:
            t = w.trucks[u.truck]
            r = w.routes[u.route]
            key = (o.id, t.id, r.id)
            av = m.NewBoolVar(f"a_{o.id}_{t.id}_{r.id}")
            a[key] = av
            if u.id not in req.enabled:
                m.Add(av == 0).OnlyEnforceIf(off(u.id))
            iv = m.NewOptionalFixedSizeIntervalVar(dep[o.id], 2 * r.minutes, av, f"iv_{o.id}_{t.id}_{r.id}")
            truck_ivs[t.id].append(iv)
            if "truck_window:" + t.id not in req.relax:
                m.Add(dep[o.id] >= t.avail_from).OnlyEnforceIf([av, hard(f"truck_window:{t.id}")])
                m.Add(dep[o.id] + 2 * r.minutes <= t.avail_to).OnlyEnforceIf([av, hard(f"truck_window:{t.id}")])
            if "capacity:" + t.id not in req.relax:
                m.Add(d[o.id] <= t.capacity).OnlyEnforceIf([av, hard(f"capacity:{t.id}")])
            travel_terms.append(r.minutes * av)
            spend_terms.append((t.trip_cost + r.cost) * av)
        m.Add(sum(a[(o.id, u.truck, u.route)] for u in opts) == f[o.id])
        m.Add(arr[o.id] == dep[o.id] + sum(travel_terms))
        m.Add(late[o.id] >= arr[o.id] - o.due).OnlyEnforceIf(f[o.id])
        m.Add(late[o.id] == 0).OnlyEnforceIf(f[o.id].Not())
        m.Add(d[o.id] == 0).OnlyEnforceIf(f[o.id].Not())
        # deadline: physical customer limit (due + authorized extension) is hard;
        # using the extension at all requires PULSE's ext option.
        if f"deadline:{o.id}" not in req.relax:
            m.Add(arr[o.id] <= o.due + o.max_ext).OnlyEnforceIf([f[o.id], hard(f"deadline:{o.id}")])
            if o.max_ext > 0:
                if f"ext:{o.id}" not in req.enabled:
                    m.Add(arr[o.id] <= o.due).OnlyEnforceIf([f[o.id], *off(f"ext:{o.id}")])
        # quantity policy
        min_q = o.min_qty if (o.min_qty is not None and o.priority != "critical") else o.qty
        m.Add(d[o.id] >= min_q).OnlyEnforceIf(f[o.id])
        if o.min_qty is not None and o.priority != "critical" and f"partial:{o.id}" not in req.enabled:
            m.Add(d[o.id] >= o.qty).OnlyEnforceIf([f[o.id], *off(f"partial:{o.id}")])
        # fulfillment policy
        if o.priority == "critical":
            if f"critical:{o.id}" not in req.relax:
                m.Add(f[o.id] == 1).OnlyEnforceIf(hard(f"critical:{o.id}"))
                m.Add(d[o.id] == o.qty).OnlyEnforceIf(hard(f"critical:{o.id}"))
        elif o.deferrable:
            if f"defer:{o.id}" not in req.enabled:
                m.Add(f[o.id] == 1).OnlyEnforceIf(off(f"defer:{o.id}"))
        else:
            m.Add(f[o.id] == 1)  # non-deferrable orders have no modeled drop authorization

    # ---------------- inventory
    x: dict[tuple[str, str], cp_model.IntVar] = {}
    for o in orders:
        for lot in w.lots.values():
            if lot.product != o.product:
                continue
            xv = m.NewIntVar(0, min(o.qty, lot.qty), f"x_{o.id}_{lot.id}")
            x[(o.id, lot.id)] = xv
            oid = f"lot:{o.id}:{lot.id}"
            if oid not in req.enabled:
                m.Add(xv == 0).OnlyEnforceIf(off(oid))
            same_origin = [av for (oo, tt, rr), av in a.items() if oo == o.id and w.routes[rr].origin == lot.warehouse]
            if same_origin:
                m.Add(xv <= lot.qty * sum(same_origin))
            else:
                m.Add(xv == 0)
    for lot in w.lots.values():
        users = [xv for (oo, ll), xv in x.items() if ll == lot.id]
        if users and f"inventory:{lot.id}" not in req.relax:
            m.Add(sum(users) <= lot.qty).OnlyEnforceIf(hard(f"inventory:{lot.id}"))

    # ---------------- suppliers & pickups
    y: dict[tuple[str, str], cp_model.IntVar] = {}
    used_sup: dict[tuple[str, str], cp_model.IntVar] = {}
    pick: dict[tuple[str, str], cp_model.IntVar] = {}
    pstart: dict[tuple[str, str], cp_model.IntVar] = {}
    for s in w.suppliers.values():
        if s.pickup_minutes is not None:
            for t in w.trucks.values():
                oid = f"pick:{s.id}:{t.id}"
                if oid not in universe:
                    continue
                pv = m.NewBoolVar(f"p_{s.id}_{t.id}")
                ps = m.NewIntVar(0, H, f"ps_{s.id}_{t.id}")
                pick[(s.id, t.id)] = pv
                pstart[(s.id, t.id)] = ps
                if oid not in req.enabled:
                    m.Add(pv == 0).OnlyEnforceIf(off(oid))
                truck_ivs[t.id].append(m.NewOptionalFixedSizeIntervalVar(ps, s.pickup_minutes, pv, f"piv_{s.id}_{t.id}"))
                if f"truck_window:{t.id}" not in req.relax:
                    m.Add(ps >= t.avail_from).OnlyEnforceIf([pv, hard(f"truck_window:{t.id}")])
                    m.Add(ps + s.pickup_minutes <= t.avail_to).OnlyEnforceIf([pv, hard(f"truck_window:{t.id}")])
                if f"lead_time:{s.id}" not in req.relax:
                    m.Add(ps + s.pickup_minutes // 2 >= s.lead).OnlyEnforceIf([pv, hard(f"lead_time:{s.id}")])
                spend_terms.append(t.trip_cost * pv)
            m.Add(sum(pv for (ss, _), pv in pick.items() if ss == s.id) <= 1)
        for o in orders:
            if s.product != o.product:
                continue
            yv = m.NewIntVar(0, min(o.qty, s.max_qty), f"y_{o.id}_{s.id}")
            uv = m.NewBoolVar(f"u_{o.id}_{s.id}")
            y[(o.id, s.id)] = yv
            used_sup[(o.id, s.id)] = uv
            m.Add(yv <= o.qty * uv)
            m.Add(yv >= 1).OnlyEnforceIf(uv)
            oid = f"sup:{o.id}:{s.id}"
            if oid not in req.enabled:
                m.Add(uv == 0).OnlyEnforceIf(off(oid))
            same_origin = [av for (oo, tt, rr), av in a.items() if oo == o.id and w.routes[rr].origin == s.warehouse]
            if same_origin:
                m.Add(uv <= sum(same_origin))
            else:
                m.Add(uv == 0)
            if s.pickup_minutes is None:
                if f"lead_time:{s.id}" not in req.relax:
                    m.Add(dep[o.id] >= s.lead).OnlyEnforceIf([uv, hard(f"lead_time:{s.id}")])
            else:
                spicks = [(t, pv) for (ss, t), pv in pick.items() if ss == s.id]
                m.Add(sum(pv for _, pv in spicks) >= uv)
                for t, pv in spicks:
                    m.Add(dep[o.id] >= pstart[(s.id, t)] + s.pickup_minutes).OnlyEnforceIf([uv, pv])
            spend_terms.append(s.unit_cost * yv)
        users = [yv for (oo, ss), yv in y.items() if ss == s.id]
        if users:
            if f"supplier_capacity:{s.id}" not in req.relax:
                m.Add(sum(users) <= s.max_qty).OnlyEnforceIf(hard(f"supplier_capacity:{s.id}"))
            for (ss, t), pv in pick.items():
                if ss == s.id and f"capacity:{t}" not in req.relax:
                    m.Add(sum(users) <= w.trucks[t].capacity).OnlyEnforceIf([pv, hard(f"capacity:{t}")])

    # ---------------- coverage
    for o in orders:
        m.Add(d[o.id] == sum(xv for (oo, _), xv in x.items() if oo == o.id)
              + sum(yv for (oo, _), yv in y.items() if oo == o.id))

    # ---------------- truck exclusivity (physical, never relaxed)
    for t, ivs in truck_ivs.items():
        if len(ivs) > 1:
            m.AddNoOverlap(ivs)

    # ---------------- budget
    spend = m.NewIntVar(0, 10_000_000, "spend")
    m.Add(spend == sum(spend_terms))
    ceiling = req.budget_override if req.budget_override is not None else w.budget.ceiling
    if "budget" not in req.relax:
        m.Add(spend <= ceiling + w.budget.contingency).OnlyEnforceIf(hard("budget"))
        if w.budget.contingency > 0 and "cont" not in req.enabled:
            m.Add(spend <= ceiling).OnlyEnforceIf(off("cont"))
        elif w.budget.contingency == 0:
            m.Add(spend <= ceiling).OnlyEnforceIf(hard("budget"))

    # ---------------- holds (agents insisting on their original proposals)
    if prop is not None:
        for hid in req.holds:
            kind, rest = hid.split(":", 1)
            hv = lit(hid)
            if kind == "fix":
                dl = prop.deliveries.get(rest)
                if dl and dl.truck and dl.route and (rest, dl.truck, dl.route) in a:
                    m.Add(a[(rest, dl.truck, dl.route)] == 1).OnlyEnforceIf(hv)
                    m.Add(dep[rest] == dl.depart).OnlyEnforceIf(hv)
            elif kind == "fixres":
                oo, ll = rest.split(":")
                q = sum(al.qty for al in prop.allocations if al.order == oo and al.lot == ll)
                if (oo, ll) in x:
                    m.Add(x[(oo, ll)] == min(q, w.orders[oo].qty, w.lots[ll].qty)).OnlyEnforceIf(hv)
            elif kind == "fixsup":
                oo, ss = rest.split(":")
                q = sum(p.qty for p in prop.purchases if p.order == oo and p.supplier == ss)
                if (oo, ss) in y:
                    m.Add(y[(oo, ss)] == min(q, w.orders[oo].qty, w.suppliers[ss].max_qty)).OnlyEnforceIf(hv)
            elif kind == "fixpick":
                pk = next((p for p in prop.pickups if p.supplier == rest), None)
                if pk and (rest, pk.truck) in pick:
                    m.Add(pick[(rest, pk.truck)] == 1).OnlyEnforceIf(hv)
                    m.Add(pstart[(rest, pk.truck)] == pk.start).OnlyEnforceIf(hv)

    # ---------------- objective (x60 to keep lateness integral)
    obj = [60 * spend]
    for o in orders:
        wgt = PRIORITY_WEIGHT[o.priority]
        obj.append(wgt * o.penalty_per_hour * late[o.id])
        obj.append(60 * wgt * o.unit_value * (o.qty - d[o.id]))
        obj.append(dep[o.id])  # tiny tie-breaker: prefer earlier departures
    if req.objective == "min_spend":
        m.Minimize(spend)
    else:
        m.Minimize(sum(obj))

    # ---------------- assumptions
    assumption_names: list[str] = []
    for name, v in lits.items():
        if name.startswith("hard:") and not req.hard_assumptions:
            m.Add(v == 1)
        else:
            assumption_names.append(name)
    m.AddAssumptions([lits[n] for n in assumption_names])

    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.random_seed = 7
    solver.parameters.max_deterministic_time = req.deterministic_time
    status = solver.Solve(m)
    name = solver.StatusName(status)
    wall = (time.perf_counter() - t0) * 1000
    stats = {"variables": len(m.Proto().variables), "constraints": len(m.Proto().constraints),
             "assumptions": len(assumption_names), "deterministic_time": round(solver.deterministic_time, 4)}

    if name == "INFEASIBLE":
        idx = set(solver.SufficientAssumptionsForInfeasibility())
        core = [n for n in assumption_names if lits[n].Index() in idx]
        return SolveResult("INFEASIBLE", None, None, sorted(core), wall, len(assumption_names), stats)
    if name not in ("OPTIMAL", "FEASIBLE"):
        return SolveResult(name, None, None, [], wall, len(assumption_names), stats)

    # ---------------- extract plan
    deliveries: dict[str, Delivery] = {}
    for o in orders:
        if not solver.Value(f[o.id]):
            deliveries[o.id] = Delivery(order=o.id, fulfilled=False)
            continue
        chosen = next(k for k, av in a.items() if k[0] == o.id and solver.Value(av))
        dv = solver.Value(dep[o.id])
        r = w.routes[chosen[2]]
        deliveries[o.id] = Delivery(order=o.id, fulfilled=True, qty=solver.Value(d[o.id]), truck=chosen[1],
                                    route=chosen[2], depart=dv, arrive=dv + r.minutes,
                                    late=max(0, dv + r.minutes - o.due))
    allocations = [Allocation(order=oo, lot=ll, qty=solver.Value(xv)) for (oo, ll), xv in x.items() if solver.Value(xv) > 0]
    pickups = [Pickup(supplier=ss, truck=tt, start=solver.Value(pstart[(ss, tt)]),
                      end=solver.Value(pstart[(ss, tt)]) + w.suppliers[ss].pickup_minutes)
               for (ss, tt), pv in pick.items() if solver.Value(pv)]
    purchases = []
    for (oo, ss), yv in y.items():
        q = solver.Value(yv)
        if q > 0:
            sup = w.suppliers[ss]
            ready = sup.lead if sup.pickup_minutes is None else next(p.end for p in pickups if p.supplier == ss)
            purchases.append(Purchase(order=oo, supplier=ss, qty=q, ready_at=ready))
    auth = Authorizations(
        extension={o.id: True for o in orders if f"ext:{o.id}" in req.enabled
                   and deliveries[o.id].fulfilled and (deliveries[o.id].arrive or 0) > o.due},
        partial={o.id: True for o in orders if f"partial:{o.id}" in req.enabled
                 and deliveries[o.id].fulfilled and deliveries[o.id].qty < o.qty},
        defer={o.id: True for o in orders if f"defer:{o.id}" in req.enabled and not deliveries[o.id].fulfilled},
        contingency="cont" in req.enabled,
    )
    plan = Plan(deliveries=deliveries, allocations=allocations, purchases=purchases, pickups=pickups,
                authorizations=auth)
    costs = compute_costs(w, plan)
    if not (costs.spend > (req.budget_override or w.budget.ceiling)):
        plan.authorizations.contingency = False  # reserve not actually drawn
    return SolveResult(name, plan, compute_costs(w, plan), [], wall, len(assumption_names), stats)
