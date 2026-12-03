"""Negotiation helpers shared by the LangGraph orchestrator and tests."""

from __future__ import annotations

from impossible.domain.models import Plan, World
from impossible.solver.options import Option


def screen_option(world: World, op: Option, enabled: set[str]) -> tuple[bool, str]:
    """Individual hard-constraint screen for a counteroffer before it enters the pool.

    This is deliberately local: it rejects offers that cannot work on their own
    (e.g. a truck too small for any authorized quantity). Global feasibility is
    decided later by the solver + validator.
    """
    if op.kind == "tr":
        o = world.orders[op.order]
        t = world.trucks[op.truck]
        r = world.routes[op.route]
        min_q = world.min_deliverable(o.id) if (f"partial:{o.id}" in enabled and o.priority != "critical") else o.qty
        if not t.active:
            return False, f"{t.name} is out of service"
        if t.capacity < min_q:
            return False, f"{t.name} holds {t.capacity} units; {o.id} needs at least {min_q}"
        if t.avail_to - t.avail_from < 2 * r.minutes:
            return False, f"{t.name}'s availability window is shorter than the {2 * r.minutes}-minute round trip"
        if t.avail_from + r.minutes > o.due + o.max_ext:
            return False, f"Earliest arrival {t.avail_from + r.minutes} misses even the extended window"
        return True, "capacity, cold-chain, base and window screens passed"
    if op.kind == "pick":
        t = world.trucks[op.truck]
        s = world.suppliers[op.supplier]
        if not t.active:
            return False, f"{t.name} is out of service"
        if s.pickup_minutes is not None and t.avail_to - max(t.avail_from, s.lead - s.pickup_minutes // 2) < s.pickup_minutes:
            return False, f"{t.name} cannot complete the pickup inside its window"
        return True, "pickup slot exists inside the truck window"
    if op.kind == "sup":
        s = world.suppliers[op.supplier]
        if s.max_qty <= 0:
            return False, f"{s.name} has no capacity"
        return True, "supplier carries the product and has capacity"
    if op.kind == "partial":
        o = world.orders[op.order]
        if o.min_qty is None or o.priority == "critical":
            return False, "customer has not authorized partial delivery"
        return True, f"customer authorized >= {o.min_qty} units"
    if op.kind == "ext":
        o = world.orders[op.order]
        if o.max_ext <= 0:
            return False, "no authorized window extension"
        return True, f"customer authorized +{o.max_ext} min"
    if op.kind == "defer":
        o = world.orders[op.order]
        if not o.deferrable or o.priority == "critical":
            return False, "order is not deferrable"
        return True, "order is contractually deferrable"
    if op.kind == "cont":
        if world.budget.contingency <= 0:
            return False, "no contingency reserve"
        return True, f"${world.budget.contingency:,} reserve is pre-authorized"
    return True, "hold released"


def options_used(plan: Plan, proposal: Plan) -> set[str]:
    """Which grants a plan exercises and which holds it had to break."""
    used: set[str] = set()
    for d in plan.deliveries.values():
        p = proposal.deliveries.get(d.order)
        if d.fulfilled:
            used.add(f"tr:{d.order}:{d.truck}:{d.route}")
        else:
            used.add(f"defer:{d.order}")
        if p and p.fulfilled and (not d.fulfilled or (p.truck, p.route, p.depart) != (d.truck, d.route, d.depart)):
            used.add(f"fix:{d.order}")
    pa = {(a.order, a.lot): a.qty for a in proposal.allocations}
    na = {(a.order, a.lot): a.qty for a in plan.allocations}
    for k, q in na.items():
        used.add(f"lot:{k[0]}:{k[1]}")
    for k, q in pa.items():
        if na.get(k) != q:
            used.add(f"fixres:{k[0]}:{k[1]}")
    pp = {(x.order, x.supplier): x.qty for x in proposal.purchases}
    npur = {(x.order, x.supplier): x.qty for x in plan.purchases}
    for k in npur:
        used.add(f"sup:{k[0]}:{k[1]}")
    for k, q in pp.items():
        if npur.get(k) != q:
            used.add(f"fixsup:{k[0]}:{k[1]}")
    ppk = {x.supplier: (x.truck, x.start) for x in proposal.pickups}
    npk = {x.supplier: (x.truck, x.start) for x in plan.pickups}
    for s, (t, _) in npk.items():
        used.add(f"pick:{s}:{t}")
    for s, v in ppk.items():
        if npk.get(s) != v:
            used.add(f"fixpick:{s}")
    a = plan.authorizations
    used |= {f"ext:{o}" for o, v in a.extension.items() if v}
    used |= {f"partial:{o}" for o, v in a.partial.items() if v}
    if a.contingency:
        used.add("cont")
    return used


def in_scope(op: Option, orders: set[str], resources: set[str]) -> bool:
    if op.kind == "cont":
        return "budget" in resources
    if op.order and op.order in orders:
        return True
    return any(x and x in resources for x in (op.truck, op.lot, op.supplier))
