"""Background tasks (cuts, joins, RefMod): two workers, progress, cancel. They live in memory only."""
from __future__ import annotations

import queue
import secrets
import threading
import time
from typing import Any, Callable

from .errors import ApiError, Cancelled, not_found

OPEN = ("queued", "running")
KEEP = 50                          # finished tasks that stay visible
WORKERS = 2
EVENT_S = 0.5                      # at most two progress events per second and task


class TaskCtx:
    """What a task function gets."""

    def __init__(self, service: "Tasks", task: dict):
        self._service, self._task = service, task
        self.id: str = task["id"]
        self._flag = threading.Event()
        self._last = 0.0

    def progress(self, x: float) -> None:
        """Share done, 0 to 1."""
        now = time.monotonic()
        with self._service._lock:
            self._task["done"] = round(min(1.0, max(0.0, float(x))), 3)
            if now - self._last < EVENT_S:
                return
            self._last = now
        self._service._publish(self._task)

    def cancelled(self) -> bool:
        return self._flag.is_set() or self._service.app.stopping

    def check(self) -> None:
        """Raises `Cancelled` when the task shall stop."""
        if self.cancelled():
            raise Cancelled()


class Tasks:
    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.RLock()
        self._tasks: dict[str, dict] = {}
        self._keys: dict[str, tuple[str, str]] = {}         # id -> (kind, key)
        self._ctx: dict[str, TaskCtx] = {}
        self._done: dict[str, threading.Event] = {}
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._threads: list[threading.Thread] = []

    # -- service

    def start(self) -> None:
        for n in range(WORKERS):
            thread = threading.Thread(target=self._work, name=f"tasks-{n + 1}", daemon=True)
            self._threads.append(thread)
            thread.start()

    def stop(self) -> None:
        with self._lock:
            for ctx in self._ctx.values():
                ctx._flag.set()
        for _ in self._threads:
            self._queue.put(None)
        for thread in self._threads:
            thread.join(10)

    # -- interface

    def run(self, kind: str, title: str, fn: Callable[[TaskCtx], dict], key: str = "", ref: str | None = None) -> dict:
        """Queues `fn` and returns the Task. The same kind and key while one is open = that one.

        `ref` is the field of the Task; without it the key is used.
        """
        with self._lock:
            if self.app.stopping:
                raise ApiError(503, "stopping", "伺服器正在關閉")
            if key:
                for tid, known in self._keys.items():
                    if known == (kind, key) and self._tasks[tid]["state"] in OPEN and not self._ctx[tid]._flag.is_set():
                        return dict(self._tasks[tid])
            task = {"id": secrets.token_hex(8), "kind": kind, "title": title, "ref": key if ref is None else ref,
                    "created": int(time.time() * 1000), "state": "queued", "done": 0.0, "result": None, "error": None}
            tid = task["id"]
            self._tasks[tid], self._keys[tid] = task, (kind, key)
            self._ctx[tid], self._done[tid] = TaskCtx(self, task), threading.Event()
            answer = dict(task)
        self._publish(task)
        self._queue.put((tid, fn))
        return answer

    def defer(self, fn: Callable[[], None]) -> None:
        """Runs a small piece of internal work aside, for event subscribers that must return at once.

        Not in a worker: two long joins would hold it back for minutes.
        """
        def work() -> None:
            try:
                fn()
            except Exception:
                self.app.log.exception("deferred work failed")

        threading.Thread(target=work, name="tasks-aside", daemon=True).start()

    def get(self, task_id: str) -> dict:
        with self._lock:
            if task_id not in self._tasks:
                raise not_found("找不到這個工作，伺服器重新啟動後背景工作不會保留")
            return dict(self._tasks[task_id])

    def wait(self, task_id: str, timeout: float) -> dict:
        """The Task after it ended, or as it is after `timeout` seconds."""
        done = self._done.get(task_id)
        if done:
            done.wait(timeout)
        return self.get(task_id)

    def list(self) -> list[dict]:
        """Newest first."""
        with self._lock:
            return [dict(t) for t in reversed(self._tasks.values())]

    def active(self) -> int:
        with self._lock:
            return sum(t["state"] in OPEN for t in self._tasks.values())

    def cancel(self, task_id: str) -> dict:
        """A waiting task ends at once, a running one at its next check."""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise not_found("找不到這個工作")
            ctx = self._ctx.get(task_id)
            if ctx:
                ctx._flag.set()
            waiting = task["state"] == "queued"
        if waiting:
            self._finish(task_id, "canceled")
        return self.get(task_id)

    # -- workers

    def _publish(self, task: dict) -> None:
        with self._lock:
            data = dict(task)
        self.app.bus.publish("task", data, data["id"])

    def _work(self) -> None:
        while (entry := self._queue.get()) is not None:
            tid, fn = entry
            with self._lock:
                task = self._tasks.get(tid)
                if task is None or task["state"] != "queued":
                    continue
                task["state"], ctx = "running", self._ctx[tid]
            self._publish(task)
            try:
                ctx.check()
                # a result that is there counts, even if a cancel came at the last moment
                self._finish(tid, "done", result=fn(ctx) or {})
            except Cancelled:
                self._finish(tid, "canceled")
            except ApiError as error:
                self._finish(tid, "error", error={"code": error.code, "message": error.message})
            except Exception:
                self.app.log.exception(f"task {task['kind']} failed")
                self._finish(tid, "error", error={"code": "internal", "message": "處理時發生未預期的錯誤，細節在伺服器記錄檔"})

    def _finish(self, tid: str, state: str, *, result: dict | None = None, error: dict | None = None) -> None:
        with self._lock:
            task = self._tasks[tid]
            if task["state"] not in OPEN:
                return
            task.update(state=state, result=result, error=error)
            if state == "done":
                task["done"] = 1.0
            self._ctx.pop(tid, None)
            ended = [t["id"] for t in self._tasks.values() if t["state"] not in OPEN]
            for old in ended[:-KEEP]:
                for table in (self._tasks, self._keys, self._done):
                    table.pop(old, None)
            done = self._done.get(tid)
        self._publish(task)
        if done:
            done.set()


def create(app: Any) -> Tasks:
    return Tasks(app)
