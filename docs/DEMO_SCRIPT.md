# Demo video script (target 115 s)

No video has been recorded yet. This is the plan for recording one from the working app.

**Setup before recording:** `make dev`, browser at 1600×1000 (or full-HD with 90% zoom), pacing **Watchable**, mode **Policy-driven**. Click **Reset** on *The Last Truck* and *The Vanishing Inventory*. Close other tabs. Optional: run *The Impossible Deadline* once beforehand, or record segment 6 live.

| Time | Shot (what's on screen) | Narration | On-screen caption |
|---|---|---|---|
| 0:00–0:12 | Title bar zoom → mission card *The Last Truck*; the five agent cards | "Five autonomous agents. Five perfectly reasonable promises. One impossible reality." | **IMPOSSIBLE** — the autonomous AI negotiation arena |
| 0:12–0:30 | Click **UNLEASH THE AGENTS**. Proposals stream into the **story** panel (plain language, one line per recorded event); commitment nodes appear in the agent lanes | "Logistics books the fastest reefer. Procurement books the same reefer to collect cheap stock. Finance approves every request, each one individually." | Every promise becomes a node in **Relate** |
| 0:30–0:50 | Red edges and octagons appear; Resources tab shows the red overlap on Reefer-01 and the budget bar over 100% | "Relate finds what no single agent can see: one truck claimed twice, stock that won't be ready before departure, and $80 over budget. Accepting all the proposals is blocked by the validator." | Conflicts found by Cypher · cross-checked by an independent validator |
| 0:50–1:15 | Dependency analysis + participants in the transcript; counter-offers (amber) from ATLAS, NOVA, PULSE, LEDGER; CP-SAT candidate; LEDGER objection; votes; conflicts turn green | "A dependency traversal pulls the customer promise into the negotiation. Agents trade concrete concessions: reschedule, swap the pickup truck, open a delivery window, release contingency. A solver arbitrates only over what was offered. Finance objects to an expensive deal, and the agents find a better one." | Who negotiates is decided by the graph |
| 1:15–1:22 | Decision tab: "plan covers 3 of 3 orders, $1,840 of $2,100 permitted"; lifecycle bar at **Accepted**; green **integrity check**; click **Execute plan** → lifecycle reaches **Fulfilled**, badge "executed · FULFILLED" | "A verified plan is not a delivery. Execution re-checks it, then moves every commitment to fulfilled in one transaction." | Proposed → Verified → Accepted → Fulfilled |
| 1:22–1:42 | Switch to *The Vanishing Inventory* (already negotiated, or run on Instant). Chaos Engine → **North DC cold-room failure**. Impact card: qty 70 → 25, 2 direct + 4 dependent commitments, agents VAULT, PULSE, ATLAS; new run; Decision → **old agreement vs new agreement** and "Agents that had to change their promises". Optional: **Replay**, pause, ⏮ to the disruption, › once: "7 at risk" | "Now the cold room fails. The graph walks from the damaged lot to every promise that depended on it, flags them, renegotiates only those, and carries everything else over. Replay starts from the disruption itself." | Chaos → graph impact → different verified agreement |
| 1:42–1:52 | *The Impossible Deadline* decision: "Proven infeasible" + blocking constraints + **Apply & renegotiate** (+$415 budget) → verified agreement | "And when it really is impossible, it proves it, names the constraints, and lets you change one assumption." | Honest infeasibility, irreducible blocking set |
| 1:52–1:58 | Why Relate tab, comparison table (baseline: NO_VALID_AGREEMENT) | "Without the shared graph, the same agents never converge." | Measured: 6/6 vs 2/6 |
| 1:58–2:00 | Logo | "IMPOSSIBLE — when AI agents disagree, the graph remembers the truth." | github topic: `relate` |

## Shot list

1. Wide: the full command center idle.
2. Medium: Unleash click → transcript and graph animate.
3. Close-up: Resources tab truck timeline with the red overlap.
4. Close-up: transcript dependency-analysis + counter-offer lines.
5. Close-up: Decision headline, lifecycle bar, integrity check, Before vs after table, Execute plan.
5b. Close-up: old agreement vs new agreement table after the cold-room failure; replay paused on the disruption with "7 at risk".
6. Medium: Chaos preset click → impact card → new run.
7. Close-up: infeasible decision + Apply & renegotiate.
8. Close-up: Why Relate comparison table.
9. Optional B-roll: Graph Evidence tab running "Dependency blast radius" with the Cypher visible; node inspector drawer.

## Recording tips

- Use **Replay** for pixel-perfect re-takes. It replays the persisted events with the graph time-travelled to each event.
- Every number in the narration above is reproducible with `make bench` / `make demo`. If you change scenario data, re-check them.
