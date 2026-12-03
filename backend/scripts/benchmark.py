"""Reproducible benchmark: IMPOSSIBLE (graph-coordinated) vs graph-free baseline.

    cd backend && uv run python scripts/benchmark.py [--repeats 5]

Writes docs/benchmark_results.json and prints a Markdown table. Timings are
machine-dependent; every other metric is deterministic.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from impossible.domain.models import world_from_spec  # noqa: E402
from impossible.domain.scenarios import SCENARIOS  # noqa: E402
from impossible.evaluation.benchmark import compare_world  # noqa: E402
from impossible.graph import repository as repo  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

CASES = [
    ("last-truck", None, "lose-reefer-01"),
    ("vanishing-inventory", None, "coldroom-failure"),
    ("impossible-deadline", None, None),
    ("impossible-deadline", "raise-budget", None),
    ("vanishing-inventory", "coldroom-failure", None),
    ("last-truck", "budget-cut", None),
]


def apply_preset(world, preset):
    w = world.model_copy(deep=True)
    k, t, a = preset.kind, preset.target, preset.amount or 0
    if k == "remove_truck":
        w.trucks[t].active = False
    elif k == "reduce_inventory":
        w.lots[t].qty = max(0, w.lots[t].qty - a)
    elif k == "add_inventory":
        w.lots[t].qty += a
    elif k == "reduce_budget":
        w.budget.ceiling = max(0, w.budget.ceiling - a)
    elif k == "increase_budget":
        w.budget.ceiling += a
    elif k == "advance_deadline":
        w.orders[t].due = max(30, w.orders[t].due - a)
    elif k == "extend_deadline":
        w.orders[t].due += a
    elif k == "delay_supplier":
        w.suppliers[t].lead += a
    return w


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()
    results = []
    for sid, pre, disruption in CASES:
        spec = SCENARIOS[sid]
        world = world_from_spec(spec)
        label = sid
        if pre:
            p = next(x for x in spec.chaos_presets if x.id == pre)
            world = apply_preset(world, p)
            label = f"{sid} + {p.label}"
        chaos = next((x for x in spec.chaos_presets if x.id == disruption), None) if disruption else None
        runs = [compare_world(world, chaos, label) for _ in range(args.repeats)]
        r = runs[0]
        for side in ("impossible", "baseline"):
            ts = [x[side]["time_to_verified_decision_ms"] for x in runs]
            r[side]["time_to_verified_decision_ms"] = round(statistics.median(ts), 1)
        if chaos and "disruption" in r:
            r["disruption"]["graph"]["ms"] = round(statistics.median(x["disruption"]["graph"]["ms"] for x in runs), 2)
            r["disruption"]["baseline_rescan"]["ms"] = round(statistics.median(x["disruption"]["baseline_rescan"]["ms"] for x in runs), 2)
        # determinism check: identical outcomes across repeats
        r["deterministic"] = len({json.dumps({k: v for k, v in x["impossible"].items() if k != "time_to_verified_decision_ms"},
                                             sort_keys=True) for x in runs}) == 1
        results.append(r)
        print(f"done: {label}")
    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "repeats": args.repeats,
           "machine": f"{platform.system()} {platform.machine()} / Python {platform.python_version()}",
           "relate_version": __import__("relate").__version__, "results": results}
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "benchmark_results.json").write_text(json.dumps(out, indent=2, default=str))
    print()
    print("| Case | System | Outcome | Rounds | Initial violations | Invalid agreements blocked | Unfulfilled priority | Spend | Objective | Decision ms |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in results:
        for side, name in (("impossible", "IMPOSSIBLE"), ("baseline", "Baseline")):
            x = r[side]
            print(f"| {r['label']} | {name} | {x['outcome']} | {x['rounds']} | {x['initial_violations']} | "
                  f"{x['invalid_agreements_blocked']} | {x['unfulfilled_priority_orders'] if x['unfulfilled_priority_orders'] is not None else '-'} | "
                  f"{'$' + format(x['spend'], ',') if x['spend'] is not None else '-'} | "
                  f"{format(x['objective'], ',') if x['objective'] is not None else '-'} | {x['time_to_verified_decision_ms']} |")
    print()
    print("Ablation - same system with graph scoping disabled (participants ignore the Relate blast radius):")
    print("| Case | Scoping | Outcome | Rounds | Offers | Agents negotiating | Objective |")
    print("|---|---|---|---|---|---|---|")
    for r in results:
        for k, name in (("impossible", "graph-scoped"), ("ablation_no_graph_scoping", "unscoped")):
            x = r[k]
            print(f"| {r['label']} | {name} | {x['outcome']} | {x['rounds']} | {x['offers_total']} | "
                  f"{len(x['agents_negotiating'])} ({', '.join(x['agents_negotiating'])}) | "
                  f"{format(x['objective'], ',') if x['objective'] is not None else '-'} |")
    print()
    for r in results:
        if "disruption" in r:
            d = r["disruption"]
            print(f"- {r['label']} / {d['chaos']}: graph traversal found {d['graph']['affected_commitments']} affected "
                  f"commitments ({d['graph']['direct']} direct + {d['graph']['dependents']} dependents) in {d['graph']['ms']} ms; "
                  f"baseline rescanned {d['baseline_rescan']['commitments_examined']} commitments in {d['baseline_rescan']['ms']} ms "
                  f"and found {d['baseline_rescan']['violations_found']} violation(s) without dependency chains.")


if __name__ == "__main__":
    main()
