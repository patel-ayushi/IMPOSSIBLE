"""Commitment protocol: the unit agents promise, the graph stores and the solver arbitrates.

Lifecycle:  DRAFT -> PROPOSED -> CONFLICTED -> NEGOTIATING -> ACCEPTED | REJECTED
            ACCEPTED -> FULFILLED | SUPERSEDED
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from impossible.domain.models import (
    Allocation,
    Authorizations,
    Delivery,
    Pickup,
    Plan,
    Purchase,
    World,
)
from impossible.solver.validator import fmt_t

CommitmentKind = Literal["PROMISE", "TRANSPORT", "RESERVE", "PROCURE", "PICKUP", "FUND"]
STATUSES = ("DRAFT", "PROPOSED", "CONFLICTED", "NEGOTIATING", "ACCEPTED", "REJECTED", "FULFILLED", "SUPERSEDED")
ACTIVE_STATUSES = ["PROPOSED", "CONFLICTED", "NEGOTIATING", "ACCEPTED"]

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "DRAFT": {"PROPOSED"},
    "PROPOSED": {"CONFLICTED", "ACCEPTED", "REJECTED", "NEGOTIATING"},
    "CONFLICTED": {"NEGOTIATING", "REJECTED", "ACCEPTED"},
    "NEGOTIATING": {"ACCEPTED", "REJECTED"},
    "ACCEPTED": {"FULFILLED", "SUPERSEDED"},
    "REJECTED": set(),
    "FULFILLED": set(),
    "SUPERSEDED": set(),
}


class AllocationEdge(BaseModel):
    label: Literal["Truck", "InventoryLot", "Supplier", "Budget", "DeliveryWindow"]
    resource: str  # local key (e.g. "T1", "budget", "DW-O1")
    qty: int = 0
    start: int = 0
    end: int = 0
    amount: int = 0


class CommitmentDraft(BaseModel):
    key: str
    kind: CommitmentKind
    agent: str
    order: str | None = None
    truck: str | None = None
    route: str | None = None
    lot: str | None = None
    supplier: str | None = None
    qty: int = 0
    start: int | None = None
    end: int | None = None
    arrive: int | None = None
    ready_at: int | None = None
    deliver_by: int | None = None
    ext_authorized: bool = False
    cost: int = 0
    funds: str | None = None
    description: str
    conditions: str = ""
    evidence: str = ""
    allocations: list[AllocationEdge] = []


# ------------------------------------------------------------------ builders


def promise(world: World, order: str, qty: int, deliver_by: int, ext: bool = False, evidence: str = "") -> CommitmentDraft:
    o = world.orders[order]
    return CommitmentDraft(
        key=f"PROMISE:{order}", kind="PROMISE", agent="PULSE", order=order, qty=qty, deliver_by=deliver_by,
        ext_authorized=ext,
        description=f"Promise {o.customer} {qty} x {order} by {fmt_t(deliver_by)}",
        conditions="transport arrives before deliver_by; quantity fully sourced", evidence=evidence,
        allocations=[AllocationEdge(label="DeliveryWindow", resource=f"DW-{order}", qty=qty, start=0, end=deliver_by)],
    )


def transport(world: World, order: str, truck: str, route: str, depart: int, qty: int, evidence: str = "") -> CommitmentDraft:
    r = world.routes[route]
    t = world.trucks[truck]
    return CommitmentDraft(
        key=f"TRANSPORT:{order}", kind="TRANSPORT", agent="ATLAS", order=order, truck=truck, route=route, qty=qty,
        start=depart, end=depart + 2 * r.minutes, arrive=depart + r.minutes, cost=t.trip_cost + r.cost,
        description=f"{t.name} carries {qty} x {order} via {r.label}, departs {fmt_t(depart)}, arrives {fmt_t(depart + r.minutes)}",
        conditions="truck exclusive for the round trip; stock ready before departure", evidence=evidence,
        allocations=[AllocationEdge(label="Truck", resource=truck, qty=qty, start=depart, end=depart + 2 * r.minutes)],
    )


def reserve(world: World, order: str, lot: str, qty: int, evidence: str = "") -> CommitmentDraft:
    return CommitmentDraft(
        key=f"RESERVE:{order}:{lot}", kind="RESERVE", agent="VAULT", order=order, lot=lot, qty=qty,
        description=f"Reserve {qty} units of lot {lot} for {order}",
        conditions="physical stock never negative", evidence=evidence,
        allocations=[AllocationEdge(label="InventoryLot", resource=lot, qty=qty)],
    )


def procure(world: World, order: str, supplier: str, qty: int, ready_at: int, evidence: str = "") -> CommitmentDraft:
    s = world.suppliers[supplier]
    return CommitmentDraft(
        key=f"PROCURE:{order}:{supplier}", kind="PROCURE", agent="NOVA", order=order, supplier=supplier, qty=qty,
        ready_at=ready_at, cost=qty * s.unit_cost,
        description=f"Buy {qty} units from {s.name} for {order} (${qty * s.unit_cost:,}), ready {fmt_t(ready_at)}",
        conditions="supplier capacity; lead time", evidence=evidence,
        allocations=[AllocationEdge(label="Supplier", resource=supplier, qty=qty)],
    )


def pickup(world: World, supplier: str, truck: str, start: int, qty: int, evidence: str = "") -> CommitmentDraft:
    s = world.suppliers[supplier]
    t = world.trucks[truck]
    assert s.pickup_minutes is not None
    return CommitmentDraft(
        key=f"PICKUP:{supplier}", kind="PICKUP", agent="NOVA", supplier=supplier, truck=truck, qty=qty, start=start,
        end=start + s.pickup_minutes, cost=t.trip_cost,
        description=f"{t.name} collects {qty} units at {s.name} {fmt_t(start)}-{fmt_t(start + s.pickup_minutes)}",
        conditions="truck exclusive; arrive after goods are ready", evidence=evidence,
        allocations=[AllocationEdge(label="Truck", resource=truck, qty=qty, start=start, end=start + s.pickup_minutes)],
    )


def fund(target: CommitmentDraft, evidence: str = "") -> CommitmentDraft:
    return CommitmentDraft(
        key=f"FUND:{target.key}", kind="FUND", agent="LEDGER", order=target.order, funds=target.key, cost=target.cost,
        description=f"Fund ${target.cost:,} for {target.kind.lower()} {target.order or target.supplier}",
        conditions="total funded <= authorized budget", evidence=evidence,
        allocations=[AllocationEdge(label="Budget", resource="budget", amount=target.cost)],
    )


# ------------------------------------------------------------------ conversions


def drafts_to_plan(world: World, drafts: list[CommitmentDraft], auth: Authorizations | None = None) -> Plan:
    """Merge independent drafts into one concrete plan (as if every proposal were accepted)."""
    deliveries: dict[str, Delivery] = {o: Delivery(order=o, fulfilled=False) for o in world.orders}
    allocations, purchases, pickups = [], [], []
    for d in drafts:
        if d.kind == "TRANSPORT" and d.order:
            o = world.orders[d.order]
            arrive = d.arrive if d.arrive is not None else 0
            deliveries[d.order] = Delivery(order=d.order, fulfilled=True, qty=d.qty, truck=d.truck, route=d.route,
                                           depart=d.start, arrive=arrive, late=max(0, arrive - o.due))
        elif d.kind == "RESERVE" and d.order and d.lot:
            allocations.append(Allocation(order=d.order, lot=d.lot, qty=d.qty))
        elif d.kind == "PROCURE" and d.order and d.supplier:
            purchases.append(Purchase(order=d.order, supplier=d.supplier, qty=d.qty, ready_at=d.ready_at or 0))
        elif d.kind == "PICKUP" and d.supplier and d.truck and d.start is not None and d.end is not None:
            pickups.append(Pickup(supplier=d.supplier, truck=d.truck, start=d.start, end=d.end))
    return Plan(deliveries=deliveries, allocations=allocations, purchases=purchases, pickups=pickups,
                authorizations=auth or Authorizations())


def plan_to_drafts(world: World, plan: Plan) -> list[CommitmentDraft]:
    """Express a verified plan as commitments owned by the responsible agents."""
    out: list[CommitmentDraft] = []
    a = plan.authorizations
    for d in plan.deliveries.values():
        o = world.orders[d.order]
        if not d.fulfilled:
            continue
        ext = bool(a.extension.get(d.order))
        out.append(promise(world, d.order, d.qty, o.due + (o.max_ext if ext else 0), ext=ext))
        assert d.truck and d.route and d.depart is not None
        out.append(transport(world, d.order, d.truck, d.route, d.depart, d.qty))
    for al in plan.allocations:
        out.append(reserve(world, al.order, al.lot, al.qty))
    for p in plan.pickups:
        qty = sum(x.qty for x in plan.purchases if x.supplier == p.supplier)
        out.append(pickup(world, p.supplier, p.truck, p.start, qty))
    for pu in plan.purchases:
        out.append(procure(world, pu.order, pu.supplier, pu.qty, pu.ready_at))
    for c in list(out):
        if c.cost > 0:
            out.append(fund(c))
    return out
