"""Deterministic, solver-independent plan validator.

This module is the referee. It never searches; it only checks a concrete plan
against the authoritative World and the authorizations granted during
negotiation. Every plan (round-0 merge, solver candidate, LLM suggestion,
baseline agreement) must pass ``validate`` before it can be committed.
"""

from __future__ import annotations

from collections import defaultdict

from impossible.domain.models import (
    PRIORITY_WEIGHT,
    CostBreakdown,
    Plan,
    Violation,
    World,
)


def fmt_t(minutes: int | None) -> str:
    """Render shift minutes as a clock time starting at 06:00."""
    if minutes is None:
        return "--:--"
    total = 6 * 60 + minutes
    return f"{(total // 60) % 24:02d}:{total % 60:02d}"


def supplier_ready_time(world: World, plan: Plan, supplier_id: str) -> int | None:
    s = world.suppliers[supplier_id]
    if s.pickup_minutes is None:
        return s.lead
    ends = [p.end for p in plan.pickups if p.supplier == supplier_id]
    return min(ends) if ends else None


def compute_costs(world: World, plan: Plan) -> CostBreakdown:
    cb = CostBreakdown()
    for o in world.orders.values():
        d = plan.deliveries.get(o.id)
        delivered = d.qty if d and d.fulfilled else 0
        cb.demanded_units += o.qty
        cb.delivered_units += delivered
        w = PRIORITY_WEIGHT[o.priority]
        cb.unmet_value += w * o.unit_value * (o.qty - delivered)
        if d and d.fulfilled:
            cb.lateness_penalty += round(w * o.penalty_per_hour * d.late / 60)
            if d.truck and d.route:
                cb.transport += world.trucks[d.truck].trip_cost + world.routes[d.route].cost
        if o.priority in ("critical", "high") and (not d or not d.fulfilled or delivered < o.qty):
            cb.unfulfilled_priority_orders += 1
    for p in plan.pickups:
        cb.transport += world.trucks[p.truck].trip_cost
    for pu in plan.purchases:
        cb.procurement += pu.qty * world.suppliers[pu.supplier].unit_cost
    cb.spend = cb.transport + cb.procurement
    cb.objective = cb.spend + cb.lateness_penalty + cb.unmet_value
    return cb


def validate(world: World, plan: Plan) -> list[Violation]:
    v: list[Violation] = []
    auth = plan.authorizations
    truck_intervals: dict[str, list[tuple[int, int, str]]] = defaultdict(list)

    alloc_by_order: dict[str, int] = defaultdict(int)
    for a in plan.allocations:
        if a.qty < 0:
            v.append(Violation(kind="STOCK_OVERSUBSCRIBED", constraint=f"inventory:{a.lot}", resource=a.lot,
                               orders=[a.order], detail=f"Negative allocation {a.qty} from lot {a.lot}"))
        alloc_by_order[a.order] += a.qty
    purch_by_order: dict[str, int] = defaultdict(int)
    for pu in plan.purchases:
        purch_by_order[pu.order] += pu.qty

    # ---- orders, deliveries, deadlines, policies
    for o in world.orders.values():
        d = plan.deliveries.get(o.id)
        fulfilled = bool(d and d.fulfilled)
        if not fulfilled:
            if o.priority == "critical":
                v.append(Violation(kind="POLICY_VIOLATION", constraint=f"critical_fulfillment:{o.id}",
                                   orders=[o.id], detail=f"Critical order {o.id} ({o.customer}) is not delivered"))
            elif not (o.deferrable and auth.defer.get(o.id)):
                v.append(Violation(kind="POLICY_VIOLATION", constraint=f"no_unauthorized_defer:{o.id}",
                                   orders=[o.id], detail=f"Order {o.id} dropped without an authorized deferral"))
            if alloc_by_order[o.id] or purch_by_order[o.id]:
                v.append(Violation(kind="POLICY_VIOLATION", constraint=f"orphan_stock:{o.id}", orders=[o.id],
                                   detail=f"Stock is reserved for undelivered order {o.id}"))
            continue
        assert d is not None
        partial_ok = o.min_qty is not None and auth.partial.get(o.id, False)
        min_q = o.min_qty if partial_ok else o.qty
        if o.priority == "critical":
            min_q = o.qty
        if d.qty < min_q or d.qty > o.qty:
            v.append(Violation(kind="POLICY_VIOLATION", constraint=f"quantity:{o.id}", orders=[o.id],
                               detail=f"Order {o.id} delivers {d.qty} units; authorized range is {min_q}-{o.qty}",
                               claimed=d.qty, available=min_q))
        covered = alloc_by_order[o.id] + purch_by_order[o.id]
        if covered != d.qty:
            v.append(Violation(kind="UNCOVERED_DEMAND", constraint=f"coverage:{o.id}", orders=[o.id],
                               detail=f"Order {o.id} ships {d.qty} units but only {covered} are sourced",
                               claimed=d.qty, available=covered))
        if not d.truck or not d.route or d.depart is None:
            v.append(Violation(kind="POLICY_VIOLATION", constraint=f"transport:{o.id}", orders=[o.id],
                               detail=f"Order {o.id} has no transport assignment"))
            continue
        t = world.trucks.get(d.truck)
        r = world.routes.get(d.route)
        if t is None or r is None or r.order != o.id:
            v.append(Violation(kind="ROUTING_INVALID", constraint=f"route:{o.id}", orders=[o.id],
                               detail=f"Route {d.route} does not serve order {o.id}"))
            continue
        arrive = d.depart + r.minutes
        ret = d.depart + 2 * r.minutes
        if d.arrive is not None and d.arrive != arrive:
            v.append(Violation(kind="ROUTING_INVALID", constraint=f"route_time:{o.id}", orders=[o.id],
                               detail=f"Declared arrival {fmt_t(d.arrive)} != physical arrival {fmt_t(arrive)}"))
        truck_intervals[t.id].append((d.depart, ret, f"delivery {o.id}"))
        if not t.active:
            v.append(Violation(kind="TRUCK_UNAVAILABLE", constraint=f"truck_window:{t.id}", resource=t.id,
                               orders=[o.id], detail=f"{t.name} is out of service"))
        elif d.depart < t.avail_from or ret > t.avail_to:
            v.append(Violation(kind="TRUCK_UNAVAILABLE", constraint=f"truck_window:{t.id}", resource=t.id,
                               orders=[o.id],
                               detail=f"{t.name} available {fmt_t(t.avail_from)}-{fmt_t(t.avail_to)}, trip needs "
                                      f"{fmt_t(d.depart)}-{fmt_t(ret)}"))
        if t.home != r.origin:
            v.append(Violation(kind="ROUTING_INVALID", constraint=f"truck_base:{t.id}", resource=t.id, orders=[o.id],
                               detail=f"{t.name} is based at {t.home}; route {r.label} departs {r.origin}"))
        if world.is_cold(o.id) and not t.refrigerated:
            v.append(Violation(kind="TRUCK_INCOMPATIBLE", constraint=f"cold_chain:{o.id}", resource=t.id,
                               orders=[o.id], detail=f"{t.name} is not refrigerated; {o.id} is cold-chain"))
        if d.qty > t.capacity:
            v.append(Violation(kind="TRUCK_CAPACITY", constraint=f"capacity:{t.id}", resource=t.id, orders=[o.id],
                               detail=f"{d.qty} units exceed {t.name} capacity {t.capacity}",
                               claimed=d.qty, available=t.capacity))
        limit = o.due + (o.max_ext if auth.extension.get(o.id) else 0)
        if arrive > limit:
            v.append(Violation(kind="DEADLINE_MISSED", constraint=f"deadline:{o.id}", orders=[o.id],
                               detail=f"{o.id} arrives {fmt_t(arrive)}, latest authorized {fmt_t(limit)}",
                               claimed=arrive, available=limit))
        if d.late != max(0, arrive - o.due):
            v.append(Violation(kind="ROUTING_INVALID", constraint=f"lateness:{o.id}", orders=[o.id],
                               detail="Declared lateness does not match physical arrival"))
        # sourcing location + readiness
        for a in plan.allocations:
            if a.order == o.id:
                lot = world.lots[a.lot]
                if lot.warehouse != r.origin or lot.product != o.product:
                    v.append(Violation(kind="ROUTING_INVALID", constraint=f"origin:{o.id}", resource=a.lot,
                                       orders=[o.id],
                                       detail=f"Lot {a.lot} is at {lot.warehouse}; route departs {r.origin}"))
        for pu in plan.purchases:
            if pu.order == o.id:
                s = world.suppliers[pu.supplier]
                if s.warehouse != r.origin or s.product != o.product:
                    v.append(Violation(kind="ROUTING_INVALID", constraint=f"origin:{o.id}", resource=s.id,
                                       orders=[o.id], detail=f"{s.name} delivers to {s.warehouse}; route departs {r.origin}"))
                ready = supplier_ready_time(world, plan, s.id)
                if ready is None:
                    v.append(Violation(kind="PICKUP_MISSING", constraint=f"pickup:{s.id}", resource=s.id,
                                       orders=[o.id], detail=f"{s.name} requires a pickup trip; none scheduled"))
                elif d.depart < ready:
                    v.append(Violation(kind="DEPENDENCY_TIMING", constraint=f"lead_time:{s.id}", resource=s.id,
                                       orders=[o.id],
                                       detail=f"{o.id} departs {fmt_t(d.depart)} but stock from {s.name} is ready "
                                              f"{fmt_t(ready)}", claimed=d.depart, available=ready))

    # ---- inventory lots
    lot_use: dict[str, int] = defaultdict(int)
    lot_orders: dict[str, list[str]] = defaultdict(list)
    for a in plan.allocations:
        lot_use[a.lot] += a.qty
        lot_orders[a.lot].append(a.order)
    for lot_id, used in lot_use.items():
        lot = world.lots[lot_id]
        if used > lot.qty:
            v.append(Violation(kind="STOCK_OVERSUBSCRIBED", constraint=f"inventory:{lot_id}", resource=lot_id,
                               orders=sorted(set(lot_orders[lot_id])),
                               detail=f"Lot {lot_id} has {lot.qty} units; {used} reserved", claimed=used,
                               available=lot.qty))

    # ---- suppliers and pickups
    sup_use: dict[str, int] = defaultdict(int)
    sup_orders: dict[str, list[str]] = defaultdict(list)
    for pu in plan.purchases:
        sup_use[pu.supplier] += pu.qty
        sup_orders[pu.supplier].append(pu.order)
    for sid, used in sup_use.items():
        s = world.suppliers[sid]
        if used > s.max_qty:
            v.append(Violation(kind="SUPPLIER_OVERSUBSCRIBED", constraint=f"supplier_capacity:{sid}", resource=sid,
                               orders=sorted(set(sup_orders[sid])),
                               detail=f"{s.name} can supply {s.max_qty}; {used} ordered", claimed=used,
                               available=s.max_qty))
    for p in plan.pickups:
        s = world.suppliers[p.supplier]
        t = world.trucks[p.truck]
        truck_intervals[t.id].append((p.start, p.end, f"pickup {s.id}"))
        if s.pickup_minutes is None:
            continue
        if p.end - p.start != s.pickup_minutes:
            v.append(Violation(kind="ROUTING_INVALID", constraint=f"pickup_time:{s.id}", resource=s.id,
                               detail="Pickup duration does not match the supplier round trip"))
        if p.start + s.pickup_minutes // 2 < s.lead:
            v.append(Violation(kind="DEPENDENCY_TIMING", constraint=f"lead_time:{s.id}", resource=s.id,
                               detail=f"Pickup reaches {s.name} before goods are ready ({fmt_t(s.lead)})",
                               claimed=p.start + s.pickup_minutes // 2, available=s.lead))
        if not t.active or p.start < t.avail_from or p.end > t.avail_to:
            v.append(Violation(kind="TRUCK_UNAVAILABLE", constraint=f"truck_window:{t.id}", resource=t.id,
                               detail=f"{t.name} unavailable for pickup {fmt_t(p.start)}-{fmt_t(p.end)}"))
        if t.home != s.warehouse:
            v.append(Violation(kind="ROUTING_INVALID", constraint=f"truck_base:{t.id}", resource=t.id,
                               detail=f"{t.name} is based at {t.home}; {s.name} serves {s.warehouse}"))
        if world.products[s.product].cold and not t.refrigerated:
            v.append(Violation(kind="TRUCK_INCOMPATIBLE", constraint=f"cold_chain:{s.id}", resource=t.id,
                               detail=f"{t.name} is not refrigerated for cold pickup"))
        if sup_use.get(s.id, 0) > t.capacity:
            v.append(Violation(kind="TRUCK_CAPACITY", constraint=f"capacity:{t.id}", resource=t.id,
                               orders=sorted(set(sup_orders[s.id])),
                               detail=f"Pickup of {sup_use[s.id]} units exceeds {t.name} capacity {t.capacity}",
                               claimed=sup_use[s.id], available=t.capacity))

    # ---- truck exclusivity
    for tid, ivs in truck_intervals.items():
        ivs = sorted(ivs)
        for i in range(len(ivs)):
            for j in range(i + 1, len(ivs)):
                a, b = ivs[i], ivs[j]
                if a[0] < b[1] and b[0] < a[1]:
                    involved = [x.split(" ", 1)[1] for x in (a[2], b[2]) if x.startswith("delivery")]
                    v.append(Violation(kind="TRUCK_DOUBLE_BOOKED", constraint=f"exclusivity:{tid}", resource=tid,
                                       orders=involved,
                                       detail=f"{world.trucks[tid].name}: {a[2]} {fmt_t(a[0])}-{fmt_t(a[1])} overlaps "
                                              f"{b[2]} {fmt_t(b[0])}-{fmt_t(b[1])}"))

    # ---- budget
    cb = compute_costs(world, plan)
    ceiling = world.budget.ceiling + (world.budget.contingency if auth.contingency else 0)
    if cb.spend > ceiling:
        v.append(Violation(kind="BUDGET_EXCEEDED", constraint="budget", resource="budget",
                           detail=f"Spend ${cb.spend:,} exceeds authorized budget ${ceiling:,}", claimed=cb.spend,
                           available=ceiling))
    return v
