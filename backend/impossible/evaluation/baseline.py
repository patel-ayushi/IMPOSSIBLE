"""Graph-free baseline coordinator.

Same five agents, same round-0 proposals, same deterministic validator, same
round budget. What it does NOT have:

  * no shared commitment graph - each agent only learns about violations on
    resources it owns (the validator acts as a referee that reports per
    resource), and never sees dependency chains;
  * no global arbitration - each violation is repaired locally by the
    resource owner with a fixed, documented priority rule
    (higher-priority order keeps the resource; the loser takes its next
    local alternative).

This is a common real-world coordination pattern (local repair with a
referee), not a strawman: it uses the same alternatives the IMPOSSIBLE
agents have, including window extensions, partials, deferrals and the
contingency reserve.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from impossible.agents.policies import AGENTS, earliest_slot
from impossible.domain.commitments import drafts_to_plan
from impossible.domain.models import PRIORITY_RANK, Allocation, Delivery, Pickup, Plan, Purchase, World
from impossible.solver.validator import compute_costs, supplier_ready_time, validate


@dataclass
class BaselineResult:
    feasible: bool
    rounds: int
    invalid_agreements_blocked: int
    initial_violations: int
    plan: Plan | None
    costs: dict | None
    log: list[str] = field(default_factory=list)
    wall_ms: float = 0.0

    def summary(self) -> dict:
        return {"feasible": self.feasible, "rounds": self.rounds,
                "invalid_agreements_blocked": self.invalid_agreements_blocked,
                "initial_violations": self.initial_violations, "costs": self.costs, "log": self.log[-25:],
                "wall_ms": round(self.wall_ms, 2)}


def _busy(plan: Plan, world: World, truck: str, exclude_order: str | None = None, exclude_pickup: str | None = None):
    out = []
    for d in plan.deliveries.values():
        if d.fulfilled and d.truck == truck and d.order != exclude_order and d.depart is not None:
            out.append((d.depart, d.depart + 2 * world.routes[d.route].minutes))
    for p in plan.pickups:
        if p.truck == truck and p.supplier != exclude_pickup:
            out.append((p.start, p.end))
    return out


def _reroute(world: World, plan: Plan, order: str, not_before: int = 0, prefer_origin: str | None = None) -> bool:
    """ATLAS local repair: earliest feasible slot on any compatible truck/route it knows."""
    o = world.orders[order]
    d = plan.deliveries[order]
    best = None
    for r in world.routes.values():
        if r.order != order or (prefer_origin and r.origin != prefer_origin):
            continue
        for t in world.trucks.values():
            if not world.truck_compatible(order, t.id, r.id) or t.capacity < d.qty:
                continue
            dep = earliest_slot(_busy(plan, world, t.id, exclude_order=order), max(t.avail_from, not_before),
                                2 * r.minutes, t.avail_to)
            if dep is None:
                continue
            key = (max(0, dep + r.minutes - o.due), t.trip_cost + r.cost, t.id, r.id)
            if best is None or key < best[0]:
                best = (key, t, r, dep)
    if best is None:
        return False
    _, t, r, dep = best
    plan.deliveries[order] = Delivery(order=order, fulfilled=True, qty=d.qty, truck=t.id, route=r.id, depart=dep,
                                      arrive=dep + r.minutes, late=max(0, dep + r.minutes - o.due))
    return True


def _defer(plan: Plan, order: str) -> None:
    plan.deliveries[order] = Delivery(order=order, fulfilled=False)
    plan.allocations = [a for a in plan.allocations if a.order != order]
    plan.purchases = [p for p in plan.purchases if p.order != order]
    plan.authorizations.defer[order] = True
    used = {p.supplier for p in plan.purchases}
    plan.pickups = [p for p in plan.pickups if p.supplier in used]


def _buy(world: World, plan: Plan, order: str, qty: int, log: list[str]) -> bool:
    """NOVA local repair: cheapest supplier with remaining capacity; arrange pickup if needed."""
    o = world.orders[order]
    used = {}
    for p in plan.purchases:
        used[p.supplier] = used.get(p.supplier, 0) + p.qty
    for s in sorted(world.suppliers.values(), key=lambda s: (s.unit_cost, s.id)):
        if s.product != o.product or s.max_qty - used.get(s.id, 0) < qty:
            continue
        if s.pickup_minutes is not None and not any(p.supplier == s.id for p in plan.pickups):
            trucks = sorted([t for t in world.trucks.values() if t.active and t.home == s.warehouse
                             and (t.refrigerated or not world.products[s.product].cold)], key=lambda t: (-t.capacity, t.id))
            placed = False
            for t in trucks:
                start = earliest_slot(_busy(plan, world, t.id), max(t.avail_from, s.lead - s.pickup_minutes // 2),
                                      s.pickup_minutes, t.avail_to)
                if start is not None:
                    plan.pickups.append(Pickup(supplier=s.id, truck=t.id, start=start, end=start + s.pickup_minutes))
                    placed = True
                    break
            if not placed:
                continue
        ready = supplier_ready_time(world, plan, s.id) or s.lead
        plan.purchases.append(Purchase(order=order, supplier=s.id, qty=qty, ready_at=ready))
        log.append(f"NOVA buys {qty} for {order} from {s.name}")
        return True
    return False


def run_baseline(world: World, max_rounds: int = 6) -> BaselineResult:
    t0 = time.perf_counter()
    drafts = []
    for code in ("PULSE", "VAULT", "NOVA", "ATLAS"):
        drafts += AGENTS[code].propose(world)
    plan = drafts_to_plan(world, drafts)
    log: list[str] = []
    blocked = 0
    initial = len(validate(world, plan))
    for rnd in range(1, max_rounds + 1):
        violations = validate(world, plan)
        if not violations:
            c = compute_costs(world, plan)
            return BaselineResult(True, rnd - 1, blocked, initial, plan, c.model_dump(), log,
                                  (time.perf_counter() - t0) * 1000)
        blocked += 1
        log.append(f"round {rnd}: agreement blocked ({len(violations)} violations)")
        handled: set[str] = set()
        for v in violations:
            key = v.constraint
            if key in handled:
                continue
            handled.add(key)
            orders = sorted(v.orders, key=lambda o: (PRIORITY_RANK[world.orders[o].priority], world.orders[o].due))
            if v.kind == "TRUCK_DOUBLE_BOOKED":
                loser = orders[-1] if orders else None
                if loser and len(orders) >= 2:
                    ok = _reroute(world, plan, loser)
                    log.append(f"ATLAS moves {loser} ({'ok' if ok else 'no slot'})")
                elif loser:  # delivery vs pickup: logistics has priority over procurement locally
                    for p in list(plan.pickups):
                        if p.truck == v.resource:
                            s = world.suppliers[p.supplier]
                            plan.pickups.remove(p)
                            ok = False
                            for t in sorted(world.trucks.values(), key=lambda t: (-t.capacity, t.id)):
                                if not t.active or t.home != s.warehouse or (world.products[s.product].cold and not t.refrigerated):
                                    continue
                                st = earliest_slot(_busy(plan, world, t.id), max(t.avail_from, s.lead - s.pickup_minutes // 2),
                                                   s.pickup_minutes, t.avail_to)
                                if st is not None:
                                    plan.pickups.append(Pickup(supplier=s.id, truck=t.id, start=st, end=st + s.pickup_minutes))
                                    ok = True
                                    break
                            log.append(f"NOVA moves pickup at {s.name} ({'ok' if ok else 'no truck'})")
                            if not ok:
                                plan.pickups.append(p)
                            break
            elif v.kind in ("DEPENDENCY_TIMING", "PICKUP_MISSING"):
                for o in orders:
                    ready = max([supplier_ready_time(world, plan, p.supplier) or 0 for p in plan.purchases if p.order == o] or [0])
                    ok = _reroute(world, plan, o, not_before=ready)
                    log.append(f"ATLAS delays {o} until stock is ready ({'ok' if ok else 'no slot'})")
            elif v.kind == "DEADLINE_MISSED":
                for o in orders:
                    oo = world.orders[o]
                    if oo.max_ext > 0 and not plan.authorizations.extension.get(o):
                        plan.authorizations.extension[o] = True
                        log.append(f"PULSE extends {o} window")
                    elif oo.deferrable and oo.priority != "critical":
                        _defer(plan, o)
                        log.append(f"PULSE defers {o}")
            elif v.kind in ("UNCOVERED_DEMAND", "STOCK_OVERSUBSCRIBED"):
                if v.kind == "STOCK_OVERSUBSCRIBED" and v.resource:
                    over = (v.claimed or 0) - (v.available or 0)
                    for o in reversed(orders):
                        a = next((x for x in plan.allocations if x.order == o and x.lot == v.resource), None)
                        if a and over > 0:
                            cut = min(over, a.qty)
                            a.qty -= cut
                            over -= cut
                            log.append(f"VAULT cuts {cut} from {o}")
                    plan.allocations = [a for a in plan.allocations if a.qty > 0]
                for o in orders:
                    d = plan.deliveries[o]
                    if not d.fulfilled:
                        continue
                    covered = sum(a.qty for a in plan.allocations if a.order == o) + sum(p.qty for p in plan.purchases if p.order == o)
                    if covered < d.qty and not _buy(world, plan, o, d.qty - covered, log):
                        oo = world.orders[o]
                        if oo.min_qty is not None and covered >= oo.min_qty and oo.priority != "critical":
                            plan.deliveries[o] = d.model_copy(update={"qty": covered})
                            plan.authorizations.partial[o] = True
                            log.append(f"VAULT ships partial {o}")
            elif v.kind == "ROUTING_INVALID" and orders:
                o = orders[0]
                lot = next((a.lot for a in plan.allocations if a.order == o), None)
                if lot:
                    ok = _reroute(world, plan, o, prefer_origin=world.lots[lot].warehouse)
                    log.append(f"ATLAS reroutes {o} from {world.lots[lot].warehouse} ({'ok' if ok else 'none'})")
            elif v.kind in ("TRUCK_CAPACITY", "TRUCK_UNAVAILABLE"):
                for o in orders:
                    ok = _reroute(world, plan, o)
                    log.append(f"ATLAS replaces truck for {o} ({'ok' if ok else 'none'})")
            elif v.kind == "BUDGET_EXCEEDED":
                if world.budget.contingency and not plan.authorizations.contingency:
                    plan.authorizations.contingency = True
                    log.append("LEDGER releases contingency")
                else:
                    cands = [o for o in world.orders.values() if o.deferrable and o.priority != "critical"
                             and plan.deliveries[o.id].fulfilled]
                    if cands:
                        o = sorted(cands, key=lambda o: (o.unit_value * o.qty, o.id))[0]
                        _defer(plan, o.id)
                        log.append(f"LEDGER refuses funding; {o.id} deferred")
            elif v.kind == "SUPPLIER_OVERSUBSCRIBED" and v.resource:
                over = (v.claimed or 0) - (v.available or 0)
                for p in sorted([p for p in plan.purchases if p.supplier == v.resource],
                                key=lambda p: PRIORITY_RANK[world.orders[p.order].priority], reverse=True):
                    if over <= 0:
                        break
                    cut = min(over, p.qty)
                    p.qty -= cut
                    over -= cut
                    _buy(world, plan, p.order, cut, log)
                plan.purchases = [p for p in plan.purchases if p.qty > 0]
    ok = not validate(world, plan)
    c = compute_costs(world, plan)
    return BaselineResult(ok, max_rounds, blocked if not ok else blocked, initial, plan if ok else None,
                          c.model_dump() if ok else None, log, (time.perf_counter() - t0) * 1000)
