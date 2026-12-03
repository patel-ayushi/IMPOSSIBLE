import pytest

from impossible.graph import repository as repo
from impossible.graph.worker import GraphWorker
from impossible.sim.controller import Controller


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.rl")


@pytest.fixture
def worker(db_path):
    w = GraphWorker(db_path)
    w.run(repo.init_schema)
    yield w
    w.close()


@pytest.fixture
def controller(db_path):
    c = Controller(db_path, pace=0.0)
    c.ensure_seeded()
    yield c
    c.close()


def run_to_end(c: Controller, sid: str, **kw) -> tuple[str, dict]:
    run = c.start(sid, pace=0.0, **kw)
    a = c.wait(sid, timeout=120)
    assert a is not None and not a.thread.is_alive(), "run did not finish"
    assert a.error is None, a.error
    return run, a.result or {}
