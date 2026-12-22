"""Live previews of the sampling steps (F146). The plugin deletes each file when the next one is written."""
from __future__ import annotations

import threading
from typing import Any, Callable

from .errors import ApiError

MAX_BYTES = 64 << 20


class Live:
    """One slot: the newest file wins. The bytes stay in memory only while their job renders."""

    def __init__(self, app: Any, on_ready: Callable[[str, int, dict], None]):
        self.app = app
        self._on_ready = on_ready                       # (job id, tick, info), called without our lock
        self._cond = threading.Condition()
        self._slot: tuple[str, dict, dict, int] | None = None
        self._shown: dict[str, tuple[int, bytes]] = {}
        self._epoch = 0
        self._stop = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._stop = False
            self._thread = threading.Thread(target=self._loop, name="live", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._slot = None
            self._shown.clear()
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None

    def offer(self, job_id: str, file: dict, info: dict) -> None:
        """Called in the websocket thread: only notes the file."""
        with self._cond:
            self._slot = (job_id, dict(file), dict(info), self._epoch)
            self._cond.notify_all()

    def get(self, job_id: str) -> tuple[int, bytes] | None:
        with self._cond:
            return self._shown.get(job_id)

    def clear(self) -> None:
        """The run is over: drops the picture and everything that is still on its way."""
        with self._cond:
            self._epoch += 1
            self._slot = None
            self._shown.clear()

    def _loop(self) -> None:
        tick = 0
        while True:
            with self._cond:
                while self._slot is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                assert self._slot is not None
                job_id, file, info, epoch = self._slot
                self._slot = None
            data = self._fetch(file)
            if not data:
                continue
            with self._cond:
                if self._stop or epoch != self._epoch:
                    continue
                tick += 1                               # rises over all jobs, so a cached URL never repeats
                self._shown = {job_id: (tick, data)}
            try:
                self._on_ready(job_id, tick, info)
            except Exception:
                self.app.log.exception("live preview callback failed")

    def _fetch(self, file: dict) -> bytes:
        """b"" when the file is gone already, which is normal."""
        parts, size = [], 0
        try:
            for chunk in self.app.comfy.fetch(file, MAX_BYTES):
                size += len(chunk)
                if size > MAX_BYTES or self._stop:
                    return b""
                parts.append(chunk)
        except (ApiError, OSError):
            return b""
        except Exception:
            self.app.log.exception("live preview failed")
            return b""
        return b"".join(parts)
