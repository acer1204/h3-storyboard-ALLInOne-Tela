"""Non-blocking log. A paused Windows console must never block a request."""
from __future__ import annotations

import collections
import queue
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Iterable, TextIO

from .security import _strip_paths, is_loopback

MAX_BYTES = 5 * 1024 * 1024
KEEP = 3
_URL = re.compile(r"\b([a-z][a-z0-9+.-]{1,9}://)(?:[^\s/@\"'<>]*@)?(\[[0-9a-fA-F:.]+\]|[^\s/:\"'<>?#]+)(:\d+)?", re.I)
_IP = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


class Log:
    """`info/warn/error/exception`; lines wait in memory until `open` names the folder."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue(4000)
        self._early: collections.deque[str] = collections.deque(maxlen=1000)
        self._lock = threading.Lock()
        self._secrets: tuple[str, ...] = ()
        self._dropped = 0
        self._thread: threading.Thread | None = None
        self._folder: Path | None = None

    # -- writing

    def info(self, msg: str) -> None:
        self._put("INFO ", msg)

    def warn(self, msg: str) -> None:
        self._put("WARN ", msg)

    def error(self, msg: str) -> None:
        self._put("ERROR", msg)

    def exception(self, msg: str) -> None:
        """The message plus the traceback of the exception being handled."""
        self._put("ERROR", f"{msg}\n{traceback.format_exc().rstrip()}")

    def hide(self, words: Iterable[str]) -> None:
        """Texts (LLM host, API key) that must never appear in a line."""
        self._secrets = tuple(sorted({w for w in words if w and len(w) > 3}, key=len, reverse=True))

    def clean(self, text: str) -> str:
        for word in self._secrets:
            text = text.replace(word, "<hidden>")

        def url(match: re.Match[str]) -> str:
            if is_loopback(match.group(2)):
                return match.group(1) + match.group(2) + (match.group(3) or "")
            return match.group(1) + "<host>"

        text = _URL.sub(url, text)
        text = _IP.sub(lambda m: m.group(0) if m.group(0) == "0.0.0.0" or is_loopback(m.group(0)) else "<ip>", text)
        text = _MAIL.sub("<mail>", text)
        return "\n".join(_strip_paths(line) for line in text.split("\n"))

    def _put(self, level: str, msg: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} {level} {self.clean(str(msg))}"
        with self._lock:
            if self._thread is None:
                self._early.append(line)
                return
            try:
                self._queue.put_nowait(line)
            except queue.Full:
                self._dropped += 1

    # -- life

    def open(self, folder: Path) -> None:
        """Starts the writer thread; what was logged before is written first."""
        with self._lock:
            if self._thread is not None:
                return
            folder.mkdir(parents=True, exist_ok=True)
            self._folder = folder
            for line in self._early:
                self._queue.put_nowait(line)
            self._early.clear()
            self._thread = threading.Thread(target=self._run, args=(folder,), name="log", daemon=True)
            self._thread.start()

    def close(self) -> None:
        """Writes what is left and releases the file; later lines stay in memory."""
        with self._lock:
            thread, self._thread = self._thread, None
        if thread is not None:
            try:
                self._queue.put(None, timeout=2)
            except queue.Full:
                return
            thread.join(timeout=5)

    def _run(self, folder: Path) -> None:
        path = folder / "server.log"
        file: TextIO | None = None
        while True:
            line = self._queue.get()
            if line is None:
                break
            if self._dropped:
                line += f"\n(log: {self._dropped} lines dropped)"
                self._dropped = 0
            try:
                if file is None or file.tell() > MAX_BYTES:
                    if file is not None:
                        file.close()
                        file = None
                    if path.exists() and path.stat().st_size > MAX_BYTES:
                        self._rotate(path)
                    file = open(path, "a", encoding="utf-8", errors="backslashreplace")
                    file.seek(0, 2)
                file.write(line + "\n")
                file.flush()
            except (OSError, ValueError):
                file = None                     # disk full or folder gone: the console still gets the line
            try:
                if sys.stderr is not None:
                    sys.stderr.write(line + "\n")
                    sys.stderr.flush()
            except (OSError, ValueError):
                pass
        if file is not None:
            file.close()

    @staticmethod
    def _rotate(path: Path) -> None:
        for n in range(KEEP - 1, 0, -1):
            source = path if n == 1 else path.with_name(f"{path.name}.{n - 1}")
            if source.exists():
                try:
                    source.replace(path.with_name(f"{path.name}.{n}"))
                except OSError:
                    pass
