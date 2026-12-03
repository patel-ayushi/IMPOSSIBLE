"""Single-writer graph worker.

Relate connections are thread-affine (``ProgrammingError kind=WrongThread``
from any other thread) and a file-backed store admits one writable process.
All database access therefore goes through one dedicated thread that owns the
only connection. Jobs are executed strictly one at a time, so a job that opens
an explicit transaction can never interleave with another job.
"""

from __future__ import annotations

import logging
import queue
import threading
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

import relate

log = logging.getLogger("impossible.graph")
T = TypeVar("T")


@contextmanager
def transaction(conn: Any) -> Iterator[Any]:
    """Explicit Relate transaction: commit on success, roll back on any error."""
    conn.autocommit = False
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True


class GraphWorker:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._q: queue.Queue[tuple[Callable[[Any], Any], Future] | None] = queue.Queue()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._loop, name="relate-graph-worker", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=30)
        if self._error:
            raise self._error

    def _loop(self) -> None:
        try:
            conn = relate.connect(self.path)
        except BaseException as e:  # pragma: no cover - surfaced to constructor
            self._error = e
            self._ready.set()
            return
        self._ready.set()
        log.info("Relate store opened at %s", self.path)
        while True:
            item = self._q.get()
            if item is None:
                break
            fn, fut = item
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(conn))
            except BaseException as e:
                if getattr(conn, "autocommit", True) is False:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    conn.autocommit = True
                fut.set_exception(e)
        conn.close()
        log.info("Relate store closed")

    def submit(self, fn: Callable[[Any], T]) -> Future:
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut

    def run(self, fn: Callable[[Any], T], timeout: float | None = None) -> T:
        """Block until the job ran. No default timeout: abandoning a queued write could apply it later unseen."""
        if threading.current_thread() is self._thread:
            raise RuntimeError("GraphWorker.run called from the worker thread (would deadlock)")
        return self.submit(fn).result(timeout=timeout)

    def close(self) -> None:
        self._q.put(None)
        self._thread.join(timeout=30)
