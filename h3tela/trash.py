"""Our own trash: files moved out of their place together with the records that belong to them."""
from __future__ import annotations

import filecmp
import os
import re
import secrets
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from .errors import ApiError
from .store import ensure_space, is_reparse, remove_tree, retry

_ID = re.compile(r"^[0-9a-f]{16}$")


def move(app: Any, src: Path, dst: Path) -> None:
    """Moves a file without replacing one; across disks it is copied to a side name first."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        raise FileExistsError(str(dst))
    if os.stat(src).st_dev == os.stat(dst.parent).st_dev:
        retry(lambda: os.rename(src, dst))
        return
    ensure_space(app, dst.parent, src.stat().st_size)
    part = dst.with_name(f"{dst.name}.{secrets.token_hex(4)}.part")
    try:
        shutil.copy2(src, part)
        os.rename(part, dst)
    finally:
        part.unlink(missing_ok=True)
    try:
        retry(lambda: src.unlink())
    except OSError:
        dst.unlink(missing_ok=True)                    # the original is in use: nothing was moved
        raise


class Trash:
    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.RLock()
        self._busy: set[str] = set()                    # entries somebody works on; files are moved without the lock
        self._handlers: dict[str, Callable[[dict], None]] = {}

    @contextmanager
    def _claim(self, tid: str) -> Iterator[None]:
        with self._lock:
            if tid in self._busy:
                raise ApiError(409, "busy", "這個回收區項目正在處理中")
            self._busy.add(tid)
        try:
            yield
        finally:
            with self._lock:
                self._busy.discard(tid)

    def on_restore(self, kind: str, fn: Callable[[dict], None]) -> None:
        """`fn(docs)` puts the records of an entry back after its files are in place; an exception undoes the restore."""
        self._handlers[kind] = fn

    # -- into the trash

    def put(self, kind: str, title: str, files: list[Path], docs: dict[str, Any] | None = None) -> str:
        """Moves the files (missing ones are skipped) and keeps `docs`. All or nothing; returns the id."""
        rows, seen = [], set()
        for path in files:
            path = Path(os.path.abspath(path))
            key = os.path.normcase(path)
            if key in seen or not path.is_file():
                continue
            seen.add(key)
            rows.append({"name": f"{len(rows) + 1:04d}{path.suffix.lower()}", "from": str(path), "bytes": path.stat().st_size})
        tid = secrets.token_hex(8)
        manifest = {"id": tid, "kind": kind, "title": title[:200], "ts": int(time.time() * 1000),
                    "files": rows, "docs": docs or {}}
        with self._claim(tid):
            # written first: after a crash in the middle every file is either still at its place or named here
            self.app.store.write_json(f"trash/{tid}/manifest.json", manifest)
            folder = self._folder(tid)
            moved: list[dict] = []
            try:
                for row in rows:
                    move(self.app, Path(row["from"]), folder / row["name"])
                    moved.append(row)
            except (OSError, ApiError) as error:
                stuck = self._back(folder, moved)
                if not stuck:
                    self._drop(folder)
                if isinstance(error, ApiError):
                    raise
                self.app.log.warn(f"trash: moving failed: {error}")
                raise ApiError(409, "busy", "檔案正在使用中（可能正在播放或被別的程式開啟），沒有刪除，請稍後再試") from error
        self.app.bus.publish("trash", {}, "trash")
        return tid

    def _back(self, folder: Path, rows: list[dict]) -> bool:
        """Undoes moves into the trash; True when something could not be moved back."""
        stuck = False
        for row in rows:
            try:
                move(self.app, folder / row["name"], Path(row["from"]))
            except (OSError, ApiError):
                stuck = True
                self.app.log.error(f"trash: {row['name']} could not be moved back")
        return stuck

    # -- list

    def _folder(self, tid: str) -> Path:
        if not isinstance(tid, str) or not _ID.match(tid):
            raise ApiError(404, "not_found", "回收區沒有這個項目")
        return self.app.store.path("trash", tid)

    def _ids(self) -> list[str]:
        root = self.app.store.path("trash")
        try:
            return [e.name for e in os.scandir(root) if _ID.match(e.name) and e.is_dir() and not is_reparse(Path(e.path))]
        except OSError:
            return []

    def _manifest(self, tid: str) -> dict:
        self._folder(tid)
        data = self.app.store.read_json(f"trash/{tid}/manifest.json")
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            raise ApiError(404, "not_found", "回收區沒有這個項目，或它的紀錄已損壞")
        return data

    def list(self) -> list[dict]:
        """Rows of GET /api/trash, newest first."""
        rows = []
        for tid in self._ids():
            if tid in self._busy:
                continue
            try:
                m = self._manifest(tid)
                rows.append({"id": tid, "kind": str(m.get("kind", "")), "title": str(m.get("title", "")), "ts": int(m.get("ts", 0)),
                             "files": len(m["files"]), "bytes": sum(int(f.get("bytes", 0)) for f in m["files"])})
            except (ApiError, OSError, TypeError, ValueError, AttributeError):
                rows.append({"id": tid, "kind": "", "title": "紀錄已損壞的項目", "ts": 0, "files": 0, "bytes": 0})
        rows.sort(key=lambda r: r["ts"], reverse=True)
        return rows

    # -- back

    def _allowed(self, path: Path) -> bool:
        """Restores only into our data folder and the ComfyUI output folder."""
        real = os.path.normcase(os.path.realpath(path.parent))
        for root in (self.app.store.root, self.app.cfg.media_root):
            if root is None:
                continue
            base = os.path.normcase(os.path.realpath(root))
            try:
                if os.path.commonpath([real, base]) == base:
                    return True
            except ValueError:
                pass
        return False

    def restore(self, tid: str) -> None:
        """Files first, then the records; every failure leaves the entry complete in the trash."""
        with self._claim(tid):
            folder, m = self._folder(tid), self._manifest(tid)
            todo: list[tuple[Path, Path]] = []
            for row in m["files"]:
                here, home = folder / Path(str(row["name"])).name, Path(str(row["from"]))
                if not self._allowed(home):
                    raise ApiError(409, "wrong_state", "原本的資料夾已不在目前的設定裡，無法還原")
                if home.exists():
                    if not here.is_file():
                        continue                                          # never left its place
                    if home.is_file() and filecmp.cmp(here, home, shallow=False):
                        continue                                          # the copy goes with the entry
                    raise ApiError(409, "exists", f"原位置已經有另一個「{home.name}」，請先把它改名或移走")
                if not here.is_file():
                    raise ApiError(404, "file_gone", f"回收區裡的「{home.name}」已不在")
                todo.append((here, home))
            moved: list[tuple[Path, Path]] = []
            try:
                for here, home in todo:
                    move(self.app, here, home)
                    moved.append((here, home))
                fn = self._handlers.get(str(m.get("kind", "")))
                if fn is not None:
                    fn(m.get("docs") or {})
            except Exception as error:
                for here, home in moved:
                    try:
                        move(self.app, home, here)
                    except (OSError, ApiError):
                        self.app.log.error(f"trash: {here.name} could not go back into the trash")
                if isinstance(error, ApiError):
                    raise
                self.app.log.exception("trash: restore failed")
                raise ApiError(500, "internal", "還原失敗，項目仍在回收區") from error
            try:
                self._drop(folder)
            except OSError:                                               # everything is back; the entry stays listed
                self.app.log.warn("trash: an entry is restored, but its folder is in use")
        self.app.bus.publish("trash", {}, "trash")
        self.app.bus.publish("media", {}, "media")

    # -- for good

    def _drop(self, folder: Path) -> None:
        """The manifest goes last, so an interrupted delete still shows what is left."""
        for entry in list(os.scandir(folder)):
            if entry.name != "manifest.json":
                remove_tree(Path(entry.path))
        remove_tree(folder)

    def empty(self, ids: list[str] | None) -> int:
        """Deletes entries for good, None = all; returns the bytes."""
        total = 0
        for tid in self._ids() if ids is None else ids:
            folder = self._folder(tid)
            with self._claim(tid):
                if not folder.is_dir():
                    continue
                total += sum(e.stat().st_size for e in os.scandir(folder) if e.name != "manifest.json"
                             and e.is_file(follow_symlinks=False))
                try:
                    self._drop(folder)
                except OSError as error:
                    raise ApiError(409, "busy", "回收區有檔案正在使用中，沒有全部清掉，請稍後再試") from error
        self.app.bus.publish("trash", {}, "trash")
        return total


def create(app: Any) -> Trash:
    return Trash(app)
