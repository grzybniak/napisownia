"""Real-time broadcast hub.

One `Hub` is shared globally. Each WebSocket client subscribes and gets its own
asyncio.Queue; the synchronous (thread-local) presentation service pokes the hub
via `emit`, which pushes every change onto every client queue. A monotonic
`version` counter also backs the HTTP long-poll endpoint so HTTP-only clients
still get pushed updates.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List


class Hub:
    def __init__(self) -> None:
        self._subscribers: List[asyncio.Queue] = []
        self._versions: List[int] = [0]  # monotonic, mutated by emit
        self._sub_lock = __import__("threading").RLock()
        self.latest: Dict[str, Any] = {}  # latest event_type -> value (for late joiners)

    @property
    def version(self) -> int:
        return self._versions[0]

    async def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        with self._sub_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._sub_lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

    def emit(self, event_type: str, value: Any = None) -> None:
        """Called synchronously from the presentation service (any thread).

        Non-blocking: enqueues to every live subscriber queue. The loop only
        *pops*; `emit` only *pushes*, so it never blocks or awaits.
        """
        self.latest[event_type] = value
        self._versions[0] += 1
        # Fan out to every current subscriber.
        with self._sub_lock:
            queues = list(self._subscribers)
        for q in queues:
            # asyncio.Queue is not thread-safe; put_nowait may run on a caller
            # thread, so we marshal through the loop when one is running.
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None and loop.is_running():
                loop.call_soon(self._put, q, event_type, value)
            else:
                q.put_nowait((event_type, value))

    @staticmethod
    def _put(q: asyncio.Queue, event_type: str, value: Any) -> None:
        try:
            q.put_nowait((event_type, value))
        except asyncio.QueueFull:
            pass
