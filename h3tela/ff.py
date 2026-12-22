"""Finding and running ffmpeg/ffprobe.

Every input is (derived from) something a client may have uploaded, so each one is opened with a protocol and a
demuxer allow-list: a playlist or script renamed to .mp4 must not make ffmpeg read other files or fetch addresses.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .errors import ApiError, Cancelled

IMAGE_EXT = {"png", "jpg", "jpeg", "webp", "bmp"}
VIDEO_EXT = {"mp4", "mov", "mkv", "webm", "m4v", "avi"}
AUDIO_EXT = {"wav", "mp3", "flac", "m4a", "ogg", "aac"}

_IMAGE_FORMATS = "png_pipe,jpeg_pipe,webp_pipe,bmp_pipe"
_MEDIA_FORMATS = "mov,matroska,avi,mpegts,wav,mp3,flac,ogg,aac"

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOW = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)     # leaves the CPU to ComfyUI and the desktop
_TAIL = 8000


def kind_of(name: str | Path) -> str:
    """image, video, audio or "" by extension; gif is a picture that only the library and thumbnails know."""
    ext = Path(str(name)).suffix.lower().lstrip(".")
    if ext in IMAGE_EXT or ext == "gif":
        return "image"
    return "video" if ext in VIDEO_EXT else "audio" if ext in AUDIO_EXT else ""


def source(path: Path) -> tuple[list[str], Path | None]:
    """Input arguments up to and including `-i`, and the file to use as standard input.

    Pictures go through a pipe: the image2 demuxer would read `%03d` in a file name as a number pattern and trust
    the extension, while the pipe demuxers look at the content.
    """
    if kind_of(path) == "image":
        formats = _IMAGE_FORMATS + (",gif,gif_pipe" if path.suffix.lower() == ".gif" else "")
        return ["-protocol_whitelist", "pipe", "-format_whitelist", formats, "-i", "pipe:0"], path
    return ["-protocol_whitelist", "file", "-format_whitelist", _MEDIA_FORMATS, "-i", str(path)], None


def _exe(name: str) -> str:
    return name + (".exe" if os.name == "nt" else "")


def _pair(folder: Path) -> tuple[str, str] | None:
    ffmpeg, ffprobe = folder / _exe("ffmpeg"), folder / _exe("ffprobe")
    return (str(ffmpeg), str(ffprobe)) if ffmpeg.is_file() and ffprobe.is_file() else None


def _on_path(name: str) -> str:
    """Absolute PATH entries only: shutil.which on Windows also takes a program from the current folder."""
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        if folder and os.path.isabs(folder) and (Path(folder) / _exe(name)).is_file():
            return str(Path(folder) / _exe(name))
    return ""


def tools(app: Any) -> tuple[str, str]:
    """(ffmpeg, ffprobe): the configured one, then PATH, then the Tela Studio folder of the running engine."""
    set_to = getattr(app.cfg, "ffmpeg", None)
    if set_to:
        path = Path(set_to)
        for folder in ((path, path / "bin") if path.is_dir() else (path.parent,)):
            found = _pair(folder)
            if found:
                return found
    ffmpeg, ffprobe = _on_path("ffmpeg"), _on_path("ffprobe")
    if ffmpeg and ffprobe:
        return ffmpeg, ffprobe
    engine = getattr(app, "engine", None)
    exe = engine.exe() if engine is not None else None
    if exe:
        for folder in (Path(exe).parent, Path(exe).parent.parent):
            found = _pair(folder / "ffmpeg")
            if found:
                return found
    raise ApiError(503, "ffmpeg_missing", "找不到 ffmpeg 和 ffprobe。請安裝 ffmpeg 並加入 PATH，或到「系統設定 → 連線與伺服器」填寫 ffmpeg 位置")


class Proc:
    """A child process that a watchdog ends on cancel or timeout, with its error output collected.

    `stdin` is None, a Path (used as standard input) or "pipe" (the caller writes to `.stdin`).
    """

    def __init__(self, args: list[str], *, stdin: Path | str | None = None, timeout: float,
                 cancelled: Callable[[], bool] | None = None, cwd: str | None = None):
        self.timeout = timeout
        self.timed_out = False
        self.was_cancelled = False
        self._cancelled = cancelled
        self._deadline = time.monotonic() + timeout
        self._err = bytearray()
        handle = open(stdin, "rb") if isinstance(stdin, Path) else None
        try:
            self.p = subprocess.Popen(
                args, stdin=handle or (subprocess.PIPE if stdin == "pipe" else subprocess.DEVNULL),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, creationflags=NO_WINDOW | _LOW)
        finally:
            if handle:
                handle.close()
        self.stdin, self.stdout = self.p.stdin, self.p.stdout
        self._reader = threading.Thread(target=self._drain, name="ff-err", daemon=True)
        self._reader.start()
        self._ended = threading.Event()
        self._watch = threading.Thread(target=self._guard, name="ff-watch", daemon=True)
        self._watch.start()

    def _drain(self) -> None:
        try:
            while chunk := self.p.stderr.read1(65536):       # type: ignore[union-attr]
                self._err += chunk
                del self._err[:-_TAIL]
        except (OSError, ValueError):
            pass

    def _guard(self) -> None:
        while not self._ended.wait(0.1):
            if self._cancelled is not None and self._cancelled():
                self.was_cancelled = True
            elif time.monotonic() > self._deadline:
                self.timed_out = True
            else:
                continue
            self.kill()
            return

    def alive(self) -> None:
        """Restarts the timeout; for long work that is limited by silence, not by total time."""
        self._deadline = time.monotonic() + self.timeout

    def kill(self) -> None:
        try:
            self.p.kill()
        except OSError:
            pass

    def error_text(self) -> str:
        self._reader.join(2)
        return bytes(self._err).decode("utf-8", "replace").strip()

    def close(self) -> int:
        """Waits for the end and releases everything; the exit code."""
        try:
            if self.stdin and not self.stdin.closed:
                self.stdin.close()
        except OSError:
            pass
        code = self.p.wait()
        self._ended.set()
        self._watch.join(2)
        self._reader.join(2)
        for stream in (self.p.stdout, self.p.stderr):
            try:
                stream.close()                                  # type: ignore[union-attr]
            except OSError:
                pass
        return code

    def check(self, code: int) -> None:
        """Raises for a bad end."""
        if self.was_cancelled:
            raise Cancelled()
        if self.timed_out:
            raise ApiError(504, "ffmpeg_timeout", "ffmpeg 處理太久沒有回應，已停止")
        if code != 0:
            raise failed(self.error_text())

    def __enter__(self) -> "Proc":
        return self

    def __exit__(self, kind: Any, value: Any, trace: Any) -> None:
        if not self._ended.is_set():
            self.kill()
            self.close()


_BROKEN = ("invalid data found", "moov atom not found", "not on whitelist", "not whitelisted", "error reading header", "end of file")


def failed(stderr: str) -> ApiError:
    """A readable error from the last line of ffmpeg's output."""
    lines = [re.sub(r"^(\[[^\]]* @ [0-9a-fx]+\]\s*)+", "", line.strip()) for line in stderr.splitlines() if line.strip()]
    if not lines or any(word in line.lower() for line in lines[-4:] for word in _BROKEN):
        return ApiError(415, "unreadable", "讀不了這個檔案，可能已損壞，或內容與副檔名不符")
    if any("no space left" in line.lower() for line in lines):
        return ApiError(507, "disk_full", "磁碟空間不足，檔案沒有寫完", {})
    return ApiError(415, "unreadable", f"ffmpeg 無法處理這個檔案：{_no_paths(lines[-1])[:300]}")


def _no_paths(text: str) -> str:
    try:
        from .security import public
        return public(text)
    except ImportError:
        return "檔案可能已損壞"


def ffmpeg(app: Any, args: list[str], *, stdin: Path | str | None = None, timeout: float,
           cancelled: Callable[[], bool] | None = None) -> Proc:
    """Starts ffmpeg with `args`; for callers that read or write a stream."""
    quiet = ["-hide_banner", "-v", "error"] + ([] if stdin else ["-nostdin"])
    return Proc([tools(app)[0], *quiet, *args], stdin=stdin, timeout=timeout, cancelled=cancelled)


def run(app: Any, args: list[str], *, stdin: bytes | Path | None = None, timeout: float,
        cancelled: Callable[[], bool] | None = None, tool: str = "ffmpeg") -> bytes:
    """Runs ffmpeg (or `tool="ffprobe"`) with `args` and returns its standard output.

    `args` do not contain the program. `stdin` = bytes, or a file that becomes the standard input.
    """
    if tool == "ffprobe":
        full = [tools(app)[1], "-v", "error", *args]
    else:
        full = [tools(app)[0], "-hide_banner", "-v", "error", *([] if stdin is not None else ["-nostdin"]), *args]
    data = stdin if isinstance(stdin, (bytes, bytearray, memoryview)) else None
    with Proc(full, stdin="pipe" if data is not None else stdin, timeout=timeout, cancelled=cancelled) as proc:
        writer = None
        if data is not None:
            writer = threading.Thread(target=_feed, args=(proc, data), name="ff-in", daemon=True)
            writer.start()
        out = proc.stdout.read()
        if writer:
            writer.join(5)
        proc.check(proc.close())
        return out


def _feed(proc: Proc, data: Any) -> None:
    try:
        proc.stdin.write(data)
        proc.stdin.close()
    except (OSError, ValueError):
        pass
