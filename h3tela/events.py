"""Event feed for the page and subscriptions between services. ARCHITECTURE.md section 6."""
from __future__ import annotations

import collections
import itertools
import secrets
import threading
import time
from typing import Any, Callable

from .security import public

RING = 2000


class Bus:
    """The newest event per (type, key) is kept, so a slow page gets every object once."""

    def __init__(self) -> None:
        self.boot = secrets.token_hex(8)
        self.log: Any = None                    # set by settings.create; used for broken subscribers
        self._lock = threading.Lock()
        self._ring: collections.OrderedDict[tuple[str, str], dict[str, Any]] = collections.OrderedDict()
        self._seq = 0
        self._lost = 0                          # newest seq that fell out of the ring
        self._single = itertools.count()
        self._subscribers: dict[str, list[Callable[[dict], None]]] = {}

    def publish(self, type: str, data: dict, key: str | None = None) -> None:
        """Stores a copy without absolute paths. Subscribers run in this thread and must be quick."""
        clean = public(data)
        with self._lock:
            slot = (type, "k" + key) if key is not None else (type, f"n{next(self._single)}")
            self._ring.pop(slot, None)
            self._seq += 1
            self._ring[slot] = {"seq": self._seq, "ts": int(time.time() * 1000), "type": type, "data": clean}
            while len(self._ring) > RING:
                self._lost = self._ring.popitem(last=False)[1]["seq"]
            targets = list(self._subscribers.get(type, ()))
        for fn in targets:
            try:
                fn(data)
            except Exception:                   # one bad subscriber must not stop the publisher
                if self.log is not None:
                    self.log.exception(f"subscriber of '{type}' failed")

    def subscribe(self, type: str, fn: Callable[[dict], None]) -> None:
        with self._lock:
            self._subscribers.setdefault(type, []).append(fn)

    def since(self, since: int | None, boot: str) -> tuple[int, bool, list[dict[str, Any]]]:
        """(newest seq, reset, events after `since`). reset = the page must load its state again."""
        with self._lock:
            if since is None or boot != self.boot or since < self._lost or since > self._seq:
                return self._seq, True, []
            events: list[dict[str, Any]] = []
            for event in reversed(self._ring.values()):
                if event["seq"] <= since:
                    break
                events.append(event)
            events.reverse()
            return self._seq, False, events
