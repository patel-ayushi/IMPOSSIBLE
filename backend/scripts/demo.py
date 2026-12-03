"""Headless, reproducible demonstration (no browser, no API key).

    cd backend && uv run python scripts/demo.py [--db ../data/impossible.rl] [--export ../data/snapshots]

Re-seeds all three scenarios into the persistent Relate store, runs every negotiation,
injects one disruption per scenario, prints the outcomes and exports JSON graph snapshots
(read from Relate) so the result can be inspected without running anything.
Stop the API server first: Relate allows one process per store.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from impossible.domain.scenarios import SCENARIOS  # noqa: E402
from impossible.graph import repository as repo  # noqa: E402
from impossible.sim.controller import Controller  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CHAOS = {"last-truck": "lose-reefer-01", "vanishing-inventory": "coldroom-failure", "impossible-deadline": "raise-budget"}


def summarize(c: Controller, sid: str, run: str) -> str:
    d = c.worker.run(lambda cn: repo.get_decision(cn, run)) or {}
    if d.get("outcome") == "FEASIBLE":
        cs = d["costs"]
        return f"FEASIBLE  rounds={d['rounds']} spend=${cs['spend']:,} objective={cs['objective']:,}"
    if d.get("outcome") == "INFEASIBLE":
        return "INFEASIBLE blocking=" + ", ".join(d["blocking"])
    return str(d.get("outcome"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "impossible.rl"))
    ap.add_argument("--export", default=str(ROOT / "data" / "snapshots"))
    args = ap.parse_args()
    c = Controller(args.db)
    out_dir = Path(args.export)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        for sid in SCENARIOS:
            c.initialize(sid)
            run = c.start(sid, pace=0.0)
            c.wait(sid)
            print(f"{sid:22s} run-1  {summarize(c, sid, run)}")
            preset = next(p for p in SCENARIOS[sid].chaos_presets if p.id == CHAOS[sid])
            res = c.inject(sid, preset.kind, preset.target, preset.amount, preset.label)
            c.wait(sid)
            print(f"{'':22s} chaos  {preset.label}: {len(res['impact']['direct'])} direct + "
                  f"{len(res['impact']['dependents'])} dependent commitments affected")
            print(f"{'':22s} run-2  {summarize(c, sid, res['replan_run'])}")
            for r in (run, res["replan_run"]):
                snap = c.worker.run(lambda cn, r=r: repo.graph_snapshot(cn, sid, r))
                key = r.split("/")[-1]
                (out_dir / f"{sid}.{key}.graph.json").write_text(json.dumps(snap, indent=1, default=str))
                evs = c.worker.run(lambda cn, r=r: repo.list_events(cn, sid, r))
                (out_dir / f"{sid}.{key}.events.json").write_text(json.dumps(evs, indent=1, default=str))
        stats = c.worker.run(lambda cn: repo.graph_stats(cn))
        print(f"\nRelate store {args.db}: {stats['nodes']} nodes, {stats['relationships']} relationships")
        print(f"JSON snapshots exported to {out_dir}")
    finally:
        c.close()


if __name__ == "__main__":
    main()
