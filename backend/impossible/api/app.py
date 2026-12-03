"""FastAPI application: versioned REST + Server-Sent Events. The backend is the source of truth."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from impossible.agents.llm import LLMAdapter
from impossible.agents.policies import PROFILES
from impossible.domain.scenarios import SCENARIOS
from impossible.graph import repository as repo
from impossible.graph.queries import BY_ID, CATALOG
from impossible.sim.controller import Controller

log = logging.getLogger("impossible.api")
ROOT = Path(__file__).resolve().parents[3]
DB_PATH = os.environ.get("IMPOSSIBLE_DB", str(ROOT / "data" / "impossible.rl"))
RUN_KEY = re.compile(r"^run-\d{1,5}$")


class StartRun(BaseModel):
    mode: Literal["policy", "llm"] = "policy"
    pace: float = Field(default=0.45, ge=0, le=3, description="seconds of display pacing between workflow nodes")
    max_rounds: int = Field(default=6, ge=1, le=10)


class ControlAction(BaseModel):
    action: Literal["pause", "resume", "step"]


class ChaosRequest(BaseModel):
    kind: Literal["remove_truck", "restore_truck", "reduce_inventory", "add_inventory", "reduce_budget",
                  "increase_budget", "advance_deadline", "extend_deadline", "delay_supplier", "raise_priority"]
    target: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9\-]+$")
    amount: int | None = Field(default=None, ge=0, le=100_000)
    label: str | None = Field(default=None, max_length=120)
    auto_replan: bool = True
    mode: Literal["policy", "llm"] = "policy"
    pace: float = Field(default=0.45, ge=0, le=3)


class QueryRun(BaseModel):
    sid: str
    run: str | None = None


def create_app(db_path: str | None = None, seed: bool = True) -> FastAPI:
    controller_box: dict[str, Controller] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        c = Controller(db_path or DB_PATH)
        if seed:
            c.ensure_seeded()
        controller_box["c"] = c
        app.state.controller = c
        yield
        c.close()

    app = FastAPI(title="IMPOSSIBLE - Autonomous AI Negotiation Arena", version="1.0.0", lifespan=lifespan,
                  description="Five agents. Conflicting promises. One shared reality - persisted in Relate.")
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"])

    def ctl() -> Controller:
        return controller_box["c"]

    def check_sid(sid: str) -> str:
        if sid not in SCENARIOS:
            raise HTTPException(404, f"unknown scenario '{sid}'")
        return sid

    def run_id(sid: str, key: str) -> str:
        if not RUN_KEY.match(key):
            raise HTTPException(400, "invalid run key")
        return repo.gid(sid, key)

    def db(fn):
        return ctl().worker.run(fn)

    # ---------------------------------------------------------------- health

    @app.get("/api/v1/health")
    def health() -> dict:
        return {"status": "ok", "time": time.time()}

    @app.get("/api/v1/ready")
    def ready() -> dict:
        stats = db(lambda c: repo.graph_stats(c))
        seeded = [k for k in SCENARIOS if db(lambda c, k=k: repo.scenario_exists(c, k))]
        return {"ready": len(seeded) == len(SCENARIOS), "store": ctl().db_path, "storage": "file-backed (Relate .rl)",
                "graph": {"nodes": stats["nodes"], "relationships": stats["relationships"]}, "seeded": seeded,
                "llm_available": LLMAdapter.configured(), "relate_version": __import__("relate").__version__}

    # ---------------------------------------------------------------- scenarios

    @app.get("/api/v1/scenarios")
    def list_scenarios() -> list[dict]:
        out = []
        for key, spec in SCENARIOS.items():
            s = db(lambda c, k=key: repo.scenario_summary(c, k)) or {}
            out.append({"id": key, "name": spec.name, "difficulty": spec.difficulty, "tagline": spec.tagline,
                        "status": s.get("status", "NOT_SEEDED"), "version": s.get("version"), "runs": s.get("run_count", 0),
                        "running": ctl().is_running(key)})
        return out

    def _init(sid: str) -> dict:
        check_sid(sid)
        try:
            return ctl().initialize(sid)
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/v1/scenarios/{sid}/initialize")
    def initialize(sid: str) -> dict:
        return {"scenario": sid, **_init(sid)}

    @app.post("/api/v1/scenarios/{sid}/reset")
    def reset(sid: str) -> dict:
        return {"scenario": sid, "reset": True, **_init(sid)}

    @app.get("/api/v1/scenarios/{sid}/state")
    def state(sid: str) -> dict:
        check_sid(sid)
        summary = db(lambda c: repo.scenario_summary(c, sid))
        if not summary:
            raise HTTPException(409, "scenario not initialized")
        world = db(lambda c: repo.load_world(c, sid))
        runs = db(lambda c: repo.list_runs(c, sid))
        a = ctl().active.get(sid)
        spec = SCENARIOS[sid]
        return {"scenario": {**summary, "briefing": spec.briefing}, "world": world.model_dump(), "runs": runs,
                "active": {"run": a.run, "running": a.thread.is_alive(), "mode": a.gate.mode, "error": a.error} if a else None,
                "presets": [p.model_dump() for p in spec.chaos_presets],
                "agents": [p.__dict__ for p in PROFILES.values()], "llm_available": LLMAdapter.configured()}

    @app.get("/api/v1/scenarios/{sid}/agents")
    def agents(sid: str) -> list[dict]:
        check_sid(sid)
        latest = (db(lambda c: repo.scenario_summary(c, sid)) or {}).get("latest_run")
        evs = db(lambda c: repo.list_events(c, sid, latest)) if latest else []
        out = []
        for code, p in PROFILES.items():
            mine = [e for e in evs if e["agent"] == code]
            offers = [e for e in mine if e["type"] in ("COUNTEROFFER", "COUNTEROFFER_REJECTED")]
            out.append({**p.__dict__, "last_action": mine[-1]["summary"] if mine else None,
                        "offers": len(offers), "accepted_offers": sum(1 for e in offers if e["type"] == "COUNTEROFFER")})
        return out

    # ---------------------------------------------------------------- runs

    @app.post("/api/v1/scenarios/{sid}/runs")
    def start_run(sid: str, body: StartRun) -> dict:
        check_sid(sid)
        try:
            run = ctl().start(sid, mode=body.mode, pace=body.pace, max_rounds=body.max_rounds)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"run": run, "key": run.split("/")[-1]}

    @app.post("/api/v1/scenarios/{sid}/control")
    def control(sid: str, body: ControlAction) -> dict:
        check_sid(sid)
        try:
            return ctl().control(sid, body.action)
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/v1/scenarios/{sid}/runs")
    def runs(sid: str) -> list[dict]:
        check_sid(sid)
        return db(lambda c: repo.list_runs(c, sid))

    @app.get("/api/v1/scenarios/{sid}/runs/{key}")
    def run_detail(sid: str, key: str) -> dict:
        check_sid(sid)
        rid = run_id(sid, key)
        r = db(lambda c: repo.get_run(c, rid))
        if not r:
            raise HTTPException(404, "run not found")
        return r

    @app.get("/api/v1/scenarios/{sid}/runs/{key}/events")
    def run_events(sid: str, key: str) -> list[dict]:
        check_sid(sid)
        rid = run_id(sid, key)
        return db(lambda c: repo.list_events(c, sid, rid))

    @app.get("/api/v1/scenarios/{sid}/runs/{key}/rounds")
    def run_rounds(sid: str, key: str) -> list[dict]:
        check_sid(sid)
        rid = run_id(sid, key)
        return db(lambda c: repo.rows(c,
            "MATCH (r:NegotiationRun {id: $run})-[:HAS_ROUND]->(k:NegotiationRound) "
            "OPTIONAL MATCH (a:Agent)-[:AGENT_MADE_OFFER]->(o:CounterOffer)-[:IN_ROUND]->(k) "
            "OPTIONAL MATCH (x:Conflict)-[:DETECTED_IN]->(k) "
            "RETURN k.n AS round, k.phase AS phase, collect(DISTINCT {agent: a.code, option: o.option, status: o.status, "
            "description: o.description, reason: o.reason}) AS offers, count(DISTINCT x) AS conflicts ORDER BY round",
            {"run": rid}))

    @app.get("/api/v1/scenarios/{sid}/runs/{key}/commitments")
    def run_commitments(sid: str, key: str, status: str | None = Query(default=None, pattern=r"^[A-Z]+$")) -> list[dict]:
        check_sid(sid)
        rid = run_id(sid, key)
        return db(lambda c: repo.commitments(c, rid, [status] if status else None))

    @app.get("/api/v1/scenarios/{sid}/runs/{key}/proposals")
    def run_proposals(sid: str, key: str) -> list[dict]:
        check_sid(sid)
        rid = run_id(sid, key)
        return db(lambda c: repo.rows(c,
            "MATCH (a:Agent)-[:AGENT_MADE_PROPOSAL]->(p:Proposal {run: $run})-[:PROPOSAL_INCLUDES]->(c:Commitment) "
            "RETURN a.code AS agent, collect({key: c.key, kind: c.kind, description: c.description, status: c.status}) AS commitments "
            "ORDER BY agent", {"run": rid}))

    @app.get("/api/v1/scenarios/{sid}/runs/{key}/conflicts")
    def run_conflicts(sid: str, key: str) -> list[dict]:
        check_sid(sid)
        rid = run_id(sid, key)
        from impossible.negotiation.explain import Q_CONFLICT_EVIDENCE
        return db(lambda c: repo.rows(c, Q_CONFLICT_EVIDENCE, {"run": rid}))

    @app.get("/api/v1/scenarios/{sid}/runs/{key}/decision")
    def run_decision(sid: str, key: str) -> dict:
        check_sid(sid)
        rid = run_id(sid, key)
        d = db(lambda c: repo.one(c, "MATCH (d:Decision {run: $run}) RETURN d.outcome AS outcome, d.payload AS payload, "
                                     "d.explanation AS explanation", {"run": rid}))
        if not d:
            raise HTTPException(404, "no decision yet")
        return {"outcome": d["outcome"], "decision": json.loads(d["payload"]),
                "explanation": json.loads(d["explanation"]) if d.get("explanation") else None}

    @app.post("/api/v1/scenarios/{sid}/runs/{key}/fulfill")
    def fulfill(sid: str, key: str) -> dict:
        check_sid(sid)
        run_id(sid, key)
        try:
            return ctl().fulfill(sid, key)
        except (repo.LifecycleError, repo.StaleStateError, repo.InvariantViolation, RuntimeError) as e:
            raise HTTPException(409, str(e))

    @app.get("/api/v1/scenarios/{sid}/integrity")
    def integrity(sid: str) -> dict:
        check_sid(sid)
        return ctl().integrity(sid)

    @app.get("/api/v1/scenarios/{sid}/results")
    def results(sid: str) -> dict:
        check_sid(sid)
        runs_ = db(lambda c: repo.list_runs(c, sid))
        done = [r for r in runs_ if r.get("status") == "COMMITTED"]
        if not done:
            raise HTTPException(404, "no completed run")
        return run_decision(sid, done[-1]["key"])

    # ---------------------------------------------------------------- graph

    @app.get("/api/v1/scenarios/{sid}/graph")
    def graph(sid: str, run: str | None = None, at_seq: int | None = Query(default=None, ge=0)) -> dict:
        check_sid(sid)
        rid = run_id(sid, run) if run else None
        return db(lambda c: repo.graph_snapshot(c, sid, rid, at_seq))

    @app.get("/api/v1/nodes/{node_id:path}")
    def node(node_id: str) -> dict:
        if len(node_id) > 200 or not re.match(r"^[A-Za-z0-9\-_/:.]+$", node_id):
            raise HTTPException(400, "invalid node id")
        n = db(lambda c: repo.node_detail(c, node_id))
        if not n:
            raise HTTPException(404, "node not found")
        return n

    @app.get("/api/v1/stats")
    def stats(sid: str | None = None) -> dict:
        if sid:
            check_sid(sid)
        return db(lambda c: repo.graph_stats(c, sid))

    @app.get("/api/v1/queries")
    def queries() -> list[dict]:
        return [q.__dict__ for q in CATALOG]

    @app.post("/api/v1/queries/{qid}/run")
    def run_query(qid: str, body: QueryRun) -> dict:
        q = BY_ID.get(qid)
        if not q:
            raise HTTPException(404, "unknown query")
        check_sid(body.sid)
        params = {"sid": body.sid, "run": run_id(body.sid, body.run) if body.run else ""}
        if q.needs_run and not body.run:
            raise HTTPException(400, "this query needs a run")
        t = time.perf_counter()
        rows = db(lambda c: repo.rows(c, q.cypher, params))
        return {"query": q.__dict__, "params": params, "rows": rows, "ms": round((time.perf_counter() - t) * 1000, 2)}

    # ---------------------------------------------------------------- events / SSE

    @app.get("/api/v1/scenarios/{sid}/events")
    def events(sid: str, after: int = Query(default=0, ge=0), run: str | None = None) -> list[dict]:
        check_sid(sid)
        rid = run_id(sid, run) if run else None
        return db(lambda c: repo.list_events(c, sid, rid, after))

    @app.get("/api/v1/scenarios/{sid}/stream")
    async def stream(sid: str, request: Request, after: int = Query(default=0, ge=0)):
        check_sid(sid)
        bus = ctl().bus
        q = bus.subscribe(sid)

        async def gen():
            last = after

            async def catch_up(since: int) -> list[dict]:
                out: list[dict] = []
                while True:
                    page = await asyncio.to_thread(lambda s=since: ctl().worker.run(lambda c: repo.list_events(c, sid, None, s)))
                    out += page
                    if len(page) < 2000:
                        return out
                    since = page[-1]["seq"]

            try:
                for e in await catch_up(last):
                    last = max(last, e["seq"])
                    yield {"event": "graph-event", "id": str(e["seq"]), "data": json.dumps(e, default=str)}
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        e = await asyncio.wait_for(q.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield {"event": "ping", "data": "{}"}
                        continue
                    if e["seq"] <= last:
                        continue
                    batch = [e] if e["seq"] == last + 1 else await catch_up(last)  # gap: re-read from Relate
                    for x in batch:
                        if x["seq"] > last:
                            last = x["seq"]
                            yield {"event": "graph-event", "id": str(x["seq"]), "data": json.dumps(x, default=str)}
            finally:
                bus.unsubscribe(sid, q)

        return EventSourceResponse(gen())

    # ---------------------------------------------------------------- chaos

    @app.get("/api/v1/scenarios/{sid}/chaos/presets")
    def presets(sid: str) -> list[dict]:
        check_sid(sid)
        return [p.model_dump() for p in SCENARIOS[sid].chaos_presets]

    @app.post("/api/v1/scenarios/{sid}/chaos")
    def chaos(sid: str, body: ChaosRequest) -> dict:
        check_sid(sid)
        c = ctl()
        old = c.pace
        c.pace = body.pace
        try:
            return c.inject(sid, body.kind, body.target, body.amount, body.label, body.auto_replan, body.mode)
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e))
        except (repo.LifecycleError, RuntimeError) as e:
            raise HTTPException(409, str(e))
        finally:
            c.pace = old

    # ---------------------------------------------------------------- evaluation

    @app.get("/api/v1/scenarios/{sid}/compare")
    def compare(sid: str) -> dict:
        check_sid(sid)
        from impossible.evaluation.benchmark import compare_world
        world = db(lambda c: repo.load_world(c, sid))
        return compare_world(world)

    @app.get("/api/v1/evaluation")
    def evaluation() -> dict:
        p = ROOT / "docs" / "benchmark_results.json"
        if not p.exists():
            raise HTTPException(404, "run `uv run python scripts/benchmark.py` first")
        return json.loads(p.read_text())

    # ---------------------------------------------------------------- static frontend (production build)

    dist = ROOT / "frontend" / "dist"
    if dist.exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            f = dist / path
            if path and f.is_file() and dist in f.resolve().parents:
                return FileResponse(f)
            return FileResponse(dist / "index.html")

    return app


app = create_app()
