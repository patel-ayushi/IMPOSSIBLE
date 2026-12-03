"""Typed domain model shared by the graph repository, agents, solver and API.

All times are integer minutes from the start of the operating shift (t=0).
All money values are integer US dollars.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Priority = Literal["critical", "high", "normal"]
PRIORITY_WEIGHT: dict[str, int] = {"critical": 3, "high": 2, "normal": 1}
PRIORITY_RANK: dict[str, int] = {"critical": 0, "high": 1, "normal": 2}

AgentCode = Literal["ATLAS", "NOVA", "VAULT", "LEDGER", "PULSE"]
AGENT_CODES: tuple[str, ...] = ("ATLAS", "NOVA", "VAULT", "LEDGER", "PULSE")


class Product(BaseModel):
    id: str
    name: str
    cold: bool = False


class Warehouse(BaseModel):
    id: str
    name: str


class InventoryLot(BaseModel):
    id: str
    product: str
    warehouse: str
    qty: int = Field(ge=0)


class Supplier(BaseModel):
    id: str
    name: str
    product: str
    max_qty: int = Field(ge=0)
    unit_cost: int = Field(ge=0)
    lead: int = Field(ge=0, description="minutes until goods are ready")
    pickup_minutes: int | None = Field(
        default=None, description="round-trip pickup by one of our trucks; None = supplier delivers"
    )
    warehouse: str


class Truck(BaseModel):
    id: str
    name: str
    capacity: int = Field(ge=0)
    refrigerated: bool
    avail_from: int = Field(ge=0)
    avail_to: int = Field(ge=0)
    trip_cost: int = Field(ge=0)
    home: str
    active: bool = True


class Route(BaseModel):
    id: str
    origin: str  # warehouse id
    order: str  # customer order served by this route
    minutes: int = Field(gt=0, description="one-way travel time")
    cost: int = Field(ge=0)
    label: str


class CustomerOrder(BaseModel):
    id: str
    customer: str
    product: str
    qty: int = Field(gt=0)
    priority: Priority
    due: int
    max_ext: int = Field(default=0, ge=0, description="customer-authorized delivery window extension")
    min_qty: int | None = Field(default=None, description="customer-authorized partial quantity; None = no partials")
    unit_value: int = Field(ge=0)
    penalty_per_hour: int = Field(ge=0)
    deferrable: bool = False


class Budget(BaseModel):
    ceiling: int = Field(ge=0)
    contingency: int = Field(default=0, ge=0, description="reserve LEDGER may authorize during negotiation")
    approval_limit: int = Field(default=10_000, ge=0, description="LEDGER per-request auto-approval limit")


class ChaosPreset(BaseModel):
    id: str
    label: str
    kind: str
    target: str | None = None
    amount: int | None = None
    description: str


class ScenarioSpec(BaseModel):
    key: str
    name: str
    difficulty: Literal["Medium", "Hard", "Expert"]
    tagline: str
    objective: str
    briefing: list[str]
    products: list[Product]
    warehouses: list[Warehouse]
    lots: list[InventoryLot]
    suppliers: list[Supplier]
    trucks: list[Truck]
    routes: list[Route]
    orders: list[CustomerOrder]
    budget: Budget
    horizon: int = 1440
    chaos_presets: list[ChaosPreset] = []
    expected: str = ""


class World(BaseModel):
    """Authoritative operating state, always loaded from the Relate graph."""

    sid: str
    version: int
    products: dict[str, Product]
    warehouses: dict[str, Warehouse]
    lots: dict[str, InventoryLot]
    suppliers: dict[str, Supplier]
    trucks: dict[str, Truck]
    routes: dict[str, Route]
    orders: dict[str, CustomerOrder]
    budget: Budget
    horizon: int = 1440

    def is_cold(self, order_id: str) -> bool:
        return self.products[self.orders[order_id].product].cold

    def truck_compatible(self, order_id: str, truck_id: str, route_id: str | None = None) -> bool:
        """Truck is in service, cold-chain capable if needed, and based at the route's origin DC."""
        t = self.trucks[truck_id]
        if route_id is not None and self.routes[route_id].origin != t.home:
            return False
        return t.active and (t.refrigerated or not self.is_cold(order_id))

    def min_deliverable(self, order_id: str) -> int:
        o = self.orders[order_id]
        return o.min_qty if o.min_qty is not None else o.qty


# ---------------------------------------------------------------- plans


class Delivery(BaseModel):
    order: str
    fulfilled: bool
    qty: int = 0
    truck: str | None = None
    route: str | None = None
    depart: int | None = None
    arrive: int | None = None
    late: int = 0


class Allocation(BaseModel):
    order: str
    lot: str
    qty: int


class Purchase(BaseModel):
    order: str
    supplier: str
    qty: int
    ready_at: int = 0


class Pickup(BaseModel):
    supplier: str
    truck: str
    start: int
    end: int


class Authorizations(BaseModel):
    """Concessions that relax policy bounds; only granted through negotiation."""

    extension: dict[str, bool] = {}
    partial: dict[str, bool] = {}
    defer: dict[str, bool] = {}
    contingency: bool = False


class Plan(BaseModel):
    deliveries: dict[str, Delivery]
    allocations: list[Allocation] = []
    purchases: list[Purchase] = []
    pickups: list[Pickup] = []
    authorizations: Authorizations = Authorizations()


class CostBreakdown(BaseModel):
    transport: int = 0
    procurement: int = 0
    spend: int = 0
    lateness_penalty: int = 0
    unmet_value: int = 0
    objective: int = 0
    unfulfilled_priority_orders: int = 0
    delivered_units: int = 0
    demanded_units: int = 0


class Violation(BaseModel):
    kind: str
    constraint: str
    resource: str | None = None
    orders: list[str] = []
    detail: str
    claimed: int | None = None
    available: int | None = None


def world_from_spec(spec: ScenarioSpec, version: int = 1) -> World:
    """Build a World directly from a seed spec (used by tests and the baseline)."""
    return World(
        sid=spec.key,
        version=version,
        products={p.id: p for p in spec.products},
        warehouses={w.id: w for w in spec.warehouses},
        lots={x.id: x.model_copy() for x in spec.lots},
        suppliers={x.id: x.model_copy() for x in spec.suppliers},
        trucks={x.id: x.model_copy() for x in spec.trucks},
        routes={x.id: x for x in spec.routes},
        orders={x.id: x.model_copy() for x in spec.orders},
        budget=spec.budget.model_copy(),
        horizon=spec.horizon,
    )
