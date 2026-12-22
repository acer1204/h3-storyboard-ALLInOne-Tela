"""Routes for files, video tools, tasks, trash, cleanup and RefMod (ARCHITECTURE.md 5.3, "Files and video")."""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from . import cleanup, ff, join, refmod, video
from .errors import ApiError
from .httpd import FILE_CSP, Request, Response
from .media import THUMB_WIDTHS

# a file of ComfyUI's output must never run with our origin
SANDBOX = {"Content-Security-Policy": FILE_CSP}
OPEN_RANGE = 8 << 20
EMPTY_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def _bad(field: str, text: str) -> ApiError:
    return ApiError(400, "bad_field", text, {"field": field})


def _ids(body: dict, key: str = "ids", limit: int = 1000) -> list[str]:
    value = body.get(key)
    if not isinstance(value, list) or not value or len(value) > limit or not all(isinstance(x, str) and x for x in value):
        raise _bad(key, f"{key} 必須是 1 到 {limit} 個項目的清單")
    return value


def _file(body: dict) -> dict:
    value = body.get("file")
    if not isinstance(value, dict):
        raise _bad("file", "缺少檔案")
    return value


def _int(req: Request, key: str, default: int | None, low: int, high: int) -> int | None:
    text = req.query.get(key, "")
    if not text:
        return default
    try:
        return min(high, max(low, int(text)))
    except ValueError:
        raise _bad(key, f"{key} 必須是整數") from None


def _yes(req: Request, key: str) -> bool:
    return req.query.get(key, "") in ("1", "true")


def register(router: Any, app: Any) -> None:
    assets, media, tasks, trash = app.assets, app.media, app.tasks, app.trash

    # -- assets

    def upload(req: Request) -> Any:
        row, new = assets.add_stream(req.read, req.length, req.query.get("name", ""))
        return (201 if new else 200), row

    def from_file(req: Request) -> dict:
        body = req.json()
        ref = _file(body)
        path = media.resolve(ref)
        if ref["src"] == "asset":
            aid = ref["path"].partition(".")[0]
            assets.touch(aid)
            return assets.get(aid)
        return assets.add_file(path, str(body.get("name") or path.name))

    def from_frame(req: Request) -> dict:
        body = req.json()
        ref, t = _file(body), body.get("t")
        path = media.resolve(ref)
        if ff.kind_of(path) != "video":
            raise ApiError(415, "media_type", "只能從影片取畫面")
        name = path.stem
        if ref["src"] == "asset":
            name = Path(assets.get(ref["path"].partition(".")[0])["names"][0]).stem
        if t == "last":
            return assets.add_bytes(video.last_frame(app, path), "png", f"{name}_尾幀.png")
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0 <= t < 1e6:
            raise _bad("t", "時間必須是秒數或 last")
        return assets.add_bytes(video.frame_png(app, path, float(t)), "png", f"{name}_{t:.2f}s.png")

    def list_assets(req: Request) -> dict:
        kind = req.query.get("kind", "")
        if kind not in ("", "image", "video", "audio"):
            raise _bad("kind", "kind 只能是 image、video 或 audio")
        return assets.page(kind, req.query.get("q", "")[:200], _int(req, "before", None, 0, 1 << 60), _int(req, "limit", 60, 1, 200) or 60)

    def asset_uses(req: Request) -> dict:
        assets.get(req.params["id"])
        return assets.uses(req.params["id"])

    def delete_assets(req: Request) -> dict:
        body = req.json()
        return {"trash": assets.delete(_ids(body, limit=500), body.get("with_history") is True)}

    # -- bytes

    def file(req: Request) -> Response:
        src = req.params["src"]
        path = media.resolve({"src": src, "path": req.params["path"]})
        download = None
        if _yes(req, "dl"):
            download = req.query.get("name") or path.name
            if not Path(download).suffix:
                download += path.suffix
        return Response.file(path, download=download, cache="no-cache" if src == "output" else "immutable",
                             cap=0 if download else OPEN_RANGE, headers=SANDBOX)

    def info(req: Request) -> dict:
        return media.info({"src": req.params["src"], "path": req.params["path"]})

    def thumb(req: Request) -> Response:
        want = _int(req, "w", 320, 1, 100000) or 320
        path = media.thumb({"src": req.params["src"], "path": req.params["path"]}, min(THUMB_WIDTHS, key=lambda w: abs(w - want)))
        if path is None:
            return Response.data(EMPTY_PNG, "image/png", cache="no-store", headers=SANDBOX)
        return Response.file(path, mime="image/jpeg", cache="no-cache" if req.params["src"] == "output" else "immutable", headers=SANDBOX)

    # -- video tools

    def strip(req: Request) -> dict:
        body = req.json()
        width = body.get("width", 600)
        if isinstance(width, bool) or not isinstance(width, (int, float)):
            raise _bad("width", "width 必須是數字")
        return media.strip(_file(body), int(width))

    def scrub(req: Request) -> dict:
        return media.scrub(_file(req.json()))

    def cuts(req: Request) -> Any:
        known, task = media.cuts(_file(req.json()))
        return known if known is not None else (202, {"task": task})

    # -- library

    def library(req: Request) -> dict:
        return media.library(_yes(req, "fresh"))

    def delete_media(req: Request) -> dict:
        out = media.delete(_ids(req.json(), "paths", 500))
        if not out["trash"]:
            first = out["failed"][0]
            raise ApiError({"file_gone": 404, "not_found": 404, "bad_path": 400}.get(first["code"], 409), first["code"], first["message"],
                           {"failed": out["failed"]})
        return out

    def free_join(req: Request) -> Any:
        body = req.json()
        files, name, sound = body.get("files"), body.get("name") or "", body.get("sound", "keep")
        if not isinstance(files, list) or not 2 <= len(files) <= 200:
            raise _bad("files", "請選 2 到 200 段影片")
        if not isinstance(name, str) or len(name) > 200:
            raise _bad("name", "名稱太長")
        if sound not in ("keep", "none"):
            raise _bad("sound", "sound 只能是 keep 或 none")
        return 202, {"task": join.start(app, files, name, sound)}

    # -- tasks

    def list_tasks(req: Request) -> dict:
        return {"tasks": tasks.list()}

    def get_task(req: Request) -> dict:
        return tasks.get(req.params["id"])

    def cancel_task(req: Request) -> dict:
        return tasks.cancel(req.params["id"])

    def make_refmod(req: Request) -> Any:
        body = req.json()
        return 202, {"task": refmod.make(app, _file(body), body.get("name"), str(body.get("label") or ""), body.get("size", "1.0mp"))}

    # -- cleanup and trash

    def get_cleanup(req: Request) -> dict:
        return cleanup.overview(app)

    def do_cleanup(req: Request) -> dict:
        body = req.json()
        if body.get("confirm") is not True:
            raise _bad("confirm", "清理前需要確認")
        return cleanup.clean(app, str(body.get("id") or ""))

    def list_trash(req: Request) -> dict:
        return {"entries": trash.list()}

    def restore(req: Request) -> dict:
        out: dict[str, list] = {"restored": [], "failed": []}
        for tid in dict.fromkeys(_ids(req.json())):
            try:
                trash.restore(tid)
                out["restored"].append(tid)
            except ApiError as error:
                out["failed"].append({"id": tid, "message": error.message})
        return out

    def empty_trash(req: Request) -> dict:
        body = req.json()
        if body.get("confirm") is not True:
            raise _bad("confirm", "永久刪除前需要確認")
        return {"bytes": trash.empty(None if body.get("all") is True else _ids(body))}

    add = router.add
    add("POST", "/api/assets", upload, raw=True)
    add("POST", "/api/assets/from", from_file)
    add("POST", "/api/assets/frame", from_frame)
    add("GET", "/api/assets", list_assets)
    add("GET", "/api/assets/{id}/uses", asset_uses)
    add("POST", "/api/assets/delete", delete_assets)
    add("GET", "/api/files/{src}/{path*}", file)
    add("GET", "/api/info/{src}/{path*}", info)
    add("GET", "/api/thumbs/{src}/{path*}", thumb)
    add("POST", "/api/video/strip", strip)
    add("POST", "/api/video/scrub", scrub)
    add("POST", "/api/video/cuts", cuts)
    add("GET", "/api/media", library)
    add("POST", "/api/media/delete", delete_media)
    add("POST", "/api/media/join", free_join)
    add("GET", "/api/tasks", list_tasks)
    add("GET", "/api/tasks/{id}", get_task)
    add("POST", "/api/tasks/{id}/cancel", cancel_task)
    add("POST", "/api/refmod", make_refmod, local=True)
    add("GET", "/api/cleanup", get_cleanup, local=True)
    add("POST", "/api/cleanup", do_cleanup, local=True)
    add("GET", "/api/trash", list_trash)
    add("POST", "/api/trash/restore", restore)
    add("POST", "/api/trash/empty", empty_trash, local=True)
