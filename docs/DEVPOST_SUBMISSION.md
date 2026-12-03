# Devpost submission draft — IMPOSSIBLE

**Tagline:** Five AI agents. Conflicting promises. One shared reality.

## Inspiration
Companies are deploying specialised AI agents for logistics, purchasing, inventory, finance and customer service. Each makes sensible local decisions. Together they can promise the same truck twice, spend past the budget, or commit stock that won't arrive in time, and nobody notices until a customer does. We wanted to show how agents can coordinate through a shared, connected memory of their *commitments*, not through chat.

## What it does
IMPOSSIBLE is an interactive arena where five autonomous agents (ATLAS logistics, NOVA procurement, VAULT warehouse, LEDGER finance, PULSE delivery) independently propose commitments for a mission. Every commitment, the resources it claims and its dependencies are stored in **Relate**. Cypher queries find the real conflicts. A dependency traversal decides which agents have to negotiate. The agents exchange typed counter-offers, and a deterministic OR-Tools CP-SAT arbiter plus an independent validator ensure only physically feasible agreements are committed, atomically, with an in-transaction invariant check. When no agreement exists, it proves infeasibility with an irreducible set of blocking constraints and offers one-click "change one assumption" repairs. A Chaos Engine lets you break things live. The change is recorded in Relate with its before/after values, the graph traces exactly which promises depended on the broken resource and flags them at risk, and only those are renegotiated. The decision then shows the old agreement next to the new one and which agents had to change their promises. Everything can be replayed from the persisted event log, starting with the disruption itself. At each step the graph is rebuilt as it was, including resource values from before the disruption, so the replay never shows future state. A plain-language story panel explains every recorded event next to the technical transcript, and an optional Judge tour walks through the key ideas using live data. A verified plan is a *plan* (orders scheduled, not delivered). Executing it moves the commitments ACCEPTED → FULFILLED after re-validation, in one transaction. A live integrity check proves that at most one agreement is accepted per scenario and that it still holds against the current state.

## How we built it
- **Relate (`relate-db` 1.3.0), embedded and file-backed** (`data/impossible.rl`): 21 node labels and 42 relationship types, 12 conflict-detection Cypher patterns, variable-length dependency traversal, a 14-query read-only evidence catalog, explicit transactions, and a single-writer worker thread (Relate connections are thread-affine).
- **LangGraph**: a 13-node typed workflow with a conditional negotiation loop, bounded to 6 rounds, with non-improvement detection and pause/step.
- **OR-Tools CP-SAT**: offered options and hard constraints as assumption literals, so infeasible solves name the agents who must concede. A deletion filter produces irreducible blocking sets.
- **FastAPI + SSE** backend; **React + TypeScript + Vite + Tailwind + Cytoscape** command center.
- Optional **Claude** adapter (structured outputs) that chooses among graph-derived concessions. It is validated and never trusted for math. The app runs fully without a key.

## Challenges
- Making the graph *drive* decisions rather than store them: who negotiates, what each disruption invalidates, which offers were already made, and what makes the final state safe all come from queries.
- Honest infeasibility: proving "impossible" with an irreducible set and quantified repairs, instead of making up an agreement.
- Determinism: a single-worker CP-SAT with a deterministic time budget, so the same inputs give identical runs (verified across repeats).

## Accomplishments
- Measured head-to-head against a graph-free baseline (same agents, same validator, local repair): verified agreement or proof in **6/6** cases vs **2/6**, and a better objective wherever both succeed. The benchmark was re-run on a later day and reproduced identically. We also report where the baseline wins (raw speed, ~300–950× faster) and an ablation showing that blast-radius participant scoping keeps negotiation local but does not by itself change outcomes.
- 111 backend tests, 23 frontend unit tests and 8 Playwright browser journeys, all passing; three independent code reviews whose findings were fixed with regression tests.

## What we learned
A database that understands relationships changes how multi-agent systems coordinate. Conflicts, dependencies and their history become things you can query instead of messages to chase.

## What's next
Multi-stop loads and split shipments, partial (per-order) execution with stock depletion, multiple warehouses per order, and LLM-negotiated concessions evaluated at scale.

## Built with
relate-db, Cypher, Python, LangGraph, OR-Tools CP-SAT, FastAPI, Pydantic, Server-Sent Events, React, TypeScript, Vite, Tailwind CSS, Cytoscape.js, Motion, Playwright, Vitest, pytest, Anthropic Claude (optional).

## Required disclosures
- Repository: https://github.com/patel-ayushi/IMPOSSIBLE (topics `relate`, `relate-neo4j-hackathon`). License: MIT.
- **AI Assistance:** Claude Code was used to assist with development and testing.
- All data is synthetic. No third-party code was copied; dependencies are listed with licenses in the README.

## Demo video
Script: `docs/DEMO_SCRIPT.md` (no video recorded yet).
