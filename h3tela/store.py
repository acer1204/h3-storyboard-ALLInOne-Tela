"""Files below the data folder: atomic JSON, single instance lock, temporary files."""
from __future__ import annotations

import contextlib
import errno
import json
import os
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO, Callable

from .errors import ApiError
from .security import inside, is_reparse

__all__ = ["Store", "atomic_write", "dumps", "ensure_space", "is_reparse", "remove_tree", "retry"]

TRIES = 10
WAIT_S = 0.05


def dumps(obj: Any) -> bytes:
    """Compact UTF-8 JSON. NaN is refused, because no browser can read it."""
    try:
        return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError:                  # half of a surrogate pair in a user text
        return json.dumps(obj, allow_nan=False, separators=(",", ":")).encode("ascii")


def retry(fn: Callable[[], Any]) -> Any:
    """Windows refuses to replace or open a file for a moment while somebody else uses it."""
    for attempt in range(TRIES):
        try:
            return fn()
        except PermissionError:
            if attempt == TRIES - 1:
                raise
            time.sleep(WAIT_S)


def _disk_full(folder: Path, need: int) -> ApiError:
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        free = 0
    return ApiError(507, "disk_full",
                    f"磁碟空間不足：需要 {need / 2**30:.1f} GB，剩下 {free / 2**30:.1f} GB",
                    {"need": int(need), "free": int(free)})


def atomic_write(path: Path, data: bytes, suffix: str = ".tmp", guard: Any = None) -> None:
    """Either the old or the new content is on disk, also after a crash. `guard` is held for the replace only."""
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(6)}{suffix}")
    try:
        with open(tmp, "xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        with guard if guard is not None else contextlib.nullcontext():
            retry(lambda: os.replace(tmp, path))
    except BaseException as error:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            raise _disk_full(path.parent, len(data)) from error
        raise


def ensure_space(app: Any, folder: Path, size: int) -> None:
    """ApiError 507 unless `min_free_gb` is left after writing `size` bytes to the disk of `folder`."""
    probe = Path(folder)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    need = int(size) + int(app.cfg.min_free_gb * 2**30)
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return
    if free < need:
        raise _disk_full(probe, need)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        try:
            os.chmod(path, 0o666)               # Windows does not delete read-only files
        except OSError:
            pass
        retry(lambda: path.unlink(missing_ok=True))


def remove_tree(path: Path) -> None:
    """Deletes a file or folder. A junction or symlink is unlinked, never followed."""
    if is_reparse(path):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
        return
    if path.is_dir():
        for entry in list(os.scandir(path)):
            remove_tree(Path(entry.path))
        retry(lambda: os.rmdir(path))
    else:
        _unlink(path)


class Store:
    """All data of one instance. `root/lock` is held until `close`."""

    def __init__(self, root: Path, log: Any):
        self.root = Path(os.path.abspath(root))
        self.log = log
        self.corrupt: list[str] = []            # names renamed before somebody listened
        self.on_corrupt: Callable[[str], None] | None = None
        self._locks: dict[str, threading.RLock] = {}
        self._guard = threading.Lock()
        self._io = threading.Lock()             # Windows cannot replace a file while we read it
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self._lock_file: BinaryIO | None = open(self.root / "lock", "a+b")
        except OSError as error:
            sys.stderr.write(f"無法使用資料夾 {self.root}：{error.strerror or error}\n")
            raise SystemExit(1) from None
        if not self._acquire():
            self._lock_file.close()
            self._lock_file = None
            sys.stderr.write("資料夾已被另一個 H3 Storyboard Tela 使用（它可能已經在執行）。"
                             "請先關掉它，或用 --data 指定別的資料夾。\n")
            raise SystemExit(1)
        log.open(self.root / "log")
        self._clean()

    # -- instance lock

    def _acquire(self) -> bool:
        assert self._lock_file is not None
        try:
            if os.name == "nt":
                import msvcrt

                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def close(self) -> None:
        """Releases the lock and closes the log file."""
        file, self._lock_file = self._lock_file, None
        if file is not None:
            try:
                if os.name == "nt":
                    import msvcrt

                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            file.close()
        self.log.close()

    def _clean(self) -> None:
        """Leftovers of a killed process: everything in tmp/ and half-written JSON files."""
        folder = self.root / "tmp"
        try:
            if is_reparse(folder):
                remove_tree(folder)
            folder.mkdir(exist_ok=True)
            for entry in list(os.scandir(folder)):
                try:
                    remove_tree(Path(entry.path))
                except OSError:
                    self.log.warn(f"tmp: cannot remove {entry.name}")
            folders = [self.root] + [Path(e.path) for e in os.scandir(self.root)
                                     if e.is_dir(follow_symlinks=False) and not is_reparse(Path(e.path))]
            for sub in folders:
                for entry in list(os.scandir(sub)):
                    if entry.name.endswith(".tmp") and ".json." in entry.name and entry.is_file(follow_symlinks=False):
                        os.unlink(entry.path)
        except OSError:
            self.log.exception("cleaning the data folder failed")

    # -- files

    def path(self, *parts: str) -> Path:
        """A path below root; its parent folders exist afterwards."""
        path = inside(self.root, "/".join(str(p) for p in parts))
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def read_json(self, rel: str, default: Any = None) -> Any:
        """`default` when the file is missing or was corrupt (it is renamed then, never overwritten)."""
        path = inside(self.root, rel)
        try:
            with self._io:
                raw = retry(path.read_bytes)
        except (FileNotFoundError, NotADirectoryError):
            return default
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            pass
        target = path.with_name(f"{path.name}.corrupt-{int(time.time() * 1000)}")
        retry(lambda: os.replace(path, target))
        self.log.error(f"corrupt file renamed: {rel}")
        if self.on_corrupt is not None:
            self.on_corrupt(rel)
        else:
            self.corrupt.append(rel)
        return default

    def write_json(self, rel: str, obj: Any) -> None:
        atomic_write(self.path(rel), dumps(obj), guard=self._io)

    def remove(self, rel: str) -> None:
        path = inside(self.root, rel)
        retry(lambda: path.unlink(missing_ok=True))

    def ids(self, folder: str) -> list[str]:
        """Names without .json of the documents in a folder, except the index."""
        path = inside(self.root, folder)
        try:
            names = [e.name for e in os.scandir(path) if e.is_file(follow_symlinks=False)]
        except (FileNotFoundError, NotADirectoryError):
            return []
        return sorted(n[:-5] for n in names if n.endswith(".json") and n != "index.json")

    def tmp(self, suffix: str = "") -> Path:
        """An unused name in tmp/; the file does not exist yet."""
        return self.path("tmp", secrets.token_hex(12) + suffix)

    def lock(self, name: str) -> threading.RLock:
        with self._guard:
            return self._locks.setdefault(name, threading.RLock())
