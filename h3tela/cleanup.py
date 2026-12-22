"""Size and removal of temporary files that ComfyUI's plugin and we leave behind (F167)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .errors import ApiError, not_found
from .security import is_reparse
from .store import remove_tree

CACHE = ("thumbs", "strip", "scrub", "cuts")


def places(app: Any) -> list[tuple[str, str, list[Path]]]:
    """(id, label, folders). Only what can be made again or is a second copy."""
    out, inp = app.cfg.media_root, app.cfg.input_root
    cache = app.store.root / "cache"
    rows = [("films", "分鏡逐塊的副本（output/EasyH3_TelaStudio/films）", [out / "EasyH3_TelaStudio" / "films"] if out else []),
            ("packs", "製作包的準備資料（user/feihou_h3_production_packs）",
             [out.parent / "user" / "feihou_h3_production_packs"] if out else []),
            ("pack_media", "製作包送進 ComfyUI 的素材（input/feihou_h3_pack_media）", [inp / "feihou_h3_pack_media"] if inp else []),
            ("input", "本程式送進 ComfyUI 的素材副本（input/h3tela）", [inp / "h3tela"] if inp else []),
            ("cache", "本程式的縮圖、膠卷和切鏡快取", [cache / name for name in CACHE])]
    return rows


def _walk(folder: Path) -> tuple[int, int]:
    """(files, bytes) without following links."""
    files = size = 0
    todo = [folder]
    while todo:
        current = todo.pop()
        if is_reparse(current):
            continue
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if is_reparse(Path(entry.path)):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    todo.append(Path(entry.path))
                else:
                    files += 1
                    size += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return files, size


def _linked(app: Any, folder: Path) -> bool:
    """True when the folder or one between it and its root is a link: then its content belongs to something else."""
    stops = {app.cfg.media_root, app.cfg.input_root, app.store.root, app.cfg.media_root.parent if app.cfg.media_root else None}
    while folder not in stops and folder != folder.parent:
        if is_reparse(folder):
            return True
        folder = folder.parent
    return False


def busy(app: Any) -> bool:
    """Any render, writing or file task of ours, or any prompt in ComfyUI's queue."""
    if app.jobs is not None and app.jobs.active() or app.prompts is not None and app.prompts.active() \
            or app.tasks is not None and app.tasks.active():
        return True
    if app.comfy is not None and app.comfy.online:
        try:
            return bool(app.comfy.queue())
        except ApiError:
            return True                                   # not known: nothing may be deleted under a running prompt
    return False


def overview(app: Any) -> dict:
    rows = []
    for pid, label, folders in places(app):
        files = size = 0
        for folder in folders:
            if not _linked(app, folder):
                n, b = _walk(folder)
                files, size = files + n, size + b
        rows.append({"id": pid, "label": label, "files": files, "bytes": size})
    return {"places": rows, "busy": busy(app)}


def clean(app: Any, pid: str) -> dict:
    """Empties one place for good; the folder itself stays. Files in use are left."""
    place = next((p for p in places(app) if p[0] == pid), None)
    if place is None:
        raise not_found("沒有這個清理項目")
    if busy(app):
        raise ApiError(409, "busy", "還有工作在進行，請等它們完成再清理")
    before = after = (0, 0)
    for folder in place[2]:
        if _linked(app, folder) or not folder.is_dir():
            continue
        old = _walk(folder)
        for entry in list(os.scandir(folder)):
            try:
                remove_tree(Path(entry.path))
            except OSError:
                app.log.warn(f"cleanup: {entry.name} is in use and stays")
        new = _walk(folder)
        before = (before[0] + old[0], before[1] + old[1])
        after = (after[0] + new[0], after[1] + new[1])
    if pid == "films" and app.media is not None:
        app.media.changed()
    return {"files": before[0] - after[0], "bytes": before[1] - after[1]}
