"""File references, Info, thumbnails, film strips, cut lists and the library of ComfyUI's output folder."""
from __future__ import annotations

import copy
import hashlib
import os
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import ff, refmod, video
from .errors import ApiError
from .security import inside
from .store import atomic_write, is_reparse

FOLDER = "H3StoryboardTela"                    # our joins below output
MAX_FILES = 5000
SCAN_S = 15.0                                  # age of a library scan that is still used
FAIL_S = 60.0                                  # a thumbnail that failed is not tried again before
THUMB_WIDTHS = (160, 320, 640)
LONG_S = 150.0                                 # above this, strips read key frames only
BUILD_S = 160.0
SERVED = ff.IMAGE_EXT | ff.VIDEO_EXT | ff.AUDIO_EXT | {"gif"}


class Media:
    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.RLock()
        self._infos: OrderedDict[tuple, dict] = OrderedDict()
        self._building: dict[str, list] = {}               # key -> [lock, users]
        self._slots = threading.BoundedSemaphore(4)        # thumbnails made at the same time
        self._long = threading.BoundedSemaphore(2)         # strips and sprite sheets
        self._failed: dict[str, float] = {}
        self._scan: tuple[float, list[dict], int] | None = None
        self._told = False

    # -- service

    def start(self) -> None:
        refmod.clear_junction(self.app)
        self._drop_parts()
        self.app.bus.subscribe("result", self._on_result)
        self.app.bus.subscribe("media", lambda data: self.forget())
        if self.app.trash is not None:
            self.app.trash.on_restore("media", lambda docs: None)

    def _on_result(self, data: dict) -> None:
        """A render wrote a new file. The event itself is sent by a worker: a subscriber must return at once."""
        with self._lock:
            self._scan = None
            if self._told or self.app.tasks is None:
                return
            self._told = True

        def tell() -> None:
            with self._lock:
                self._told = False
            self.changed()

        self.app.tasks.defer(tell)

    def _drop_parts(self) -> None:
        """Half-written joins of a killed run."""
        root = self.app.cfg.media_root
        for folder in ([root / FOLDER] if root else []) + [self.app.store.path("store", "films")]:
            try:
                if is_reparse(folder) or not folder.is_dir():
                    continue
                for entry in os.scandir(folder):
                    if entry.name.endswith(".part") and entry.is_file(follow_symlinks=False) \
                            and time.time() - entry.stat().st_mtime > 3600:
                        os.unlink(entry.path)
            except OSError:
                self.app.log.warn("media: old .part files could not be removed")

    def changed(self) -> None:
        """The output folder changed."""
        self.forget()
        self.app.bus.publish("media", {}, "media")

    def forget(self) -> None:
        with self._lock:
            self._scan = None

    # -- references

    def resolve(self, ref: dict) -> Path:
        """The file of a FileRef. Only media types; 404 `file_gone` when it is not there."""
        if not isinstance(ref, dict) or not isinstance(ref.get("src"), str) or not isinstance(ref.get("path"), str):
            raise ApiError(400, "bad_field", "檔案參照不正確", {"field": "file"})
        src, rel = ref["src"], ref["path"]
        if src not in ("asset", "output", "store", "cache"):
            raise ApiError(400, "bad_field", "檔案參照不正確", {"field": "file.src"})
        if rel.rsplit(".", 1)[-1].lower() not in SERVED or "." not in rel:
            raise ApiError(404, "not_found", "找不到這個檔案")
        if src == "asset":
            aid, _, ext = rel.partition(".")
            if not re.fullmatch(r"[0-9a-f]{64}\.[a-z0-9]{2,4}", rel):
                raise ApiError(400, "bad_path", "檔案路徑不正確")
            path = inside(self.app.store.root / "assets", f"{aid[:2]}/{aid}.{ext}")
        elif src == "output":
            root = self.app.cfg.media_root
            if root is None:
                raise ApiError(404, "file_gone", "找不到 ComfyUI 的 output 資料夾，請到「系統設定 → 連線與伺服器」填寫")
            path = inside(root, rel)
        else:
            path = inside(self.app.store.root / src, rel)
        if not path.is_file():
            raise ApiError(404, "file_gone", "檔案已不在", {"path": rel})
        return path

    def ref_output(self, filename: str, subfolder: str) -> dict:
        """FileRef of a file ComfyUI reported as `{filename, subfolder}` of type output."""
        sub = str(subfolder or "").replace("\\", "/").strip("/")
        return {"src": "output", "path": f"{sub}/{filename}" if sub else str(filename)}

    def ref_of(self, path: Path) -> dict:
        """FileRef of a file below output, store or cache."""
        path = Path(os.path.abspath(path))
        roots = [("store", self.app.store.root / "store"), ("cache", self.app.store.root / "cache")]
        if self.app.cfg.media_root is not None:
            roots.insert(0, ("output", self.app.cfg.media_root))
        for src, root in roots:
            try:
                return {"src": src, "path": path.relative_to(os.path.abspath(root)).as_posix()}
            except ValueError:
                pass
        raise ApiError(400, "bad_path", "檔案不在可用的資料夾裡")

    def info(self, ref_or_path: dict | Path) -> dict:
        """Info of 4.3, remembered per path, size and time."""
        if isinstance(ref_or_path, dict):
            path = self.resolve(ref_or_path)
            if ref_or_path["src"] == "asset" and self.app.assets is not None:
                try:
                    return self.app.assets.get(ref_or_path["path"].partition(".")[0])["info"]
                except ApiError as error:
                    if error.code != "file_gone":
                        raise
        else:
            path = Path(ref_or_path)
        try:
            stat = path.stat()
        except OSError:
            raise ApiError(404, "file_gone", "檔案已不在") from None
        key = (os.path.normcase(path), stat.st_size, stat.st_mtime_ns)
        with self._lock:
            known = self._infos.get(key)
            if known is not None:
                self._infos.move_to_end(key)
                return copy.deepcopy(known)
        info = video.probe(self.app, path)
        with self._lock:
            self._infos[key] = info
            while len(self._infos) > 4000:
                self._infos.popitem(last=False)
        return copy.deepcopy(info)

    def output_dir(self) -> tuple[Path, str]:
        """Folder for our joins and its FileRef src: below ComfyUI's output, or our store when that is not writable."""
        root = self.app.cfg.media_root
        if root is not None:
            folder = root / FOLDER
            try:
                if not is_reparse(folder):
                    folder.mkdir(exist_ok=True)
                    test = folder / f".{os.getpid()}-{threading.get_ident()}.part"
                    test.write_bytes(b"")
                    test.unlink()
                    return folder, "output"
            except OSError:
                self.app.log.warn("media: the output folder is not writable, joins go to the data folder")
        folder = self.app.store.path("store", "films")
        folder.mkdir(exist_ok=True)
        return folder, "store"

    # -- cache

    @staticmethod
    def _key(path: Path, *more: Any) -> str:
        stat = path.stat()
        return hashlib.sha256(repr((os.path.normcase(path), stat.st_size, stat.st_mtime_ns, *more)).encode()).hexdigest()[:40]

    @contextmanager
    def _once(self, key: str) -> Iterator[None]:
        """One builder per cache entry; the others wait and then find it."""
        with self._lock:
            entry = self._building.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._lock:
                entry[1] -= 1
                if not entry[1]:
                    self._building.pop(key, None)

    def thumb(self, ref: dict, width: int) -> Path | None:
        """JPEG of the first picture, at most `width` wide; None when there is none.

        ApiError for a path or file type that no file route serves (5.1).
        """
        try:
            path = self.resolve(ref)
        except ApiError as error:
            if error.code == "file_gone":
                return None
            raise
        try:
            if ff.kind_of(path) == "audio":
                return None
            key = self._key(path, "thumb1", width)
        except (ApiError, OSError):
            return None
        target = self.app.store.path("cache", "thumbs", key[:2], key + ".jpg")
        if target.is_file():
            return target
        with self._once(key):
            if target.is_file():
                return target
            with self._lock:
                if time.monotonic() - self._failed.get(key, -1e9) < FAIL_S:
                    return None
            try:
                with self._slots:
                    chain = video.jpeg_chain(f"scale=w='min({width},iw)':h=-2:flags=bicubic")
                    data = video.still(self.app, path, 0, chain, ["-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4"], 15)
                atomic_write(target, data, ".part")
                return target
            except (ApiError, OSError) as error:
                if getattr(error, "code", "") != "ffmpeg_missing":
                    with self._lock:
                        if len(self._failed) > 2000:
                            self._failed.clear()
                        self._failed[key] = time.monotonic()
                return None

    def _video(self, ref: dict) -> Path:
        path = self.resolve(ref)
        if ff.kind_of(path) != "video":
            raise ApiError(415, "media_type", "這個功能只能用在影片")
        return path

    def _frames(self, info: dict, path: Path, chain: str) -> bytes:
        """One JPEG of a whole video through a tile chain."""
        args, _ = ff.source(path)
        fast = ["-skip_frame", "nokey"] if info["duration"] > LONG_S else []
        with self._long:
            data = ff.run(self.app, [*fast, *args, "-map", "0:v:0", "-an", "-sn", "-vf", video.jpeg_chain(chain), "-frames:v", "1",
                                     "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"], timeout=BUILD_S)
        if not data:
            raise ApiError(415, "unreadable", "讀不到影片畫面，檔案可能已損壞")
        return data

    def _sheet(self, folder: str, key: str, build: Any) -> dict:
        """Cached picture with its description; `build() -> (jpeg, dict)`."""
        rel, picture = f"cache/{folder}/{key}.json", self.app.store.path("cache", folder, key + ".jpg")
        with self._once(key):
            meta = self.app.store.read_json(rel)
            if not isinstance(meta, dict) or not picture.is_file():
                data, meta = build()
                atomic_write(picture, data, ".part")
                self.app.store.write_json(rel, meta)
        return {"file": {"src": "cache", "path": f"{folder}/{key}.jpg"}, **meta}

    def strip(self, ref: dict, width: int) -> dict:
        """Film strip 56 px high: 4 to 60 pictures, as many as fit into `width` at 44 px."""
        path = self._video(ref)
        width = -(-min(4000, max(100, width)) // 100) * 100

        def build() -> tuple[bytes, dict]:
            info = self.info(path)
            length = info["duration"]
            if not length:
                raise ApiError(415, "unreadable", "讀不到影片長度")
            cell = max(2, round(56 * info["w"] / info["h"] / 2) * 2)
            count = min(60, max(4, round(width / (cell * 44 / 56))))
            # each picture is the last frame before the middle of its part; the end is filled with the last frame
            chain = (f"setpts=PTS-STARTPTS,scale={cell}:56:flags=area,tpad=stop=-1:stop_mode=clone,"
                     f"fps={count / length:.9f}:round=near,tile={count}x1")
            return self._frames(info, path, chain), {"count": count, "duration": length, "w": info["w"], "h": info["h"],
                                                     "fps": info["fps"]}

        return self._sheet("strip", self._key(path, "strip1", width), build)

    def scrub(self, ref: dict) -> dict:
        """Sprite sheet for dragging: cell i is the frame at i * step seconds."""
        path = self._video(ref)

        def build() -> tuple[bytes, dict]:
            info = self.info(path)
            length = info["duration"]
            if not length:
                raise ApiError(415, "unreadable", "讀不到影片長度")
            step = max(0.5, length / 240)
            count = min(240, max(1, int(length / step + 1e-6) + (1 if length % step > 0.05 else 0)))
            cols = min(16, count)
            scale = 240 / max(info["w"], info["h"])
            w, h = max(2, round(info["w"] * scale / 2) * 2), max(2, round(info["h"] * scale / 2) * 2)
            chain = (f"setpts=PTS-STARTPTS,scale={w}:{h}:flags=area,tpad=stop=-1:stop_mode=clone,"
                     f"fps={1 / step:.9f}:round=up,trim=end_frame={count},tile={cols}x{-(-count // cols)}")
            return self._frames(info, path, chain), {"count": count, "cols": cols, "cell_w": w, "cell_h": h,
                                                     "step": round(step, 6), "duration": length}

        return self._sheet("scrub", self._key(path, "scrub1"), build)

    def cuts(self, ref: dict) -> tuple[dict | None, dict | None]:
        """(answer, None) when it is known, else (None, task)."""
        path = self._video(ref)
        rel = f"cache/cuts/{self._key(path, 'cuts1')}.json"
        known = self.app.store.read_json(rel)
        if isinstance(known, dict) and isinstance(known.get("cuts"), list):
            return known, None
        ff.tools(self.app)

        def work(ctx: Any) -> dict:
            answer = {"cuts": video.cuts(self.app, path, cancelled=ctx.cancelled, progress=ctx.progress),
                      "duration": self.info(path)["duration"]}
            self.app.store.write_json(rel, answer)
            return answer

        name = path.name
        if ref["src"] == "asset" and self.app.assets is not None:
            name = self.app.assets.get(ref["path"].partition(".")[0])["names"][0]
        return None, self.app.tasks.run("cuts", name, work, key=f"{ref['src']}/{ref['path']}")

    # -- library

    def library(self, fresh: bool = False) -> dict:
        """Media files below ComfyUI's output, newest first, at most 5000."""
        with self._lock:
            scan = self._scan
        if fresh or scan is None or time.monotonic() - scan[0] > SCAN_S:
            rows = self._walk()
            scan = (time.monotonic(), rows[:MAX_FILES], len(rows))
            with self._lock:
                self._scan = scan
        owner = self.app.jobs.path_owner if self.app.jobs is not None else lambda rel: ""
        files = [{**row, "job": owner(row["path"])} for row in scan[1]]
        return {"files": files, "total": scan[2], "truncated": scan[2] > len(files)}

    def _walk(self) -> list[dict]:
        root = self.app.cfg.media_root
        rows: list[dict] = []
        todo = [(str(root), "", 0)] if root is not None else []
        while todo:
            folder, prefix, depth = todo.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                rel = prefix + entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        # a junction looks like a folder here
                        if depth < 24 and not is_reparse(Path(entry.path)):
                            todo.append((entry.path, rel + "/", depth + 1))
                        continue
                    if entry.name.rsplit(".", 1)[-1].lower() not in SERVED or not entry.is_file(follow_symlinks=False):
                        continue
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                rows.append({"path": rel, "name": entry.name, "kind": ff.kind_of(entry.name), "size": stat.st_size,
                             "mtime": int(stat.st_mtime * 1000), "group": group_of(rel)})
        rows.sort(key=lambda r: (-r["mtime"], r["path"]))
        return rows

    def delete(self, paths: list[str]) -> dict:
        """Output files into the trash, one entry each; what cannot be moved is reported."""
        out: dict[str, list] = {"trash": [], "failed": []}
        for rel in dict.fromkeys(paths):
            try:
                path = self.resolve({"src": "output", "path": rel})
                rel = path.relative_to(self.app.cfg.media_root).as_posix()
                self._not_active(rel)
                out["trash"].append(self.app.trash.put("media", path.name, [path], {"path": rel}))
            except ApiError as error:
                out["failed"].append({"path": rel, "code": error.code, "message": error.message})
        if out["trash"]:
            self.changed()
        return out

    def _not_active(self, rel: str) -> None:
        jobs = self.app.jobs
        owner = jobs.path_owner(rel) if jobs is not None else ""
        if not owner:
            return
        try:
            state = jobs.row(owner)["state"]
        except ApiError:
            return
        if state not in ("done", "reused", "error", "canceled"):
            raise ApiError(409, "busy", "產生這個檔案的任務還在進行，請等它完成或先取消")


def group_of(rel: str) -> str:
    """Files the library folds together: block copies of a film and side-by-side videos."""
    low = rel.lower()
    if low.startswith("easyh3_telastudio/films/"):
        return "film_blocks"
    return "compare" if re.search(r"_compare_\d+_?\.[a-z0-9]+$", low) else ""


def create(app: Any) -> Media:
    return Media(app)
