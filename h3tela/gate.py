"""Who may use the graphics card: the language model or a render. ARCHITECTURE.md section 8.5."""
from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

from .errors import ApiError, Cancelled
from .security import is_loopback

GPU_CACHE_S = 1.5
GPU_RETRY_S = 60.0                  # no nvidia-smi: ask again after this time
STEADY_READS = 4                    # so many equal readings in a row = nothing more will be freed
STEADY_MB = 150
GROWN_MB = 1500                     # more memory used than after the last LLM run: somebody loaded a model

Wait = Callable[[str], None]


class Gate:
    """`render` is always exclusive. `llm` and `render` exclude each other when the LLM shares the card."""

    def __init__(self, app: Any):
        self.app = app
        self._cond = threading.Condition()
        self._render = 0
        self._llm = 0
        self._llm_owns = False          # the card was handed to the LLM and no render ran since
        self._llm_mark = 0              # used memory when the last LLM run ended
        self._gpu: dict[str, int] | None = None
        self._gpu_time = 0.0
        self._gpu_lock = threading.Lock()
        self._smi: str | None = None

    # -- information

    def shares(self) -> bool:
        """Does the LLM use the same card? `auto` = its address is this PC."""
        value = str(self.app.cfg.llm_shares_gpu).lower()
        if value in ("yes", "true"):
            return True
        if value in ("no", "false"):
            return False
        url = str(self.app.cfg.llm_url or "")
        if not url:
            return False
        try:
            host = urlsplit(url if "://" in url else "http://" + url).hostname or ""
        except ValueError:
            return True
        return host == "0.0.0.0" or is_loopback(host)

    def llm_active(self) -> bool:
        """An LLM holder that keeps renders waiting."""
        with self._cond:
            return self._llm > 0

    def render_active(self) -> bool:
        with self._cond:
            return self._render > 0

    def gpu(self) -> dict[str, int] | None:
        """{used_mb, total_mb} of the first card, None without nvidia-smi."""
        with self._gpu_lock:
            age = time.monotonic() - self._gpu_time
            if self._gpu_time and age < (GPU_CACHE_S if self._gpu else GPU_RETRY_S):
                return dict(self._gpu) if self._gpu else None
            self._gpu = self._ask_gpu()
            self._gpu_time = time.monotonic()
            return dict(self._gpu) if self._gpu else None

    def _ask_gpu(self) -> dict[str, int] | None:
        exe = self._smi or _find_smi()
        if not exe:
            return None
        self._smi = exe
        try:
            out = subprocess.run(
                [exe, "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.decode("ascii", "replace")
            used, total = (int(float(x)) for x in out.strip().splitlines()[0].split(",")[:2])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            return None
        return {"used_mb": used, "total_mb": total} if total > 0 else None

    # -- render

    @contextlib.contextmanager
    def render(self, cancelled: Callable[[], bool], on_wait: Wait, *, force: bool = False) -> Iterator[None]:
        """Held for one job or one RefMod run. `force` = the prompt already runs in ComfyUI (after a restart)."""
        told = ""
        with self._cond:
            while not force and (self._render or self._llm):
                text = "等待語言模型寫完提示詞" if self._llm else "等待另一個顯示卡工作完成"
                if text != told:
                    told = text
                    self._tell(on_wait, text)
                    continue                            # the lock was open during the callback: look again
                self._check(cancelled)
                self._cond.wait(0.25)
            self._check(cancelled)
            self._render += 1
            self._llm_owns = False
        try:
            yield
        finally:
            with self._cond:
                self._render -= 1
                self._cond.notify_all()

    # -- LLM

    @contextlib.contextmanager
    def llm(self, cancelled: Callable[[], bool], on_wait: Wait) -> Iterator[None]:
        """Held around a run of LLM calls. Returns at once when the LLM runs on another machine."""
        if not self.shares():
            if cancelled():
                raise Cancelled()
            yield
            return
        told = ""
        with self._cond:
            while self._render:
                if not told:
                    told = "等待算圖完成"
                    self._tell(on_wait, told)
                    continue
                self._check(cancelled)
                self._cond.wait(0.25)
            self._check(cancelled)
            self._llm += 1                              # from here on no new render of ours starts
        try:
            self._wait_comfy(cancelled, on_wait)
            self._free(cancelled, on_wait)
            try:
                yield
            finally:
                gpu = self.gpu()
                self._llm_mark = gpu["used_mb"] if gpu else 0
        finally:
            with self._cond:
                self._llm -= 1
                self._cond.notify_all()

    def _tell(self, on_wait: Wait, text: str) -> None:
        """Calls back without our lock: the callback takes the lock of its own service."""
        self._cond.release()
        try:
            on_wait(text)
        finally:
            self._cond.acquire()

    def _check(self, cancelled: Callable[[], bool]) -> None:
        if self.app.stopping:
            raise Cancelled()
        self._cond.release()
        try:
            stop = cancelled()
        finally:
            self._cond.acquire()
        if stop:
            raise Cancelled()

    def _sleep(self, seconds: float, cancelled: Callable[[], bool]) -> None:
        end = time.monotonic() + seconds
        while True:
            if self.app.stopping or cancelled():
                raise Cancelled()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.25))

    def _wait_comfy(self, cancelled: Callable[[], bool], on_wait: Wait) -> None:
        """Until no render of ours is open and ComfyUI's queue is empty. ComfyUI offline = nothing runs there."""
        comfy = self.app.comfy
        if comfy is None:
            return
        told = False
        while True:
            jobs = self.app.jobs
            busy = self.render_active() or bool(jobs is not None and jobs.rendering())
            if not busy:
                try:
                    busy = bool(comfy.queue())
                except ApiError:
                    busy = False
            if not busy:
                return
            if not told:
                told = True
                on_wait("等待 ComfyUI 的工作完成")
            self._sleep(self.app.tuning["gate_poll_s"], cancelled)

    def _tela_away(self) -> bool:
        """True when the engine holds no memory: stopped, parked or unknown."""
        engine = self.app.engine
        if engine is None:
            return True
        try:
            state = engine.tela() or {}
        except ApiError:
            return True
        return bool(state.get("parked")) or not state.get("running")

    def _free(self, cancelled: Callable[[], bool], on_wait: Wait) -> None:
        comfy, engine, tuning = self.app.comfy, self.app.engine, self.app.tuning
        limit = int(self.app.cfg.gpu_free_mb)
        if comfy is None or not comfy.online:
            return
        gpu = self.gpu()
        ours = self._llm_owns and (gpu is None or gpu["used_mb"] <= self._llm_mark + GROWN_MB)
        if self._tela_away() and (ours or (gpu is not None and gpu["used_mb"] < limit)):
            self._llm_owns = True
            return
        on_wait("正在清出顯示卡記憶體")
        if engine is not None:
            try:
                ok, message = engine.free()
                if not ok:
                    self.app.log.warn(f"gate: tela did not free its memory: {message}")
            except ApiError as error:
                self.app.log.warn(f"gate: tela free failed: {error.code}")
        try:
            comfy.post("/free", {"unload_models": True, "free_memory": True})
        except ApiError as error:
            self.app.log.warn(f"gate: /free failed: {error.code}")
        end = time.monotonic() + tuning["gate_free_s"]
        last, steady = -1, 0
        while True:
            self._gpu_time = 0.0                        # a fresh reading every time
            gpu = self.gpu()
            if self._tela_away():
                if gpu is None or gpu["used_mb"] < limit:
                    break
                # A local LLM keeps its own model in memory, so the limit may never be reached.
                steady = steady + 1 if last >= 0 and abs(gpu["used_mb"] - last) <= STEADY_MB else 0
                last = gpu["used_mb"]
                if steady >= STEADY_READS:
                    self.app.log.info(f"gate: memory stays at {last} MB, the LLM starts")
                    break
            if time.monotonic() >= end:
                self.app.log.warn("gate: the card was not freed in time, the LLM starts anyway")
                break
            self._sleep(tuning["gate_poll_s"], cancelled)
        self._llm_owns = True


def _find_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for base, tail in (("SystemRoot", "System32\\nvidia-smi.exe"),
                       ("ProgramFiles", "NVIDIA Corporation\\NVSMI\\nvidia-smi.exe")):
        path = os.path.join(os.environ.get(base, ""), tail)
        if os.environ.get(base) and os.path.isfile(path):
            return path
    return None


def create(app: Any) -> Gate:
    return Gate(app)
