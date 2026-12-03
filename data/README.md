# data/

- `impossible.rl` — the persistent **Relate** store (single file, created on first backend start or by `make demo`). It is git-ignored because it is regenerated deterministically from `backend/impossible/domain/scenarios.py`.
- `snapshots/` — JSON exports *read back from Relate* by `backend/scripts/demo.py`, so you can inspect results without running anything:
  - `<scenario>.run-1.*` — first negotiation from the seeded state
  - `<scenario>.run-2.*` — renegotiation after one disruption (Last Truck: Reefer-01 breaks down → proven infeasible; Vanishing Inventory: cold-room failure → new verified plan; Impossible Deadline: +$600 authorised budget → feasible)
  - `*.graph.json` — nodes (labels + properties) and relationships, as served by `GET /api/v1/scenarios/{sid}/graph?run=…`
  - `*.events.json` — the ordered event log for the run (what replay uses)

Regenerate: stop the API server, then `make demo`.
