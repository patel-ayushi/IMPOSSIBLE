"""Seed definitions for the three reproducible challenge scenarios.

These are *inputs only*. No outcome is encoded here: agents, the graph and the
solver derive every proposal, conflict and decision at run time. The
``expected`` strings document what the automated tests assert.
"""

from __future__ import annotations

from impossible.domain.models import (
    Budget,
    ChaosPreset,
    CustomerOrder,
    InventoryLot,
    Product,
    Route,
    ScenarioSpec,
    Supplier,
    Truck,
    Warehouse,
)

LAST_TRUCK = ScenarioSpec(
    key="last-truck",
    name="The Last Truck",
    difficulty="Medium",
    tagline="Three urgent cold-chain orders. Two reefers. One of them is everybody's favourite.",
    objective="Deliver a critical vaccine order and two frozen-food orders from Metro Cold Hub without "
              "breaking the cold chain, the truck schedule or the $1,700 logistics budget.",
    briefing=[
        "Shift starts 06:00. Reefer-02 is in maintenance until 08:00.",
        "Frozen-food demand (90 units) exceeds stock (70 units); a supplier top-up is required.",
        "PolarFoods is cheap but needs a reefer to collect; ArcticExpress delivers but costs more.",
        "Harbor Cafe has authorized partial delivery and a later window; FreshMart has a 2h window.",
    ],
    products=[Product(id="VAX", name="mRNA vaccine", cold=True), Product(id="FRZ", name="Frozen meals", cold=True)],
    warehouses=[Warehouse(id="W1", name="Metro Cold Hub")],
    lots=[
        InventoryLot(id="L-VAX-1", product="VAX", warehouse="W1", qty=50),
        InventoryLot(id="L-FRZ-1", product="FRZ", warehouse="W1", qty=70),
    ],
    suppliers=[
        Supplier(id="S-POLAR", name="PolarFoods", product="FRZ", max_qty=100, unit_cost=25, lead=180,
                 pickup_minutes=120, warehouse="W1"),
        Supplier(id="S-ARCTIC", name="ArcticExpress", product="FRZ", max_qty=40, unit_cost=60, lead=150,
                 pickup_minutes=None, warehouse="W1"),
    ],
    trucks=[
        Truck(id="T1", name="Reefer-01", capacity=80, refrigerated=True, avail_from=0, avail_to=720, trip_cost=300, home="W1"),
        Truck(id="T2", name="Reefer-02", capacity=45, refrigerated=True, avail_from=120, avail_to=720, trip_cost=250, home="W1"),
        Truck(id="T3", name="DryVan-07", capacity=120, refrigerated=False, avail_from=0, avail_to=720, trip_cost=150, home="W1"),
    ],
    routes=[
        Route(id="R-O1-A", origin="W1", order="O1", minutes=75, cost=80, label="I-90 Direct"),
        Route(id="R-O1-B", origin="W1", order="O1", minutes=95, cost=40, label="Riverside"),
        Route(id="R-O2-A", origin="W1", order="O2", minutes=60, cost=60, label="Downtown Loop"),
        Route(id="R-O3-A", origin="W1", order="O3", minutes=50, cost=90, label="Harbor Expressway"),
        Route(id="R-O3-B", origin="W1", order="O3", minutes=80, cost=30, label="Coastal Road"),
    ],
    orders=[
        CustomerOrder(id="O1", customer="St. Mary's Hospital", product="VAX", qty=40, priority="critical", due=240,
                      unit_value=900, penalty_per_hour=3000),
        CustomerOrder(id="O2", customer="FreshMart Downtown", product="FRZ", qty=60, priority="high", due=300,
                      max_ext=120, unit_value=140, penalty_per_hour=500),
        CustomerOrder(id="O3", customer="Harbor Cafe Group", product="FRZ", qty=30, priority="normal", due=270,
                      max_ext=180, min_qty=15, unit_value=90, penalty_per_hour=150, deferrable=True),
    ],
    budget=Budget(ceiling=1700, contingency=400, approval_limit=600),
    chaos_presets=[
        ChaosPreset(id="lose-reefer-01", label="Reefer-01 breaks down", kind="remove_truck", target="T1",
                    description="Compressor failure takes Reefer-01 out of service."),
        ChaosPreset(id="budget-cut", label="Budget cut -$300", kind="reduce_budget", amount=300,
                    description="Finance claws back $300 from the logistics budget."),
        ChaosPreset(id="hospital-earlier", label="Hospital needs vaccines 45 min earlier", kind="advance_deadline",
                    target="O1", amount=45, description="St. Mary's moves its clinic forward."),
        ChaosPreset(id="polar-late", label="PolarFoods delayed 90 min", kind="delay_supplier", target="S-POLAR",
                    amount=90, description="PolarFoods' packing line is delayed."),
    ],
    expected="Round-0 proposals collide on Reefer-01, the budget and PolarFoods readiness; negotiation reaches a "
             "verified feasible agreement in which every order is delivered.",
)

VANISHING_INVENTORY = ScenarioSpec(
    key="vanishing-inventory",
    name="The Vanishing Inventory",
    difficulty="Hard",
    tagline="Enough insulin for everyone - until the North DC cold room fails.",
    objective="Serve four healthcare customers from two distribution centres. Then survive a cold-room failure "
              "that destroys most of the North DC insulin lot.",
    briefing=[
        "Insulin stock is split across North DC (70) and South DC (40); demand is 105.",
        "Each delivery leaves from one DC, so fragmented stock matters.",
        "BioCold delivers to North DC; PharmaLink is cheaper but needs a South reefer to collect.",
        "Inject 'North DC cold-room failure' to watch the graph trace every dependent commitment.",
    ],
    products=[Product(id="INS", name="Insulin pens", cold=True), Product(id="MED", name="Medical consumables", cold=False)],
    warehouses=[Warehouse(id="W1", name="North DC"), Warehouse(id="W2", name="South DC")],
    lots=[
        InventoryLot(id="L-INS-N", product="INS", warehouse="W1", qty=70),
        InventoryLot(id="L-INS-S", product="INS", warehouse="W2", qty=40),
        InventoryLot(id="L-MED-N", product="MED", warehouse="W1", qty=120),
    ],
    suppliers=[
        Supplier(id="S-BIOCOLD", name="BioCold Direct", product="INS", max_qty=60, unit_cost=45, lead=210,
                 pickup_minutes=None, warehouse="W1"),
        Supplier(id="S-PHARMA", name="PharmaLink", product="INS", max_qty=40, unit_cost=30, lead=240,
                 pickup_minutes=90, warehouse="W2"),
    ],
    trucks=[
        Truck(id="T1", name="Reefer North", capacity=60, refrigerated=True, avail_from=0, avail_to=720, trip_cost=280, home="W1"),
        Truck(id="T2", name="Reefer South", capacity=60, refrigerated=True, avail_from=0, avail_to=720, trip_cost=260, home="W2"),
        Truck(id="T3", name="DryVan North", capacity=150, refrigerated=False, avail_from=0, avail_to=720, trip_cost=140, home="W1"),
    ],
    routes=[
        Route(id="R-O1-N", origin="W1", order="O1", minutes=60, cost=70, label="North -> City General"),
        Route(id="R-O1-S", origin="W2", order="O1", minutes=100, cost=90, label="South -> City General"),
        Route(id="R-O2-N", origin="W1", order="O2", minutes=90, cost=80, label="North -> Lakeside"),
        Route(id="R-O2-S", origin="W2", order="O2", minutes=50, cost=50, label="South -> Lakeside"),
        Route(id="R-O3-N", origin="W1", order="O3", minutes=70, cost=60, label="North -> Westside"),
        Route(id="R-O3-S", origin="W2", order="O3", minutes=80, cost=60, label="South -> Westside"),
        Route(id="R-O4-N", origin="W1", order="O4", minutes=60, cost=50, label="North -> Metro Clinics"),
    ],
    orders=[
        CustomerOrder(id="O1", customer="City General Hospital", product="INS", qty=50, priority="critical", due=300,
                      unit_value=800, penalty_per_hour=2500),
        CustomerOrder(id="O2", customer="Lakeside Clinic", product="INS", qty=30, priority="high", due=360,
                      max_ext=120, min_qty=20, unit_value=600, penalty_per_hour=600),
        CustomerOrder(id="O3", customer="Westside Pharmacy", product="INS", qty=25, priority="normal", due=330,
                      max_ext=240, min_qty=10, unit_value=300, penalty_per_hour=200, deferrable=True),
        CustomerOrder(id="O4", customer="Metro Clinic Network", product="MED", qty=80, priority="high", due=420,
                      max_ext=60, unit_value=50, penalty_per_hour=300),
    ],
    budget=Budget(ceiling=2200, contingency=600, approval_limit=1500),
    chaos_presets=[
        ChaosPreset(id="coldroom-failure", label="North DC cold-room failure (-45 insulin)", kind="reduce_inventory",
                    target="L-INS-N", amount=45, description="A compressor fault spoils 45 insulin pens at North DC."),
        ChaosPreset(id="lose-reefer-south", label="Reefer South breaks down", kind="remove_truck", target="T2",
                    description="Reefer South fails its pre-trip inspection."),
        ChaosPreset(id="biocold-late", label="BioCold delayed 60 min", kind="delay_supplier", target="S-BIOCOLD",
                    amount=60, description="BioCold's courier is stuck in traffic."),
        ChaosPreset(id="westside-urgent", label="Westside Pharmacy becomes high priority", kind="raise_priority",
                    target="O3", description="Westside reports a patient emergency."),
    ],
    expected="Initial negotiation reaches a feasible plan. After the cold-room failure the graph identifies the "
             "reservations on L-INS-N and their dependants; a different, still-feasible plan is verified.",
)

IMPOSSIBLE_DEADLINE = ScenarioSpec(
    key="impossible-deadline",
    name="The Impossible Deadline",
    difficulty="Expert",
    tagline="A trauma centre needs 75 units of plasma by 10:00. Physics, suppliers and finance disagree.",
    objective="Deliver plasma to a trauma centre before a non-negotiable deadline while honouring a contractual "
              "clinic order - within a fixed budget.",
    briefing=[
        "Only 60 plasma units are in stock; the trauma centre alone needs 75.",
        "HemaSource Express is fast but expensive; PlasmaNet is cheap but slow.",
        "The clinic order is contractual: it cannot be deferred.",
        "If no agreement exists, the system must prove it - then let you change one assumption.",
    ],
    products=[Product(id="PLS", name="Plasma units", cold=True)],
    warehouses=[Warehouse(id="W1", name="Central Blood Bank")],
    lots=[InventoryLot(id="L-PLS-1", product="PLS", warehouse="W1", qty=60)],
    suppliers=[
        Supplier(id="S-HEMA", name="HemaSource Express", product="PLS", max_qty=50, unit_cost=95, lead=120,
                 pickup_minutes=None, warehouse="W1"),
        Supplier(id="S-PLASMANET", name="PlasmaNet", product="PLS", max_qty=80, unit_cost=35, lead=210,
                 pickup_minutes=None, warehouse="W1"),
    ],
    trucks=[
        Truck(id="T1", name="Reefer Alpha", capacity=80, refrigerated=True, avail_from=0, avail_to=720, trip_cost=400, home="W1"),
        Truck(id="T2", name="Reefer Beta", capacity=40, refrigerated=True, avail_from=0, avail_to=720, trip_cost=300, home="W1"),
    ],
    routes=[
        Route(id="R-O1-A", origin="W1", order="O1", minutes=90, cost=150, label="Trauma Corridor"),
        Route(id="R-O1-B", origin="W1", order="O1", minutes=120, cost=60, label="Ring Road"),
        Route(id="R-O2-A", origin="W1", order="O2", minutes=60, cost=80, label="Northside Ave"),
    ],
    orders=[
        CustomerOrder(id="O1", customer="Regional Trauma Center", product="PLS", qty=75, priority="critical", due=240,
                      unit_value=1500, penalty_per_hour=5000),
        CustomerOrder(id="O2", customer="Northside Clinic", product="PLS", qty=30, priority="high", due=300,
                      max_ext=60, unit_value=400, penalty_per_hour=400),
    ],
    budget=Budget(ceiling=2600, contingency=300, approval_limit=1500),
    chaos_presets=[
        ChaosPreset(id="raise-budget", label="Board authorizes +$600 budget", kind="increase_budget", amount=600,
                    description="An authorized scenario update raises the ceiling by $600."),
        ChaosPreset(id="trauma-later", label="Trauma centre accepts 11:00 arrival", kind="extend_deadline",
                    target="O1", amount=60, description="The trauma centre authorizes a 60-minute later deadline."),
        ChaosPreset(id="restock", label="Emergency restock +20 plasma", kind="add_inventory", target="L-PLS-1",
                    amount=20, description="A partner hospital transfers 20 units."),
    ],
    expected="No feasible agreement exists under the seeded assumptions; the system reports INFEASIBLE with a "
             "blocking constraint set and single-assumption repairs. Raising the budget makes it feasible.",
)

SCENARIOS: dict[str, ScenarioSpec] = {s.key: s for s in (LAST_TRUCK, VANISHING_INVENTORY, IMPOSSIBLE_DEADLINE)}
