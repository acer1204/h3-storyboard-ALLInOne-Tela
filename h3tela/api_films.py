"""Routes for md storyboards, film choices and production packs. ARCHITECTURE.md section 5.3."""
from __future__ import annotations

from typing import Any

from . import md
from .errors import bad_request
from .films import mdfilm
from .httpd import Request, Response
from .prompts import registry

MAX_MD = 2_000_000                 # characters
MAX_CUTS = 5000
# The page of a pack is not ours: no network, no access to our origin (ARCHITECTURE.md 8.7).
PAGE_CSP = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:")


def _object(body: dict[str, Any], name: str) -> dict[str, Any]:
    value = body.get(name)
    if not isinstance(value, dict):
        raise bad_request(f"{name} 必須是物件", field=name)
    return value


def register(router: Any, app: Any) -> None:
    packs = app.packs

    # -- md

    def md_plan(req: Request) -> dict[str, Any]:
        body = req.json()
        text, draft = body.get("text", ""), body.get("draft")
        if not isinstance(text, str) or len(text) > MAX_MD:
            raise bad_request(f"text 必須是文字，最多 {MAX_MD} 字", field="text")
        if draft is not None and not isinstance(draft, dict):
            raise bad_request("draft 必須是物件或 null", field="draft")
        return mdfilm.plan(app, text, draft)

    def md_write(req: Request) -> dict[str, Any]:
        return {"text": md.write(_object(req.json(), "doc"))}

    def md_from_cuts(req: Request) -> dict[str, Any]:
        body = req.json()
        cuts = body.get("cuts")
        if not isinstance(cuts, list) or len(cuts) > MAX_CUTS:
            raise bad_request(f"cuts 必須是秒數的清單，最多 {MAX_CUTS} 個", field="cuts")
        return {"draft": mdfilm.from_cuts(app, _object(body, "draft"), cuts)}

    router.add("POST", "/api/md/plan", md_plan)
    router.add("POST", "/api/md/write", md_write)
    router.add("POST", "/api/md/from_cuts", md_from_cuts)

    # -- films

    def choices(req: Request) -> dict[str, Any]:
        return registry.choices(app)

    router.add("GET", "/api/films/choices", choices)

    # -- production packs

    def listed(req: Request) -> dict[str, Any]:
        return {"packs": packs.list()}

    def upload(req: Request) -> tuple[int, dict[str, Any]]:
        if req.length <= 0:
            raise bad_request("沒有收到檔案")
        return 201, packs.add_zip(req.query.get("name", ""), req.length, req.read)

    def folder(req: Request) -> tuple[int, dict[str, Any]]:
        path = req.json().get("path")
        if not isinstance(path, str) or not path.strip():
            raise bad_request("請輸入資料夾路徑", field="path")
        return 201, packs.add_folder(path.strip())

    def one(req: Request) -> dict[str, Any]:
        return packs.get(req.params["id"])

    def media(req: Request) -> Response:
        try:
            width = int(req.query.get("w") or 0)
        except ValueError:
            raise bad_request("w 必須是整數", field="w") from None
        path = packs.media(req.params["id"], req.query.get("file", ""), width)
        return Response.file(path, cache="immutable")

    def page(req: Request) -> Response:
        html = packs.page(req.params["id"]).encode("utf-8", "replace")
        return Response.data(html, "text/html; charset=utf-8", headers={"Content-Security-Policy": PAGE_CSP})

    def shots(req: Request) -> dict[str, Any]:
        body = req.json()
        return packs.set_shots(req.params["id"], body.get("shots"), body.get("aspect_ratio"))

    def prepare(req: Request) -> dict[str, Any]:
        body = req.json()
        lang, transitions = body.get("lang", "zh"), body.get("transitions")
        if not isinstance(lang, str):
            raise bad_request("lang 必須是 zh 或 en", field="lang")
        if transitions is not None and not isinstance(transitions, dict):
            raise bad_request("transitions 必須是物件", field="transitions")
        return packs.prepare(req.params["id"], lang, transitions or {})

    def delete(req: Request) -> dict[str, Any]:
        packs.delete(req.params["id"])
        return {}

    router.add("GET", "/api/packs", listed)
    router.add("POST", "/api/packs", upload, raw=True)
    router.add("POST", "/api/packs/folder", folder, local=True)
    router.add("GET", "/api/packs/{id}", one)
    router.add("GET", "/api/packs/{id}/media", media)
    router.add("GET", "/api/packs/{id}/page", page)
    router.add("POST", "/api/packs/{id}/shots", shots)
    router.add("POST", "/api/packs/{id}/prepare", prepare)
    router.add("DELETE", "/api/packs/{id}", delete)
