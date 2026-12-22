"""Routes of the list 生成清單. Section 5.3."""
from __future__ import annotations

import time
from typing import Any

from .errors import bad_request
from .httpd import MIME, Request, Response, Router, disposition


def register(router: Router, app: Any) -> None:
    def write(req: Request) -> dict:
        body = req.json()
        if not isinstance(body.get("auto", False), bool):
            raise bad_request("auto 必須是 true 或 false")
        return app.items.write(body.get("ids"), body.get("auto", False), body.get("confirm"))

    def send(req: Request) -> dict:
        body = req.json()
        return app.items.send(body.get("ids"), body.get("confirm"))

    def edit(req: Request) -> dict:
        body = req.json()
        return app.items.edit(req.params["id"], body.get("base_rev"), body.get("draft"), body.get("title"))

    def export(req: Request) -> Response:
        ws = req.query.get("ws", "")
        data, ext = app.items.export(ws, req.query.get("fmt", "json"))
        name = f"h3tela_{ws or 'all'}_{time.strftime('%Y%m%d_%H%M%S')}.{ext}"
        return Response.data(data, MIME["." + ext], headers={"Content-Disposition": disposition(name)})

    router.add("GET", "/api/items", lambda req: {"items": app.items.list(req.query.get("ws", ""))})
    router.add("POST", "/api/items", lambda req: (201, {"items": app.items.add(req.json().get("drafts"))}))
    router.add("PUT", "/api/items/{id}", edit)
    router.add("POST", "/api/items/delete", lambda req: {"ids": app.items.delete(req.json())})
    router.add("POST", "/api/items/write", write)
    router.add("POST", "/api/items/send", send)
    router.add("POST", "/api/items/stop", lambda req: {"ids": app.items.stop_writing(req.json().get("ws"))})
    router.add("GET", "/api/items/export", export)
