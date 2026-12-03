"""The five autonomous agents (policy-driven mode).

Each agent:
  * sees a bounded, role-specific view of the world (``view``),
  * proposes commitments that optimise its *own* objective (``propose``),
  * ranks the concessions it is willing to make, cheapest-for-itself first
    (``rank_concessions``),
  * votes on a verified candidate agreement (``vote``).

Policies are deterministic functions of the graph-loaded World, the
conflicts discovered in the graph and the negotiation history. Nothing here
is scripted per scenario.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pydantic import BaseModel

from impossible.domain.commitments import (
    CommitmentDraft,
    fund,
    pickup,
    procure,
    promise,
    reserve,
    transport,
)
from impossible.domain.models import PRIORITY_RANK, CostBreakdown, Plan, World
from impossible.solver.options import Option
from impossible.solver.validator import fmt_t


class Vote(BaseModel):
    agent: str
    verdict: str  # ACCEPT | ACCEPT_WITH_RESERVATIONS
    reason: str


@dataclass(frozen=True)
class AgentProfile:
    code: str
    name: str
    role: str
    objective: str
    color: str


PROFILES: dict[str, AgentProfile] = {
    "ATLAS": AgentProfile("ATLAS", "Atlas", "Logistics", "Minimize delivery lateness and transportation cost", "#22d3ee"),
    "NOVA": AgentProfile("NOVA", "Nova", "Procurement", "Maintain material availability at acceptable cost", "#a78bfa"),
    "VAULT": AgentProfile("VAULT", "Vault", "Warehouse", "Fulfil high-priority orders without exceeding physical stock", "#34d399"),
    "LEDGER": AgentProfile("LEDGER", "Ledger", "Finance", "Maximize feasible business value within budget", "#fbbf24"),
    "PULSE": AgentProfile("PULSE", "Pulse", "Delivery", "Preserve the most valuable service commitments", "#f472b6"),
}


def earliest_slot(busy: list[tuple[int, int]], earliest: int, duration: int, latest_end: int) -> int | None:
    """Earliest start >= earliest such that [start, start+duration) avoids every busy interval."""
    t = earliest
    for s, e in sorted(busy):
        if t + duration <= s:
            break
        if e > t:
            t = e
    return t if t + duration <= latest_end else None


def _mine(keep: list[CommitmentDraft] | None, code: str, kind: str) -> list[CommitmentDraft]:
    return [k for k in (keep or []) if k.agent == code and k.kind == kind]


def _order_sort(world: World):
    return sorted(world.orders.values(), key=lambda o: (PRIORITY_RANK[o.priority], o.due, o.id))


class BaseAgent:
    code = "BASE"

    @property
    def profile(self) -> AgentProfile:
        return PROFILES[self.code]

    def view(self, world: World) -> dict:
        raise NotImplementedError

    def rank_concessions(self, world: World, candidates: list[Option]) -> list[Option]:
        return sorted(candidates, key=lambda o: o.id)

    def vote(self, world: World, plan: Plan, costs: CostBreakdown) -> Vote:
        return Vote(agent=self.code, verdict="ACCEPT", reason="All hard constraints verified.")


# ---------------------------------------------------------------- PULSE


class Pulse(BaseAgent):
    code = "PULSE"

    def view(self, world: World) -> dict:
        return {"orders": [o.model_dump(include={"id", "customer", "qty", "priority", "due", "max_ext", "min_qty",
                                                  "deferrable", "penalty_per_hour"}) for o in world.orders.values()]}

    def propose(self, world: World, keep: list[CommitmentDraft] | None = None) -> list[CommitmentDraft]:
        kept = {k.order: k for k in _mine(keep, self.code, "PROMISE")}
        out = []
        for o in _order_sort(world):
            if o.id in kept:
                out.append(kept[o.id].model_copy(update={"evidence": "carried over: unaffected by the disruption"}))
            else:
                out.append(promise(world, o.id, o.qty, o.due, evidence=f"{o.priority} customer, contractual window {fmt_t(o.due)}"))
        return out

    def rank_concessions(self, world: World, candidates: list[Option]) -> list[Option]:
        def key(op: Option):
            o = world.orders[op.order] if op.order else None
            pr = PRIORITY_RANK[o.priority] if o else 0
            # extensions before deferrals; lowest-priority customers first
            return (0 if op.kind == "ext" else 1, -pr, o.penalty_per_hour if o else 0, op.id)
        return sorted(candidates, key=key)

    def vote(self, world: World, plan: Plan, costs: CostBreakdown) -> Vote:
        late = [d for d in plan.deliveries.values() if d.fulfilled and d.late > 0]
        dropped = [d.order for d in plan.deliveries.values() if not d.fulfilled]
        partial = [d.order for d in plan.deliveries.values() if d.fulfilled and d.qty < world.orders[d.order].qty]
        hi = [o for o in dropped + partial if world.orders[o].priority in ("critical", "high")]
        notes = []
        if late:
            notes.append("late within authorized windows: " + ", ".join(f"{d.order} +{d.late}m" for d in late))
        if partial:
            notes.append("partial: " + ", ".join(partial))
        if dropped:
            notes.append("deferred: " + ", ".join(dropped))
        verdict = "ACCEPT_WITH_RESERVATIONS" if hi or late else "ACCEPT"
        return Vote(agent=self.code, verdict=verdict,
                    reason="Every critical commitment is on time. " + ("; ".join(notes) if notes else "All customers served in full and on time."))


# ---------------------------------------------------------------- VAULT


class Vault(BaseAgent):
    code = "VAULT"

    def view(self, world: World) -> dict:
        return {"lots": [l.model_dump() for l in world.lots.values()],
                "demand": [{"order": o.id, "product": o.product, "qty": o.qty, "priority": o.priority}
                           for o in world.orders.values()]}

    def propose(self, world: World, keep: list[CommitmentDraft] | None = None) -> list[CommitmentDraft]:
        remaining = {l.id: l.qty for l in world.lots.values()}
        out: list[CommitmentDraft] = []
        kept = _mine(keep, self.code, "RESERVE")
        for k in kept:
            remaining[k.lot] -= k.qty
            out.append(k.model_copy(update={"evidence": "carried over: unaffected by the disruption"}))
        covered = {k.order for k in kept}
        for o in _order_sort(world):
            if o.id in covered:
                continue
            lots = [l for l in world.lots.values() if l.product == o.product and remaining[l.id] > 0]
            if not lots:
                continue
            covering = [l for l in lots if remaining[l.id] >= o.qty]
            if covering:
                lot = sorted(covering, key=lambda l: (remaining[l.id], l.id))[0]  # best fit
                qty = o.qty
            else:
                lot = sorted(lots, key=lambda l: (-remaining[l.id], l.id))[0]
                qty = remaining[lot.id]
            remaining[lot.id] -= qty
            short = o.qty - qty
            out.append(reserve(world, o.id, lot.id, qty,
                               evidence=f"priority allocation; lot {lot.id} left with {remaining[lot.id]}"
                                        + (f"; SHORT {short} units" if short else "")))
        return out

    def rank_concessions(self, world: World, candidates: list[Option]) -> list[Option]:
        def key(op: Option):
            o = world.orders[op.order] if op.order else None
            pr = PRIORITY_RANK[o.priority] if o else 0
            kind_rank = {"fixres": 0, "lot": 1, "partial": 2}.get(op.kind, 3)
            return (kind_rank, -pr, op.id)
        return sorted(candidates, key=key)

    def vote(self, world: World, plan: Plan, costs: CostBreakdown) -> Vote:
        used = defaultdict(int)
        for a in plan.allocations:
            used[a.lot] += a.qty
        txt = ", ".join(f"{lot} {used[lot]}/{world.lots[lot].qty}" for lot in sorted(used))
        return Vote(agent=self.code, verdict="ACCEPT", reason=f"No lot overcommitted ({txt or 'no stock used'}).")


# ---------------------------------------------------------------- NOVA


class Nova(BaseAgent):
    code = "NOVA"

    def view(self, world: World) -> dict:
        stock = defaultdict(int)
        demand = defaultdict(int)
        for l in world.lots.values():
            stock[l.product] += l.qty
        for o in world.orders.values():
            demand[o.product] += o.qty
        return {"suppliers": [s.model_dump() for s in world.suppliers.values()],
                "product_balance": {p: {"stock": stock[p], "demand": demand[p]} for p in world.products}}

    def propose(self, world: World, keep: list[CommitmentDraft] | None = None) -> list[CommitmentDraft]:
        out: list[CommitmentDraft] = []
        kept_buys = _mine(keep, self.code, "PROCURE")
        kept_picks = _mine(keep, self.code, "PICKUP")
        for k in kept_buys + kept_picks:
            out.append(k.model_copy(update={"evidence": "carried over: unaffected by the disruption"}))
        bought_for = {k.order for k in kept_buys}
        for p in world.products:
            stock = sum(l.qty for l in world.lots.values() if l.product == p)
            demand = sum(o.qty for o in world.orders.values() if o.product == p)
            short = demand - stock - sum(k.qty for k in kept_buys if world.orders[k.order].product == p)
            if short <= 0:
                continue
            sups = sorted([s for s in world.suppliers.values() if s.product == p and s.max_qty >= short],
                          key=lambda s: (s.unit_cost, s.id))
            if not sups:
                sups = sorted([s for s in world.suppliers.values() if s.product == p], key=lambda s: (-s.max_qty, s.id))
            if not sups:
                continue
            s = sups[0]
            ready = s.lead
            existing_pick = next((k for k in kept_picks if k.supplier == s.id), None)
            if existing_pick is not None and existing_pick.end is not None:
                ready = existing_pick.end
            elif s.pickup_minutes is not None:
                trucks = sorted([t for t in world.trucks.values() if t.active and t.home == s.warehouse
                                 and (t.refrigerated or not world.products[p].cold)],
                                key=lambda t: (-t.capacity, t.id))  # consolidated pickup: biggest truck
                if trucks:
                    t = trucks[0]
                    start = max(t.avail_from, s.lead - s.pickup_minutes // 2)
                    out.append(pickup(world, s.id, t.id, start, short,
                                      evidence=f"largest compatible truck for consolidated pickup ({t.capacity} units)"))
                    ready = start + s.pickup_minutes
            # attribute the shortfall to the lowest-priority orders first
            left = short
            for o in reversed(_order_sort(world)):
                if o.product != p or left <= 0 or o.id in bought_for:
                    continue
                q = min(left, o.qty)
                left -= q
                out.append(procure(world, o.id, s.id, q, ready,
                                   evidence=f"forecast shortfall {short} = demand {demand} - stock {stock}; cheapest supplier"))
        return out

    def rank_concessions(self, world: World, candidates: list[Option]) -> list[Option]:
        def key(op: Option):
            kind_rank = {"fixpick": 0, "fixsup": 1, "pick": 2, "sup": 3}.get(op.kind, 4)
            cost = 0
            if op.kind == "sup" and op.supplier:
                cost = world.suppliers[op.supplier].unit_cost
            if op.kind == "pick" and op.truck:
                cost = world.trucks[op.truck].trip_cost
            return (kind_rank, cost, op.id)
        return sorted(candidates, key=key)

    def vote(self, world: World, plan: Plan, costs: CostBreakdown) -> Vote:
        return Vote(agent=self.code, verdict="ACCEPT",
                    reason=f"Procurement ${costs.procurement:,} across {len(plan.purchases)} purchase line(s); "
                           f"supplier capacities respected.")


# ---------------------------------------------------------------- ATLAS


class Atlas(BaseAgent):
    code = "ATLAS"

    def view(self, world: World) -> dict:
        return {"trucks": [t.model_dump() for t in world.trucks.values()],
                "routes": [r.model_dump() for r in world.routes.values()],
                "orders": [{"id": o.id, "qty": o.qty, "due": o.due, "priority": o.priority, "cold": world.is_cold(o.id)}
                           for o in world.orders.values()]}

    def propose(self, world: World, keep: list[CommitmentDraft] | None = None) -> list[CommitmentDraft]:
        busy: dict[str, list[tuple[int, int]]] = {t.id: [] for t in world.trucks.values()}
        out: list[CommitmentDraft] = []
        kept = _mine(keep, self.code, "TRANSPORT")
        for k in kept:
            busy[k.truck].append((k.start, k.end))
            out.append(k.model_copy(update={"evidence": "carried over: unaffected by the disruption"}))
        done = {k.order for k in kept}
        for o in _order_sort(world):
            if o.id in done:
                continue
            best = None
            for r in world.routes.values():
                if r.order != o.id:
                    continue
                for t in world.trucks.values():
                    if not world.truck_compatible(o.id, t.id, r.id):
                        continue
                    dep = earliest_slot(busy[t.id], t.avail_from, 2 * r.minutes, t.avail_to)
                    if dep is None:
                        continue
                    late = max(0, dep + r.minutes - o.due)
                    over = max(0, o.qty - t.capacity)
                    score = (over, late, t.trip_cost + r.cost, t.id, r.id)
                    if best is None or score < best[0]:
                        best = (score, t, r, dep)
            if best is None:
                continue
            _, t, r, dep = best
            busy[t.id].append((dep, dep + 2 * r.minutes))
            out.append(transport(world, o.id, t.id, r.id, dep, o.qty,
                                 evidence=f"least-late then cheapest compatible truck; assumes stock is on the dock"))
        return out

    def rank_concessions(self, world: World, candidates: list[Option]) -> list[Option]:
        def key(op: Option):
            if op.kind == "fix":
                o = world.orders[op.order]
                return (0, -PRIORITY_RANK[o.priority], 0, op.id)
            if op.kind == "tr":
                t = world.trucks[op.truck]
                r = world.routes[op.route]
                o = world.orders[op.order]
                est_late = max(0, t.avail_from + r.minutes - o.due)
                return (1, est_late, t.trip_cost + r.cost, op.id)
            return (2, 0, 0, op.id)
        return sorted(candidates, key=key)

    def vote(self, world: World, plan: Plan, costs: CostBreakdown) -> Vote:
        late = sum(d.late for d in plan.deliveries.values() if d.fulfilled)
        trips = sum(1 for d in plan.deliveries.values() if d.fulfilled) + len(plan.pickups)
        return Vote(agent=self.code, verdict="ACCEPT_WITH_RESERVATIONS" if late else "ACCEPT",
                    reason=f"{trips} truck trips, no double booking, transport ${costs.transport:,}, total lateness {late} min.")


# ---------------------------------------------------------------- LEDGER


class Ledger(BaseAgent):
    code = "LEDGER"

    def view(self, world: World) -> dict:
        return {"budget": world.budget.model_dump()}

    def propose_funding(self, world: World, requests: list[CommitmentDraft]) -> list[CommitmentDraft]:
        """Review each costed request individually against the per-request approval limit."""
        out = []
        for c in requests:
            if c.cost <= 0:
                continue
            ok = c.cost <= world.budget.approval_limit
            out.append(fund(c, evidence=("within" if ok else "ABOVE") +
                            f" per-request approval limit ${world.budget.approval_limit:,}"))
        return out

    def rank_concessions(self, world: World, candidates: list[Option]) -> list[Option]:
        return sorted(candidates, key=lambda o: o.id)

    def vote(self, world: World, plan: Plan, costs: CostBreakdown) -> Vote:
        b = world.budget
        used_cont = costs.spend > b.ceiling
        tail = (f" - draws ${costs.spend - b.ceiling:,} of the ${b.contingency:,} authorized contingency."
                if used_cont else " - within budget.")
        return Vote(agent=self.code, verdict="ACCEPT_WITH_RESERVATIONS" if used_cont else "ACCEPT",
                    reason=f"Spend ${costs.spend:,} vs ceiling ${b.ceiling:,}{tail}")


AGENTS: dict[str, BaseAgent] = {a.code: a for a in (Atlas(), Nova(), Vault(), Ledger(), Pulse())}
