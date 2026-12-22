"""Uploaded and derived source files, stored once by content (sha256)."""
from __future__ import annotations

import copy
import hashlib
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import ff, video
from .errors import ApiError, bad_request
from .store import ensure_space, is_reparse, retry

CHUNK = 1 << 20
NAMES = 10                                     # original names remembered per file
TYPES = ff.IMAGE_EXT | ff.VIDEO_EXT | ff.AUDIO_EXT
_ID = re.compile(r"^[0-9a-f]{64}$")
_LIST = "png、jpg、webp、bmp、mp4、mov、mkv、webm、m4v、avi、wav、mp3、flac、m4a、ogg、aac"


def clean_name(name: str, default: str = "file") -> str:
    """The last part of an original name without control characters."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(name or "")).replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name[-200:] or default


def picture_type(head: bytes) -> str:
    """Real type of a picture by its first bytes: an extension the user typed may be wrong."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return "bmp" if head.startswith(b"BM") else ""


def _apple(head: bytes) -> str:
    if head[4:8] != b"ftyp":
        return ""
    if head[8:12] in (b"heic", b"heix", b"mif1", b"hevc", b"msf1"):
        return "HEIC"
    return "AVIF" if head[8:12] in (b"avif", b"avis") else ""


def _heic(name: str) -> str:
    return f"這是 {name} 格式的圖片，不支援。請先轉成 JPG 或 PNG（iPhone 可在「設定 → 相機 → 格式」改成「最相容」）"


class Assets:
    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.RLock()
        self._rows: dict[str, dict] | None = None
        self._last = 0

    # -- index

    def start(self) -> None:
        if self.app.trash is not None:
            self.app.trash.on_restore("asset", self.restored)
        self._load()

    def _load(self) -> dict[str, dict]:
        """Rows by id. Files without a row are adopted, rows without a file are dropped."""
        with self._lock:
            if self._rows is not None:
                return self._rows
            data = self.app.store.read_json("assets/index.json", {})
            rows = {k: v for k, v in (data.items() if isinstance(data, dict) else ())
                    if _ID.match(k) and isinstance(v, dict) and isinstance(v.get("file"), dict)}
            found = self._scan()
            changed = len(rows) != len(data or {})
            for aid in [a for a in rows if a not in found]:
                del rows[aid]
                changed = True
            for aid, (name, stat) in found.items():
                if aid not in rows:
                    ms = int(stat.st_mtime * 1000)
                    rows[aid] = self._row(aid, name.rsplit(".", 1)[1], None, f"{aid[:8]}.{name.rsplit('.', 1)[1]}", ms)
                    changed = True
            self._rows = rows
            self._last = max([int(r.get("used") or 0) for r in rows.values()], default=0)
            if changed:
                self._save()
            return rows

    def _scan(self) -> dict[str, tuple[str, os.stat_result]]:
        root = self.app.store.path("assets", "index.json").parent
        out = {}
        for folder in os.scandir(root):
            if not re.fullmatch(r"[0-9a-f]{2}", folder.name) or is_reparse(Path(folder.path)) or not folder.is_dir():
                continue
            for entry in os.scandir(folder.path):
                aid, _, ext = entry.name.partition(".")
                if _ID.match(aid) and aid[:2] == folder.name and ext in TYPES and entry.is_file(follow_symlinks=False):
                    out[aid] = (entry.name, entry.stat())
        return out

    def _save(self) -> None:
        self.app.store.write_json("assets/index.json", self._rows)

    @staticmethod
    def _row(aid: str, ext: str, info: dict | None, name: str, ms: int) -> dict:
        return {"id": aid, "file": {"src": "asset", "path": f"{aid}.{ext}"}, "info": info, "names": [name],
                "created": ms, "used": ms}

    def _now(self) -> int:
        """Milliseconds, never the same twice: `used` is the position in the paged list."""
        self._last = max(self._last + 1, int(time.time() * 1000))
        return self._last

    def _file(self, row: dict) -> Path:
        name = row["file"]["path"]
        return self.app.store.path("assets", name[:2], name)

    # -- interface

    def get(self, asset_id: str) -> dict:
        """The Asset; 404 when unknown."""
        row = self._load().get(asset_id) if isinstance(asset_id, str) else None
        if row is None:
            raise ApiError(404, "file_gone", "素材庫裡沒有這個檔案，可能已刪除")
        if row["info"] is None:                               # adopted after a lost index
            info = video.probe(self.app, self._file(row))
            with self._lock:
                row["info"] = info
                self._save()
        with self._lock:
            return copy.deepcopy(row)

    def path(self, asset_id: str) -> Path:
        """The file of an asset; `file_gone` when it is not there."""
        row = self._load().get(asset_id) if isinstance(asset_id, str) else None
        path = self._file(row) if row else None
        if path is None or not path.is_file():
            raise ApiError(404, "file_gone", "素材檔案已不在")
        return path

    def touch(self, asset_id: str) -> None:
        """Marks an asset as used now."""
        with self._lock:
            row = self._load().get(asset_id)
            if row:
                row["used"] = self._now()
                self._save()

    def add_stream(self, read: Callable[[int], bytes], length: int, name: str) -> tuple[dict, bool]:
        """Stores an upload in pieces of 1 MiB. Returns (Asset, new)."""
        name = clean_name(name)
        ext = self._ext(name)
        limit = int(self.app.cfg.max_upload_mb) << 20
        if length > limit:
            raise ApiError(413, "too_large", f"檔案 {length / 2**20:.0f} MB，超過上限 {self.app.cfg.max_upload_mb} MB")
        if length <= 0:
            raise bad_request("檔案是空的")
        ensure_space(self.app, self.app.store.root, length)
        tmp = self.app.store.tmp("." + ext)
        try:
            digest, size = hashlib.sha256(), 0
            with open(tmp, "xb") as out:
                while size < length:
                    data = read(min(CHUNK, length - size))
                    if not data:
                        raise bad_request("上傳中斷，請再試一次")
                    digest.update(data)
                    out.write(data)
                    size += len(data)
            return self._store(tmp, digest.hexdigest(), ext, name)
        finally:
            _discard(tmp)

    def add_file(self, path: Path, name: str, *, move: bool = False) -> dict:
        """Stores a copy of a file, or the file itself with `move`."""
        path = Path(path)
        ext = self._ext(path.name)
        ensure_space(self.app, self.app.store.root, path.stat().st_size)
        tmp = self.app.store.tmp("." + ext)
        try:
            digest = hashlib.sha256()
            with open(path, "rb") as src, open(tmp, "xb") as out:
                while data := src.read(CHUNK):
                    digest.update(data)
                    out.write(data)
            row, _ = self._store(tmp, digest.hexdigest(), ext, clean_name(name or path.name))
        finally:
            _discard(tmp)
        if move:
            _discard(path)
        return row

    def add_bytes(self, data: bytes, ext: str, name: str) -> dict:
        ext = ext.lower().lstrip(".")
        self._ext("x." + ext)
        tmp = self.app.store.tmp("." + ext)
        try:
            tmp.write_bytes(data)
            return self._store(tmp, hashlib.sha256(data).hexdigest(), ext, clean_name(name))[0]
        finally:
            _discard(tmp)

    # -- storing

    @staticmethod
    def _ext(name: str) -> str:
        ext = Path(name).suffix.lower().lstrip(".")
        if ext in ("heic", "heif", "avif"):
            raise ApiError(415, "unreadable", _heic("AVIF" if ext == "avif" else "HEIC"))
        if ext not in TYPES:
            raise ApiError(415, "media_type", f"不支援這種檔案{f'（.{ext[:12]}）' if ext else ''}。可用：{_LIST}")
        return "jpg" if ext == "jpeg" else ext

    def _known(self, aid: str, name: str) -> dict | None:
        with self._lock:
            row = self._load().get(aid)
            if row is None or not self._file(row).is_file():
                return None
            if name not in row["names"]:
                row["names"] = row["names"][:1] + (row["names"][1:] + [name])[1 - NAMES:]
            row["used"] = self._now()
            self._save()
        out = self.get(aid)
        self.app.bus.publish("asset", out, aid)
        return out

    def _store(self, tmp: Path, aid: str, ext: str, name: str) -> tuple[dict, bool]:
        """Checks the finished temporary file and moves it to its place."""
        known = self._known(aid, name)
        if known:
            return known, False
        if ext in ff.IMAGE_EXT:
            with open(tmp, "rb") as file:
                head = file.read(16)
            real = picture_type(head)
            if not real:
                apple = _apple(head)
                raise ApiError(415, "unreadable", _heic(apple) if apple else "讀不了這張圖片，檔案可能已損壞，或內容不是圖片")
            if real != ext:
                ext, wrong = real, tmp
                tmp = tmp.with_suffix("." + real)
                os.replace(wrong, tmp)
        elif ext in ff.VIDEO_EXT:                             # `aid` stays the hash of the uploaded file
            flat = self.app.store.tmp(".mp4")
            try:
                if video.upright(self.app, tmp, flat):
                    _discard(tmp)
                    tmp, ext = flat, "mp4"
            except BaseException:
                _discard(flat)
                raise
        try:
            info = video.probe(self.app, tmp)
            if info["kind"] != "audio":
                video.frame(self.app, tmp, 0, 64)                    # a header alone does not prove a readable picture
            target = self.app.store.path("assets", aid[:2], f"{aid}.{ext}")
            retry(lambda: os.replace(tmp, target))
        finally:
            _discard(tmp)
        with self._lock:
            rows = self._load()
            row = rows.get(aid)
            new = row is None or row["info"] is None or row["file"]["path"] != target.name or name in row["names"]
            if new:
                rows[aid] = self._row(aid, ext, info, name, self._now())
            else:                                                       # the same upload finished twice at once
                row["names"] = row["names"][:1] + (row["names"][1:] + [name])[1 - NAMES:]
            self._save()
            out = copy.deepcopy(rows[aid])
        self.app.bus.publish("asset", out, aid)
        return out, new

    # -- library

    def uses(self, asset_id: str) -> dict:
        """Who uses a file: `{jobs: [JobRow], items: int, drafts: [ws]}`."""
        app, rows = self.app, []
        for job_id in app.jobs.uses(asset_id) if app.jobs else ():
            try:
                rows.append(app.jobs.row(job_id))
            except ApiError:
                pass
        return {"jobs": rows, "items": app.items.uses(asset_id) if app.items else 0,
                "drafts": app.drafts.uses(asset_id) if app.drafts else []}

    def _count(self, asset_id: str) -> int:
        app = self.app
        return (len(app.jobs.uses(asset_id)) if app.jobs else 0) + (app.items.uses(asset_id) if app.items else 0) \
            + (len(app.drafts.uses(asset_id)) if app.drafts else 0)

    def page(self, kind: str, q: str, before: int | None, limit: int) -> dict:
        """Rows by last use, newest first. `before` = `used` of the last row of the page before."""
        words = q.lower().split()
        with self._lock:
            hits = [(r["used"], r["id"]) for r in self._load().values()
                    if (not kind or ff.kind_of(r["file"]["path"]) == kind)
                    and (before is None or r["used"] < before)
                    and all(any(w in n.lower() for n in r["names"]) for w in words)]
        hits.sort(reverse=True)
        out = []
        for _, aid in hits[:limit]:
            try:
                row = self.get(aid)
            except ApiError:                                          # gone or broken meanwhile
                continue
            row["uses"] = self._count(aid)
            out.append(row)
        return {"assets": out, "more": len(hits) > limit}

    def delete(self, ids: list[str], with_history: bool) -> list[str]:
        """Moves files to the trash, one entry each. Cards that show them get `gone`."""
        app = self.app
        rows = [self._load()[i] for i in dict.fromkeys(ids) if i in self._load()]
        busy = [r["id"] for r in rows if app.jobs and app.jobs.active_uses(r["id"])]
        if busy:
            raise ApiError(409, "busy", "有任務正在使用這個素材，請等它完成或先取消", {"ids": busy})
        out: list[str] = []
        if with_history and app.jobs:
            jobs = sorted({j for r in rows for j in app.jobs.uses(r["id"])})
            if jobs:
                out += app.jobs.history.delete(jobs, False)
        for row in rows:
            out.append(app.trash.put("asset", row["names"][0], [self._file(row)], {"asset": copy.deepcopy(row)}))
            with self._lock:
                self._load().pop(row["id"], None)
                self._save()
            app.bus.publish("asset", {"id": row["id"], "gone": True}, row["id"])
        return out

    def restored(self, docs: dict) -> None:
        """Called by the trash when the file is back in its place."""
        row = docs.get("asset")
        if not isinstance(row, dict) or not _ID.match(str(row.get("id", ""))):
            raise ApiError(409, "wrong_state", "這個項目的紀錄不完整，無法還原")
        with self._lock:
            self._load().setdefault(row["id"], row)
            self._load()[row["id"]]["used"] = self._now()
            self._save()
        self.app.bus.publish("asset", self.get(row["id"]), row["id"])


def _discard(path: Path) -> None:
    try:
        retry(lambda: path.unlink(missing_ok=True))
    except OSError:
        pass


def create(app: Any) -> Assets:
    return Assets(app)
