"""Routes of the prompt engine. ARCHITECTURE.md section 5.3."""
from __future__ import annotations

from typing import Any

from . import forms
from .errors import bad_request
from .httpd import Request, Router
from .prompts import facts, patches, windows_text
from .prompts.hans import to_hans

MAX_TEXT = 200_000


def _text(body: dict[str, Any], name: str, most: int = MAX_TEXT) -> str:
    value = body.get(name, "")
    if not isinstance(value, str) or len(value) > most:
        raise bad_request(f"{name} 必須是文字，最多 {most} 字", field=name)
    return value


def _windows(rows: Any) -> list[dict[str, Any]]:
    """Window rows (frames) from the page."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise bad_request("windows 必須是 1 到 500 個窗口", field="windows")
    out: list[dict[str, Any]] = []
    for row in rows:
        try:
            one = {k: int(row[k]) for k in ("start", "end", "new_start", "new_end")}
        except (KeyError, TypeError, ValueError, OverflowError):
            raise bad_request("windows 的格式不對", field="windows") from None
        if not 0 <= one["start"] <= one["new_start"] < one["end"] <= 10 ** 7 or out and one["start"] <= out[-1]["start"]:
            raise bad_request("windows 的範圍不對", field="windows")
        out.append(one)
    return out


def _number(req: Request) -> int:
    try:
        return int(req.params["n"])
    except ValueError:
        raise bad_request("提示詞的編號必須是數字", field="n") from None


def register(router: Router, app: Any) -> None:
    engine = app.prompts

    def reload(req: Request) -> dict:
        engine.registry.load()
        return engine.registry.overview()

    def overview(req: Request) -> dict:
        engine.registry.refresh()
        return engine.registry.overview()

    def plan(req: Request) -> dict:
        body = req.json()
        kind = body.get("kind", "single")
        if not isinstance(kind, str) or kind not in ("single", "story_film", "replace_film"):
            raise bad_request("沒有這種撰寫工作", field="kind")
        draft = forms.normalize(body.get("draft"))
        if kind == "single" and draft["ws"] not in forms.GENERATE:
            raise bad_request("這個工作區不能用這種撰寫工作", field="draft.ws")
        return patches.plan(engine, kind, draft)

    def create(req: Request) -> tuple[int, dict]:
        body = req.json()
        row, new = engine.create_or_known(body.get("kind"), body.get("draft"), card=body.get("card"), idem=body.get("idem") or "")
        return 201 if new else 200, {"id": row["id"], "state": row["state"]}

    def rows(req: Request) -> dict:
        limit = req.query.get("limit", "100")
        if not limit.isdecimal():
            raise bad_request("limit 必須是數字", field="limit")
        return {"rows": engine.rows(req.query.get("state", ""), int(limit[:6]))}

    def get(req: Request) -> dict:
        id, since = req.params["id"], req.query.get("since", "")
        if since and since == str(engine.row(id)["rev"]):
            return {"unchanged": True, "rev": int(since)}
        return engine.get(id)

    def answer(req: Request) -> dict:
        body = req.json()
        return engine.answer(req.params["id"], body.get("step"), body.get("base_rev"), body.get("data"))

    def edit(req: Request) -> dict:
        body = req.json()
        return engine.edit(req.params["id"], _number(req), body.get("prompt"), body.get("base_rev"))

    def rewrite(req: Request) -> dict:
        body = req.json()
        return engine.rewrite(req.params["id"], _number(req), body.get("note"), body.get("base_rev"))

    def skip(req: Request) -> dict:
        body = req.json()
        return engine.skip(req.params["id"], _number(req), body.get("skip"), body.get("base_rev"))

    def delete(req: Request) -> dict:
        engine.delete(req.params["id"])
        return {}

    def split(req: Request) -> dict:
        body = req.json()
        return windows_text.split_shots(_text(body, "text"), _windows(body.get("windows")))

    def brief(req: Request) -> dict:
        draft = forms.normalize(req.json().get("draft"))
        if draft["ws"] not in forms.GENERATE:
            raise bad_request("這個工作區不能用這個功能", field="draft.ws")
        found = facts.collect(app, draft, cuts="no", strict=False)
        return {"text": windows_text.brief(found.windows, mode=found.mode, ratio=found.ratio, sound=found.audio != "none",
                                           wish=draft["ai"]["wish"], prompt=draft["form"]["prompt"])}

    def hans(req: Request) -> dict:
        text = _text(req.json(), "text")
        new = to_hans(text)
        return {"text": new, "changed": new != text}

    router.add("GET", "/api/skills", overview)
    router.add("POST", "/api/skills/reload", reload, local=True)
    router.add("GET", "/api/llm/status", lambda req: engine.llm.status(fresh=req.query.get("fresh") == "1"))
    router.add("POST", "/api/prompt/plan", plan)
    router.add("POST", "/api/prompt/jobs", create)
    router.add("GET", "/api/prompt/jobs", rows)
    router.add("GET", "/api/prompt/jobs/{id}", get)
    router.add("DELETE", "/api/prompt/jobs/{id}", delete)
    router.add("GET", "/api/prompt/jobs/{id}/apply", lambda req: engine.patch(req.params["id"]))
    router.add("POST", "/api/prompt/jobs/{id}/answer", answer)
    router.add("POST", "/api/prompt/jobs/{id}/cancel", lambda req: engine.cancel(req.params["id"]))
    router.add("POST", "/api/prompt/jobs/{id}/resume", lambda req: engine.resume(req.params["id"]))
    router.add("PUT", "/api/prompt/jobs/{id}/units/{n}", edit)
    router.add("POST", "/api/prompt/jobs/{id}/units/{n}/rewrite", rewrite)
    router.add("POST", "/api/prompt/jobs/{id}/units/{n}/skip", skip)
    router.add("POST", "/api/prompt/check", lambda req: engine.check(req.json().get("draft")))
    router.add("POST", "/api/prompt/split_shots", split)
    router.add("POST", "/api/prompt/brief", brief)
    router.add("POST", "/api/prompt/hans", hans)
