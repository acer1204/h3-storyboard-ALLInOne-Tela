"""Routes of queue and history. ARCHITECTURE.md section 5.3."""
from __future__ import annotations

from typing import Any

from .errors import ApiError, not_found
from .history import HEAD_BYTES
from .httpd import Request, Response
from .security import public


def register(router: Any, app: Any) -> None:
    def shown(req: Request, obj: Any) -> Any:
        return obj if req.local else public(obj)

    # -- queue

    def queue(req: Request) -> Any:
        return shown(req, app.jobs.queue_view())

    def submit(req: Request) -> Any:
        body = req.json()
        answer, created = app.jobs.submit_new(
            body.get("draft"), confirm=body.get("confirm") or [], idem=_text(body, "idem", 64),
            title=_text(body, "title", 200), item=_text(body, "item", 64))
        return (201 if created else 200), answer

    def job(req: Request) -> Any:
        return shown(req, app.jobs.get(req.params["id"]))

    def cancel(req: Request) -> Any:
        req.json()
        return app.jobs.cancel(req.params["id"])

    def cancel_all(req: Request) -> Any:
        req.json()
        return {"ids": app.jobs.cancel_all()}

    def move(req: Request) -> Any:
        before = req.json().get("before")
        if before is not None and not isinstance(before, str):
            raise ApiError(400, "bad_field", "before 必須是任務編號或 null", {"field": "before"})
        return {"order": app.jobs.move(req.params["id"], before)}

    def resume(req: Request) -> Any:
        req.json()
        return app.jobs.resume(req.params["id"])

    def rerun(req: Request) -> Any:
        body = req.json()
        answer, created = app.jobs.rerun(req.params["id"], str(body.get("seed") or "new"), body.get("confirm") or [],
                                         _text(body, "idem", 64))
        return (201 if created else 200), answer

    def join(req: Request) -> Any:
        return 202, {"task": shown(req, app.jobs.join(req.params["id"], str(req.json().get("sound") or "keep")))}

    def save(req: Request) -> Any:
        return {"file": app.jobs.save(req.params["id"], _text(req.json(), "uid", 100))}

    def preview(req: Request) -> Any:
        found = app.jobs.preview(req.params["id"])
        if found is None:
            raise not_found("目前沒有預覽")
        return Response.data(found[1], "video/mp4", cache="no-store")

    def hide(req: Request) -> Any:
        app.jobs.hide(req.params["id"])
        return {}

    def clear(req: Request) -> Any:
        req.json()
        return {"ids": app.jobs.clear()}

    router.add("GET", "/api/jobs", queue)
    router.add("POST", "/api/jobs", submit)
    router.add("POST", "/api/jobs/cancel_all", cancel_all)
    router.add("POST", "/api/jobs/clear", clear)
    router.add("GET", "/api/jobs/{id}", job)
    router.add("DELETE", "/api/jobs/{id}", hide)
    router.add("GET", "/api/jobs/{id}/preview", preview)
    router.add("POST", "/api/jobs/{id}/cancel", cancel)
    router.add("POST", "/api/jobs/{id}/move", move)
    router.add("POST", "/api/jobs/{id}/resume", resume)
    router.add("POST", "/api/jobs/{id}/rerun", rerun)
    router.add("POST", "/api/jobs/{id}/join", join)
    router.add("POST", "/api/jobs/{id}/save", save)

    # -- history

    def history(req: Request) -> Any:
        return shown(req, app.jobs.history.list(req.query))

    def patch(req: Request) -> Any:
        return shown(req, app.jobs.history.patch(req.params["id"], req.json()))

    def delete(req: Request) -> Any:
        body = req.json()
        return {"trash": app.jobs.history.delete(body.get("ids"), body.get("files") is True)}

    def clear_history(req: Request) -> Any:
        return {"trash": app.jobs.history.clear(req.json().get("confirm"))}

    def match(req: Request) -> Any:
        try:
            size = int(req.query.get("size") or -1)
        except ValueError:
            size = -1
        if size < 0:
            raise ApiError(400, "bad_field", "size 必須是檔案大小", {"field": "size"})
        if req.length > HEAD_BYTES:
            raise ApiError(413, "too_large", "只需要檔案的前 1 MiB")
        parts = []
        while chunk := req.read(1 << 16):
            parts.append(chunk)
        return {"ids": app.jobs.history.match(size, req.query.get("name") or "", b"".join(parts))}

    router.add("GET", "/api/history", history)
    router.add("POST", "/api/history/delete", delete)
    router.add("POST", "/api/history/clear", clear_history, local=True)
    router.add("POST", "/api/history/match", match, raw=True)
    router.add("GET", "/api/history/{id}", job)
    router.add("PATCH", "/api/history/{id}", patch)


def _text(body: dict, key: str, limit: int) -> str:
    value = body.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise ApiError(400, "bad_field", f"{key} 的格式不正確", {"field": key})
    return value
