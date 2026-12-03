"""Agent tests: valid structured proposals, responsiveness to state, bounded negotiation, LLM output containment."""

from types import SimpleNamespace

import pytest

from impossible.agents.llm import ConcessionChoice, LLMAdapter
from impossible.agents.policies import AGENTS
from impossible.domain.commitments import CommitmentDraft
from impossible.domain.models import world_from_spec
from impossible.domain.scenarios import SCENARIOS
from impossible.graph import repository as repo
from impossible.negotiation.engine import screen_option
from impossible.solver.options import option_universe

from tests.conftest import run_to_end


@pytest.mark.parametrize("sid", list(SCENARIOS))
def test_agents_generate_valid_deterministic_proposals(sid):
    world = world_from_spec(SCENARIOS[sid])
    for code in ("PULSE", "VAULT", "NOVA", "ATLAS"):
        a = AGENTS[code].propose(world)
        b = AGENTS[code].propose(world)
        assert [d.model_dump() for d in a] == [d.model_dump() for d in b]
        for d in a:
            CommitmentDraft.model_validate(d.model_dump())
            assert d.agent == code
            assert d.allocations, "every commitment claims at least one resource"


def test_agents_respond_to_changed_conditions():
    world = world_from_spec(SCENARIOS["last-truck"])
    world.trucks["T1"].active = False
    assert all(d.truck != "T1" for d in AGENTS["ATLAS"].propose(world))
    assert all(d.truck != "T1" for d in AGENTS["NOVA"].propose(world))
    world.lots["L-FRZ-1"].qty = 20
    res = AGENTS["VAULT"].propose(world)
    assert sum(d.qty for d in res if d.lot == "L-FRZ-1") <= 20
    nova = AGENTS["NOVA"].propose(world)
    assert sum(d.qty for d in nova if d.kind == "PROCURE") == 90 - 20, "NOVA buys the new shortfall"


def test_screen_rejects_individually_impossible_offers():
    world = world_from_spec(SCENARIOS["impossible-deadline"])
    op = option_universe(world)["tr:O1:T2:R-O1-A"]  # 40-unit truck for a 75-unit critical order
    ok, why = screen_option(world, op, set())
    assert not ok and "40" in why


def test_llm_output_is_validated_and_contained(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    llm = LLMAdapter()

    class FakeMessages:
        def __init__(self, out):
            self.out = out

        def parse(self, **kw):
            assert "test-key-not-used" not in str(kw), "secrets must never be sent in prompts"
            if isinstance(self.out, Exception):
                raise self.out
            return SimpleNamespace(stop_reason="end_turn", parsed_output=self.out)

    cands = [{"id": "ext:O3", "description": "x"}, {"id": "cont", "description": "y"}]
    llm._client = SimpleNamespace(messages=FakeMessages(ConcessionChoice(option_ids=["DROP TABLE", "cont", "ext:O3", "cont"], rationale="r")))
    ids, why = llm.choose_concessions({"name": "n", "role": "r", "objective": "o"}, {}, "s", cands, k=1)
    assert ids == ["cont"], "unknown ids are discarded and the count is capped"
    llm._client = SimpleNamespace(messages=FakeMessages(ConcessionChoice(option_ids=["nope"], rationale="r")))
    assert llm.choose_concessions({"name": "n", "role": "r", "objective": "o"}, {}, "s", cands, k=2) is None
    llm._client = SimpleNamespace(messages=FakeMessages(RuntimeError("network down")))
    assert llm.choose_concessions({"name": "n", "role": "r", "objective": "o"}, {}, "s", cands, k=2) is None


def test_negotiation_rounds_are_bounded(controller):
    run, res = run_to_end(controller, "vanishing-inventory", max_rounds=1)
    r = controller.worker.run(lambda c: repo.get_run(c, run))
    assert r["rounds"] <= 1
    assert res["outcome"] in ("FEASIBLE", "UNRESOLVED", "INFEASIBLE")


def test_offers_are_never_repeated(controller):
    run, _ = run_to_end(controller, "impossible-deadline")
    opts = controller.worker.run(lambda c: repo.rows(c, "MATCH (o:CounterOffer {run: $run}) RETURN o.option AS o", {"run": run}))
    names = [o["o"] for o in opts]
    assert len(names) == len(set(names)), "the graph negotiation history prevents repeated offers"


def test_failed_agent_leaves_nothing_half_committed(controller, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("agent crashed")
    monkeypatch.setattr(AGENTS["PULSE"], "vote", boom)
    run = controller.start("last-truck", pace=0.0)
    a = controller.wait("last-truck")
    assert a.error and "agent crashed" in a.error
    st = controller.worker.run(lambda c: repo.get_run(c, run))
    assert st["status"] == "FAILED"
    n = controller.worker.run(lambda c: repo.one(c, "MATCH (c:Commitment {run: $run, status: 'ACCEPTED'}) RETURN count(c) AS n", {"run": run}))
    assert n["n"] == 0
    d = controller.worker.run(lambda c: repo.one(c, "MATCH (d:Decision {run: $run}) RETURN count(d) AS n", {"run": run}))
    assert d["n"] == 0
