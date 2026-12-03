"""In-process event fan-out (notification only - Relate is the source of truth)."""

from __future__ import annotations

import asyncio
import threading
from collections import defaultdict


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, sid: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=5000)
        loop = asyncio.get_running_loop()
        with self._lock:
            self._subs[sid].append((loop, q))
        return q

    def unsubscribe(self, sid: str, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs[sid] = [(l, x) for l, x in self._subs[sid] if x is not q]

    def publish(self, sid: str, event: dict) -> None:
        with self._lock:
            subs = list(self._subs.get(sid, []))
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, event)
            except RuntimeError:
                pass  # loop closed


class Cancelled(Exception):
    pass


class Gate:
    """Pause / step / cancel control evaluated at LangGraph node boundaries."""

    def __init__(self, pace: float = 0.0) -> None:
        self._cv = threading.Condition()
        self.mode = "run"
        self._steps = 0
        self.cancelled = False
        self.pace = pace

    def pause(self) -> None:
        with self._cv:
            self.mode = "paused"
            self._cv.notify_all()

    def resume(self) -> None:
        with self._cv:
            self.mode = "run"
            self._cv.notify_all()

    def step(self) -> None:
        with self._cv:
            self.mode = "paused"
            self._steps += 1
            self._cv.notify_all()

    def cancel(self) -> None:
        with self._cv:
            self.cancelled = True
            self._cv.notify_all()

    def wait_turn(self) -> None:
        with self._cv:
            while self.mode == "paused" and self._steps == 0 and not self.cancelled:
                self._cv.wait(0.25)
            if self.cancelled:
                raise Cancelled()
            if self.mode == "paused" and self._steps > 0:
                self._steps -= 1
            if self.pace > 0 and self.mode == "run":
                self._cv.wait(self.pace)
                if self.cancelled:
                    raise Cancelled()
