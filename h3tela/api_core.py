"""Routes: events, about, config, settings, drafts. Section 5.3 (Core)."""
from __future__ import annotations

import re
from typing import Any

from . import VERSION
from .about import About
from .errors import ApiError, bad_request
from .httpd import Request, Router

_CLIENT = re.compile(r"[^\w.:-]")


def _active(app: Any) -> bool:
    """True while something runs, so that the page polls every second."""
    for service in (app.jobs, app.prompts, app.tasks):
        try:
            if service is not None and service.active():
                return True
        except Exception:
            app.log.exception("active() failed")
    return False


def _name(value: Any) -> str:
    return _CLIENT.sub("", value)[:64] if isinstance(value, str) else ""


def register(router: Router, app: Any) -> None:
    about = About(app)

    def events(req: Request) -> dict:
        text = req.query.get("since", "")
        since = int(text) if re.fullmatch(r"[0-9]{1,15}", text) else None
        seq, reset, rows = app.bus.since(since, req.query.get("boot", ""))
        return {"boot": app.bus.boot, "version": VERSION, "seq": seq, "reset": reset,
                "poll_ms": 1000 if _active(app) else 4000, "events": rows}

    def config(req: Request | None = None) -> dict:
        found = {"media_root": app.cfg.media_root, "input_root": app.cfg.input_root, "ffmpeg": app.cfg.ffmpeg}
        if found["ffmpeg"] is None:
            try:                                # the copy inside Tela Studio, known to the ffmpeg module
                from . import ff

                found["ffmpeg"] = ff.tools(app)[0]
            except (ImportError, ApiError):
                pass
        return {"values": app.cfg.values(), "llm_url_set": bool(app.cfg.llm_url), "llm_key_set": bool(app.cfg.llm_api_key),
                "sources": dict(app.cfg.sources), "found": {k: str(v) if v else "" for k, v in found.items()}}

    def patch_config(req: Request) -> dict:
        changes = req.json().get("set")
        if not isinstance(changes, dict) or not changes:
            raise bad_request("set 必須是物件，至少一個設定")
        restart = app.cfg.update(changes)
        app.log.info("config changed: " + ", ".join(sorted(changes)))
        return config() | {"restart": restart}

    def patch_settings(req: Request) -> dict:
        body = req.json()
        return app.settings.patch(body.get("base_rev"), body.get("set"), body.get("delete"))

    def reset_settings(req: Request) -> dict:
        if req.json().get("confirm") != "RESET":
            raise bad_request("要重設全部設定，confirm 必須是 RESET")
        return app.settings.reset()

    def put_draft(req: Request) -> dict:
        body = req.json()
        if "draft" not in body:
            raise bad_request("缺少 draft")
        return app.drafts.put(req.params["ws"], body.get("base_rev"), body["draft"], _name(body.get("client")))

    def apply_draft(req: Request) -> dict:
        body = req.json()
        prompt_job, job = body.get("prompt_job") or "", body.get("job") or ""
        if not isinstance(prompt_job, str) or not isinstance(job, str):
            raise bad_request("prompt_job 和 job 必須是文字")
        return app.drafts.apply(req.params["ws"], body.get("base_rev"), prompt_job=prompt_job, job=job)

    router.add("GET", "/api/events", events)
    router.add("GET", "/api/about", lambda req: about.info(req.local))
    router.add("GET", "/api/about/update", lambda req: about.update(req.query.get("fresh") == "1"))
    router.add("GET", "/api/config", config, local=True)
    router.add("PATCH", "/api/config", patch_config, local=True)
    router.add("GET", "/api/settings", lambda req: app.settings.doc())
    router.add("PATCH", "/api/settings", patch_settings)
    router.add("POST", "/api/settings/reset", reset_settings)
    router.add("GET", "/api/drafts", lambda req: {"drafts": app.drafts.all()})
    router.add("PUT", "/api/drafts/{ws}", put_draft)
    router.add("POST", "/api/drafts/{ws}/reset", lambda req: app.drafts.reset(req.params["ws"], req.json().get("base_rev")))
    router.add("POST", "/api/drafts/{ws}/apply", apply_draft)
