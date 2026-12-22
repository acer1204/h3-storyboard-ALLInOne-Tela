"""Routes for ComfyUI, the catalog, the tela engine, the checks and workflow files. Section 5.3."""
from __future__ import annotations

import json
import re
from typing import Any

from . import engine as engine_module
from . import preflight, workflow_io
from .errors import ApiError, bad_request
from .httpd import MIME, Request, Response, Router, disposition
from .security import public


def _draft(body: dict[str, Any]) -> dict[str, Any]:
    draft = body.get("draft")
    if not isinstance(draft, dict):
        raise bad_request("缺少 draft")
    return draft


def _busy(app: Any) -> bool:
    """Does the engine or one of our jobs render right now?"""
    jobs = app.jobs
    rendering = getattr(jobs, "rendering", None)
    return bool(rendering() if callable(rendering) else jobs is not None and jobs.active()) or app.engine.tela()["busy"]


def register(router: Router, app: Any) -> None:
    def view(req: Request, obj: Any) -> Any:
        return obj if req.local else public(obj)

    def status(req: Request) -> Any:
        return view(req, app.comfy.status)

    def test(req: Request) -> dict:
        req.json()
        comfy = app.comfy
        if not app.cfg.comfy_loopback:
            return {"ok": False, "version": "", "plugin_version": "", "message": "只支援這台電腦上的 ComfyUI（127.0.0.1 或 localhost）"}
        state = comfy.check()
        plugin = state["plugin"]
        text = ("連不上 ComfyUI。請確認它已經打開，網址也和「ComfyUI 位址」一樣" if not state["comfy"]["online"]
                else "已連上 ComfyUI，但找不到 FeiHou Easy H3 外掛，或版本太舊" if not plugin["ok"] else "連線正常")
        return {"ok": state["comfy"]["online"] and plugin["ok"], "version": state["comfy"]["version"],
                "plugin_version": plugin["version"], "message": text}

    def free_comfy(req: Request) -> dict:
        req.json()
        if _busy(app):
            raise ApiError(409, "busy", "正在生成，完成後才能釋放記憶體")
        app.comfy.post("/free", {"unload_models": True, "free_memory": True}, 10)
        app.comfy.wake()
        return {"ok": True}

    def catalog(req: Request) -> dict:
        if req.query.get("fresh") == "1":
            try:
                app.catalog.refresh()
            except ApiError as error:
                if app.catalog.get() is None:
                    raise
                app.log.warn(f"catalog: {error.code}")
        return app.catalog.answer()

    def lora_list(req: Request) -> dict:
        return {"loras": app.catalog.loras(req.query.get("fresh") == "1"), "details": app.catalog.has_details()}

    def check(req: Request) -> dict:
        body = req.json()
        return preflight.run(app, _draft(body), fill=body.get("fill") is True)

    def fill(req: Request) -> dict:
        return preflight.fill_preview(app, _draft(req.json()))

    # -- engine

    def engine(req: Request) -> Any:
        return view(req, app.engine.answer(req.local, req.query.get("refresh") == "1"))

    def recheck(req: Request) -> Any:
        req.json()
        state = app.comfy.check()
        ok = state["comfy"]["online"] and state["tela"]["state"] not in ("missing", "unknown")
        text = ("連不上 ComfyUI" if not state["comfy"]["online"] else "引擎可以使用" if ok
                else state["tela"]["error"] or "找不到可用的 tela 引擎")
        return view(req, {"ok": ok, "message": text, "status": state["tela"]})

    def free_engine(req: Request) -> Any:
        req.json()
        if _busy(app):
            raise ApiError(409, "busy", "正在生成，完成後才能釋放顯示卡記憶體")
        ok, text = app.engine.free()
        if not ok and app.engine.tela()["busy"]:
            raise ApiError(409, "busy", "正在生成，完成後才能釋放顯示卡記憶體")
        app.engine.poll()
        app.comfy.publish()
        return view(req, {"ok": ok, "message": text, "status": app.comfy.status["tela"]})

    def confirmed(body: dict[str, Any], text: str) -> None:
        if body.get("confirm") is not True:
            raise ApiError(400, "bad_request", text)

    def stop_engine(req: Request) -> dict:
        confirmed(req.json(), "停止引擎會中斷正在進行的生成，請先確認")
        app.engine.stop_server()
        return {"ok": True}

    def engine_settings(req: Request) -> Any:
        changes = req.json().get("set")
        if not isinstance(changes, dict):
            raise bad_request("缺少 set")
        private = [key for key in changes if key in engine_module.LOCAL_KEYS]
        if private and not req.local:
            raise ApiError(403, "local_only", "這些設定只能在執行本程式的電腦上修改：" + "、".join(private))
        saved = app.engine.change(changes)
        return view(req, {"settings": {k: v for k, v in saved.items() if req.local or k not in engine_module.LOCAL_KEYS}})

    def download(req: Request) -> dict:
        body = req.json()
        if body.get("cancel") is True:
            return {"job": app.engine.cancel_download()}
        confirmed(body, "下載引擎前請先確認")
        build = body.get("build", "auto")
        if not isinstance(build, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", build):
            raise ApiError(400, "bad_field", "引擎版本不正確", {"field": "build"})
        return {"job": app.engine.start_download(build)}

    # -- workflow files

    def workflow(req: Request) -> Response:
        if app.jobs is None:
            raise ApiError(404, "not_found", "找不到這筆紀錄")
        job = app.jobs.get(req.params["id"])
        data = view(req, workflow_io.export(app, job, local=req.local))
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", job.get("title") or "").strip(" .-")[:60] or job["id"][:8]
        return Response.data(json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"), MIME[".json"],
                             headers={"Content-Disposition": disposition(f"h3tela_{name}.json")})

    def import_workflow(req: Request) -> dict:
        return workflow_io.read(app, req.json().get("workflow"))

    router.add("GET", "/api/status", status)
    router.add("POST", "/api/comfy/test", test)
    router.add("POST", "/api/comfy/free", free_comfy)
    router.add("GET", "/api/catalog", catalog)
    router.add("GET", "/api/loras", lora_list)
    router.add("POST", "/api/preflight", check)
    router.add("POST", "/api/comfy/fill_preview", fill)
    router.add("GET", "/api/engine", engine)
    router.add("POST", "/api/engine/recheck", recheck)
    router.add("POST", "/api/engine/free", free_engine)
    router.add("POST", "/api/engine/stop", stop_engine, local=True)
    router.add("PATCH", "/api/engine/settings", engine_settings)
    router.add("POST", "/api/engine/download", download, local=True)
    router.add("GET", "/api/history/{id}/workflow", workflow)
    router.add("POST", "/api/workflow/import", import_workflow)
