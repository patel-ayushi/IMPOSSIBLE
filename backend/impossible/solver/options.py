"""The negotiation action space.

Every decision the solver may use must first be *offered* by the agent that
owns it. An option id encodes the owner and the decision:

  tr:<order>:<truck>:<route>   ATLAS  transport an order on a truck + route
  fix:<order>                  ATLAS  hold the originally proposed departure
  lot:<order>:<lot>            VAULT  source an order from an inventory lot
  fixres:<order>:<lot>         VAULT  hold the originally proposed reservation qty
  partial:<order>              VAULT  ship a customer-authorized partial quantity
  sup:<order>:<supplier>       NOVA   buy an order's units from a supplier
  fixsup:<order>:<supplier>    NOVA   hold the originally proposed purchase qty
  pick:<supplier>:<truck>      NOVA   collect supplier goods with a truck
  fixpick:<supplier>           NOVA   hold the originally proposed pickup slot
  ext:<order>                  PULSE  use the customer-authorized window extension
  defer:<order>                PULSE  defer a deferrable order to the next shift
  cont                         LEDGER release the contingency reserve

``fix*`` options are *holds*: they are active until the owner concedes them.
All other options are *grants*: they are inactive until the owner offers them.
"""

from __future__ import annotations

from pydantic import BaseModel

from impossible.domain.models import Plan, World
from impossible.solver.validator import fmt_t


class Option(BaseModel):
    id: str
    owner: str
    kind: str
    hold: bool = False
    order: str | None = None
    truck: str | None = None
    route: str | None = None
    lot: str | None = None
    supplier: str | None = None
    description: str


OWNER_BY_KIND = {
    "tr": "ATLAS", "fix": "ATLAS",
    "lot": "VAULT", "fixres": "VAULT", "partial": "VAULT",
    "sup": "NOVA", "fixsup": "NOVA", "pick": "NOVA", "fixpick": "NOVA",
    "ext": "PULSE", "defer": "PULSE",
    "cont": "LEDGER",
}


def option_kind(option_id: str) -> str:
    return option_id.split(":", 1)[0]


def owner_of(option_id: str) -> str:
    return OWNER_BY_KIND[option_kind(option_id)]


def option_universe(world: World) -> dict[str, Option]:
    """All grant options physically meaningful in the current world."""
    out: dict[str, Option] = {}
    for o in world.orders.values():
        for r in world.routes.values():
            if r.order != o.id:
                continue
            for t in world.trucks.values():
                if not world.truck_compatible(o.id, t.id, r.id):
                    continue
                oid = f"tr:{o.id}:{t.id}:{r.id}"
                out[oid] = Option(id=oid, owner="ATLAS", kind="tr", order=o.id, truck=t.id, route=r.id,
                                  description=f"Ship {o.id} on {t.name} via {r.label} ({r.minutes} min, ${r.cost + t.trip_cost})")
        for lot in world.lots.values():
            if lot.product == o.product:
                oid = f"lot:{o.id}:{lot.id}"
                out[oid] = Option(id=oid, owner="VAULT", kind="lot", order=o.id, lot=lot.id,
                                  description=f"Allocate {o.id} from lot {lot.id} at {world.warehouses[lot.warehouse].name}")
        for s in world.suppliers.values():
            if s.product == o.product:
                oid = f"sup:{o.id}:{s.id}"
                out[oid] = Option(id=oid, owner="NOVA", kind="sup", order=o.id, supplier=s.id,
                                  description=f"Buy units for {o.id} from {s.name} (${s.unit_cost}/u, ready {fmt_t(s.lead)})")
        if o.min_qty is not None and o.priority != "critical":
            oid = f"partial:{o.id}"
            out[oid] = Option(id=oid, owner="VAULT", kind="partial", order=o.id,
                              description=f"Ship partial {o.id}: at least {o.min_qty} of {o.qty} units (customer-authorized)")
        if o.max_ext > 0:
            oid = f"ext:{o.id}"
            out[oid] = Option(id=oid, owner="PULSE", kind="ext", order=o.id,
                              description=f"Renegotiate {o.id} window +{o.max_ext} min (latest {fmt_t(o.due + o.max_ext)})")
        if o.deferrable and o.priority != "critical":
            oid = f"defer:{o.id}"
            out[oid] = Option(id=oid, owner="PULSE", kind="defer", order=o.id,
                              description=f"Defer {o.id} ({o.customer}) to the next shift")
    for s in world.suppliers.values():
        if s.pickup_minutes is None:
            continue
        for t in world.trucks.values():
            if t.active and t.home == s.warehouse and (t.refrigerated or not world.products[s.product].cold):
                oid = f"pick:{s.id}:{t.id}"
                out[oid] = Option(id=oid, owner="NOVA", kind="pick", supplier=s.id, truck=t.id,
                                  description=f"Collect from {s.name} with {t.name} ({s.pickup_minutes} min round trip)")
    if world.budget.contingency > 0:
        out["cont"] = Option(id="cont", owner="LEDGER", kind="cont",
                             description=f"Release ${world.budget.contingency:,} contingency reserve")
    return out


def hold_options(world: World, plan: Plan) -> dict[str, Option]:
    """Holds implied by a proposed plan: each agent initially insists on its proposal."""
    out: dict[str, Option] = {}
    for d in plan.deliveries.values():
        if d.fulfilled and d.truck and d.route and d.depart is not None:
            oid = f"fix:{d.order}"
            out[oid] = Option(id=oid, owner="ATLAS", kind="fix", hold=True, order=d.order, truck=d.truck,
                              route=d.route,
                              description=f"Allow rescheduling {d.order} (proposed: {world.trucks[d.truck].name} at {fmt_t(d.depart)})")
    for a in plan.allocations:
        oid = f"fixres:{a.order}:{a.lot}"
        out[oid] = Option(id=oid, owner="VAULT", kind="fixres", hold=True, order=a.order, lot=a.lot,
                          description=f"Allow re-allocating {a.order}'s reservation ({a.qty} units of {a.lot})")
    for p in plan.purchases:
        oid = f"fixsup:{p.order}:{p.supplier}"
        out[oid] = Option(id=oid, owner="NOVA", kind="fixsup", hold=True, order=p.order, supplier=p.supplier,
                          description=f"Allow revising {p.order}'s purchase ({p.qty} units from {world.suppliers[p.supplier].name})")
    for p in plan.pickups:
        oid = f"fixpick:{p.supplier}"
        out[oid] = Option(id=oid, owner="NOVA", kind="fixpick", hold=True, supplier=p.supplier, truck=p.truck,
                          description=f"Allow re-planning the {world.suppliers[p.supplier].name} pickup (proposed: "
                                      f"{world.trucks[p.truck].name} {fmt_t(p.start)}-{fmt_t(p.end)})")
    return out


def proposal_grants(plan: Plan) -> set[str]:
    """Grant options already exercised by the round-0 proposals."""
    out: set[str] = set()
    for d in plan.deliveries.values():
        if d.fulfilled and d.truck and d.route:
            out.add(f"tr:{d.order}:{d.truck}:{d.route}")
    for a in plan.allocations:
        out.add(f"lot:{a.order}:{a.lot}")
    for p in plan.purchases:
        out.add(f"sup:{p.order}:{p.supplier}")
    for p in plan.pickups:
        out.add(f"pick:{p.supplier}:{p.truck}")
    return out
