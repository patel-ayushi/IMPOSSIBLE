"""Graph tests: persistence, parameterization, conflict discovery, dependency paths, single-writer safety."""

import threading

import pytest
import relate

from impossible.agents.policies import AGENTS
from impossible.domain.commitments import drafts_to_plan, plan_to_drafts
from impossible.domain.models import world_from_spec
from impossible.domain.scenarios import SCENARIOS
from impossible.graph import repository as repo
from impossible.graph.worker import GraphWorker
from impossible.solver.validator import validate


def seed_and_propose(w: GraphWorker, sid: str):
    w.run(lambda c: repo.seed_scenario(c, SCENARIOS[sid]))
    world = w.run(lambda c: repo.load_world(c, sid))
    run = w.run(lambda c: repo.create_run(c, sid, "policy", "test", None, world.version))
    rid = w.run(lambda c: repo.create_round(c, sid, run, 0, "proposals", 1))
    drafts, idx = [], 1
    for code in ("PULSE", "VAULT", "NOVA", "ATLAS"):
        ds = AGENTS[code].propose(world)
        drafts += ds
        w.run(lambda c, ds=ds, code=code, idx=idx: repo.persist_proposal(c, sid, run, rid, code, ds, 1, idx))
        idx += len(ds)
    funds = AGENTS["LEDGER"].propose_funding(world, [d for d in drafts if d.cost > 0])
    w.run(lambda c: repo.persist_proposal(c, sid, run, rid, "LEDGER", funds, 1, idx))
    w.run(lambda c: repo.link_commitments(c, sid, run))
    return world, run, rid, drafts + funds


def test_graph_persists_after_restart(db_path):
    w = GraphWorker(db_path)
    w.run(repo.init_schema)
    seed_and_propose(w, "last-truck")
    before = w.run(lambda c: repo.graph_stats(c, "last-truck"))
    w.close()
    w2 = GraphWorker(db_path)
    after = w2.run(lambda c: repo.graph_stats(c, "last-truck"))
    world = w2.run(lambda c: repo.load_world(c, "last-truck"))
    w2.close()
    assert before["nodes"] == after["nodes"] > 50
    assert before["relationships"] == after["relationships"] > 50
    assert world.model_dump(exclude={"version"}) == world_from_spec(SCENARIOS["last-truck"]).model_dump(exclude={"version"})


def test_nodes_and_edges_connected(worker):
    seed_and_propose(worker, "last-truck")
    r = worker.run(lambda c: repo.one(c, "MATCH (l:InventoryLot {id: 'last-truck/L-FRZ-1'})-[:RESOURCE_LOCATED_AT]->(w:Warehouse) "
                                         "RETURN w.key AS wh"))
    assert r == {"wh": "W1"}
    r = worker.run(lambda c: repo.one(c, "MATCH (a:Agent {code: 'ATLAS', sid: 'last-truck'})-[:AGENT_MADE_PROPOSAL]->(:Proposal)"
                                         "-[:PROPOSAL_INCLUDES]->(c:Commitment)-[:COMMITMENT_ALLOCATES_RESOURCE]->(t:Truck) "
                                         "RETURN count(c) AS n"))
    assert r["n"] == 3


def test_parameterized_queries_resist_injection(worker):
    seed_and_propose(worker, "last-truck")
    before = worker.run(lambda c: repo.graph_stats(c))["nodes"]
    evil = "x'}) DETACH DELETE n //"
    assert worker.run(lambda c: repo.scenario_summary(c, evil)) is None
    assert worker.run(lambda c: repo.list_events(c, evil)) == []
    assert worker.run(lambda c: repo.graph_stats(c))["nodes"] == before


@pytest.mark.parametrize("sid", list(SCENARIOS))
def test_cypher_conflicts_match_independent_validator(worker, sid):
    world, run, _, drafts = seed_and_propose(worker, sid)
    found = worker.run(lambda c: repo.detect_conflicts(c, sid, run))
    violations = validate(world, drafts_to_plan(world, drafts))
    assert found, "every scenario starts with at least one real conflict"
    assert sorted({(x["kind"], x["constraint"]) for x in found}) == sorted({(v.kind, v.constraint) for v in violations})


def test_shared_resource_conflict_discovered(worker):
    _, run, _, _ = seed_and_propose(worker, "last-truck")
    found = worker.run(lambda c: repo.detect_conflicts(c, "last-truck", run))
    truck = [x for x in found if x["kind"] == "TRUCK_DOUBLE_BOOKED"]
    assert len(truck) == 1 and truck[0]["resource"] == "last-truck/T1"
    agents = worker.run(lambda c: repo.rows(c, "UNWIND $ids AS i MATCH (c:Commitment {id: i}) RETURN c.agent AS a",
                                            {"ids": truck[0]["commitments"]}))
    assert {a["a"] for a in agents} == {"ATLAS", "NOVA"}


def test_dependency_paths_and_blast_radius(worker):
    _, run, rid, _ = seed_and_propose(worker, "last-truck")
    chain = worker.run(lambda c: repo.rows(c,
        "MATCH p = (pr:Commitment {run: $run, kind: 'PROMISE', order: 'O3'})-[:COMMITMENT_DEPENDS_ON*1..3]->(k:Commitment {kind: 'PICKUP'}) "
        "RETURN [n IN nodes(p) | n.kind] AS kinds", {"run": run}))
    assert ["PROMISE", "TRANSPORT", "PROCURE", "PICKUP"] in [c["kinds"] for c in chain]
    found = worker.run(lambda c: repo.detect_conflicts(c, "last-truck", run))
    worker.run(lambda c: repo.persist_conflicts(c, "last-truck", run, rid, found, 2))
    radius = worker.run(lambda c: repo.blast_radius(c, run))
    truck = next(r for r in radius if r["kind"] == "TRUCK_DOUBLE_BOOKED")
    assert "O3" in truck["orders"] and {"ATLAS", "NOVA", "PULSE"} <= set(truck["agents"])


def test_relate_connections_are_thread_affine(tmp_path):
    conn = relate.connect(str(tmp_path / "affinity.rl"))
    errors = []

    def other():
        try:
            conn.execute("RETURN 1 AS x")
        except Exception as e:  # noqa: BLE001
            errors.append(type(e).__name__)
    t = threading.Thread(target=other)
    t.start()
    t.join()
    conn.close()
    assert errors, "Relate must refuse cross-thread use - the reason for the single-writer worker"


def test_concurrent_writes_are_serialized(worker):
    worker.run(lambda c: repo.seed_scenario(c, SCENARIOS["last-truck"]))
    seqs, lock = [], threading.Lock()

    def writer(i):
        for _ in range(10):
            ev = worker.run(lambda c: repo.emit_event(c, "last-truck", None, "TEST", f"w{i}"))
            with lock:
                seqs.append(ev["seq"])
    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(seqs) == list(range(1, 81)), "event sequence must be gap-free and unique under concurrency"


def test_stale_commit_is_refused_and_rolled_back(worker):
    world, run, _, drafts = seed_and_propose(worker, "last-truck")
    statuses = worker.run(lambda c: repo.rows(c, "MATCH (c:Commitment {run: $run}) RETURN c.status AS s", {"run": run}))
    with pytest.raises(repo.StaleStateError):
        worker.run(lambda c: repo.commit_agreement(c, "last-truck", run, world.version + 7, [], {"costs": {"objective": 0, "spend": 0}},
                                                   [], [], 99, None))
    after = worker.run(lambda c: repo.rows(c, "MATCH (c:Commitment {run: $run}) RETURN c.status AS s", {"run": run}))
    assert statuses == after


def test_conflicting_agreement_never_committed(worker):
    """Even if a caller hands the repository an invalid plan, the in-transaction invariant rolls it back."""
    world, run, _, drafts = seed_and_propose(worker, "last-truck")
    bad = drafts_to_plan(world, drafts)  # round-0 merge double-books Reefer-01
    final = plan_to_drafts(world, bad)
    with pytest.raises(repo.InvariantViolation):
        worker.run(lambda c: repo.commit_agreement(c, "last-truck", run, world.version, final,
                                                   {"costs": {"objective": 0, "spend": 0}}, [], [], 50, None))
    n = worker.run(lambda c: repo.one(c, "MATCH (c:Commitment {run: $run, status: 'ACCEPTED'}) RETURN count(c) AS n", {"run": run}))
    assert n["n"] == 0
    d = worker.run(lambda c: repo.one(c, "MATCH (d:Decision {run: $run}) RETURN count(d) AS n", {"run": run}))
    assert d["n"] == 0


def test_lifecycle_transitions_are_enforced(worker):
    _, run, _, _ = seed_and_propose(worker, "last-truck")
    ids = [r["id"] for r in worker.run(lambda c: repo.rows(c, "MATCH (c:Commitment {run: $run}) RETURN c.id AS id", {"run": run}))]
    assert worker.run(lambda c: repo.set_commitment_status(c, ids, "FULFILLED", 5)) == 0  # PROPOSED -> FULFILLED illegal
    assert worker.run(lambda c: repo.set_commitment_status(c, ids[:2], "CONFLICTED", 5)) == 2
    log = worker.run(lambda c: repo.one(c, "MATCH (c:Commitment {id: $i}) RETURN c.status_log AS l", {"i": ids[0]}))
    assert log["l"][-1] == "5:CONFLICTED"


# ---------------------------------------------------------------- regressions from code review

def test_moved_pickup_does_not_block_a_valid_commit(worker):
    """A PROCURE kept from the proposal must not stay bound to its rejected PICKUP version."""
    from impossible.solver.cpsat import SolveRequest, solve
    from impossible.solver.options import option_universe
    sid = "last-truck"
    worker.run(lambda c: repo.seed_scenario(c, SCENARIOS[sid]))
    world = worker.run(lambda c: repo.load_world(c, sid))
    run = worker.run(lambda c: repo.create_run(c, sid, "policy", "test", None, world.version))
    rid = worker.run(lambda c: repo.create_round(c, sid, run, 0, "proposals", 1))
    final_plan = solve(SolveRequest(world=world, enabled=set(option_universe(world)), hard_assumptions=False)).plan
    final = plan_to_drafts(world, final_plan)
    pk = next(d for d in final if d.kind == "PICKUP")
    late = pk.model_copy(update={"start": pk.start + 30, "end": pk.end + 30,
                                 "allocations": [pk.allocations[0].model_copy(update={"start": pk.start + 30, "end": pk.end + 30})]})
    proposed = [late if d.kind == "PICKUP" else d for d in final]  # same PROCURE, pickup proposed later
    worker.run(lambda c: repo.persist_proposal(c, sid, run, rid, "NOVA", proposed, 1, 1))
    worker.run(lambda c: repo.link_commitments(c, sid, run))
    res = worker.run(lambda c: repo.commit_agreement(c, sid, run, world.version, final,
                                                     {"costs": {"objective": 0, "spend": 0}, "contingency": True}, [], [], 9, None))
    assert res["revised"] >= 1


def test_only_one_accepted_agreement_per_scenario(controller):
    from tests.conftest import run_to_end
    r1, _ = run_to_end(controller, "last-truck")
    r2, _ = run_to_end(controller, "last-truck")
    rows = controller.worker.run(lambda c: repo.rows(c, "MATCH (c:Commitment {sid: 'last-truck', status: 'ACCEPTED'}) "
                                                       "RETURN DISTINCT c.run AS run"))
    assert [r["run"] for r in rows] == [r2]


def test_infeasible_decision_refused_on_stale_version(worker):
    world, run, _, _ = seed_and_propose(worker, "impossible-deadline")
    with pytest.raises(repo.StaleStateError):
        worker.run(lambda c: repo.commit_infeasible(c, "impossible-deadline", run, {"blocking": []}, 9, "INFEASIBLE",
                                                    world.version + 1))


def test_version_keeps_increasing_across_resets(worker):
    worker.run(lambda c: repo.seed_scenario(c, SCENARIOS["last-truck"]))
    worker.run(lambda c: repo.seed_scenario(c, SCENARIOS["last-truck"]))
    assert worker.run(lambda c: repo.scenario_summary(c, "last-truck"))["version"] == 2
