"""From a finished prompt job into a workspace, the check of a prompt already there, and the plan before writing."""
from __future__ import annotations

import copy
import math
from typing import Any

from .. import forms, md
from ..drafts import apply_patch
from ..errors import ApiError
from . import budget, facts as fx, stamp, writer
from .validate import check as check_text, check_free, has_fields
from .windows_text import seconds_of

FILM_FORM = ("mode", "preset", "sampler", "steps", "cfg", "shift_v", "shift_a", "ratio", "side", "cw", "ch", "audio", "output", "up",
             "ref_size", "refmods", "dials", "inpaint", "cn", "engine", "release_vram")
IMAGE_TOKENS = math.ceil(1024 * 768 / 784)


def _empty(ws: str) -> dict[str, Any]:
    return {"ws": ws, "form": {}, "cards": {}, "cards_replace": False, "film": {}, "models": {}, "loras": None, "recipe": None,
            "must": None, "triggers": None, "title": None, "ai": {}, "stamp": None, "looks": {}, "warnings": []}


def build(engine: Any, doc: dict[str, Any]) -> dict[str, Any]:
    """Patch of ARCHITECTURE.md 7.6 for a finished job."""
    return {"single": _single, "read_card": _card}.get(doc["kind"], _film)(engine, doc)


def _card(engine: Any, doc: dict[str, Any]) -> dict[str, Any]:
    result, draft = doc["result"], doc["input"]["draft"]
    patch, key = _empty(draft["ws"]), result["card"]
    card = draft["cards"][key]
    change = {}
    if result["desc"] and not card["desc"].strip():
        change["desc"] = result["desc"]
    if result.get("role") and not card["role"]:
        change["role"] = result["role"]
    if change:
        patch["cards"] = {key: change}
    if result["looks"]:
        patch["looks"] = {key.split(":")[1]: result["looks"]}
    return patch


def _single(engine: Any, doc: dict[str, Any]) -> dict[str, Any]:
    draft, skill = doc["input"]["draft"], doc["skill"]
    patch, form = _empty(draft["ws"]), draft["form"]
    facts = fx.collect(engine.app, draft, cuts="no", strict=False, check=copy.deepcopy(doc["steps"]["facts"]["out"]))
    new: dict[str, Any] = {"prompt": doc["result"]["prompt"], "auto_fill": False}
    if facts.windowed:
        new["window"] = {"on": True, "frames": facts.window[0], "overlap": facts.window[1]}
    else:
        new["window"] = {"on": False}
    if facts.mode == "multi" and not facts.videos and form["ratio"] == "auto":
        new["ratio"] = facts.ratio
    if facts.mode in forms.REF_MODES:
        new["face"] = {"mode": "white" if facts.white else "off"}
    patch["form"] = new
    marked = forms.normalize(apply_patch(draft, patch)[0])
    patch["stamp"] = stamp.make(marked, skill["profile"], skill["version"], facts.windows, facts.audio, job=doc["id"], skill=skill["id"],
                                remake=facts.remake)
    if facts.windowed and not form["window"]["on"]:
        patch["warnings"].append(f"會開啟「分窗口」（分段計算）：{len(facts.windows)} 段，每段 {facts.window[0]} 幀、重疊 {facts.window[1]} 幀")
    elif not facts.windowed and form["window"]["on"]:
        patch["warnings"].append("長度不需要分段計算，會關閉「分窗口」")
    failed = [u["n"] for u in doc["units"] if u["errors"]]
    if failed:
        patch["warnings"].append("提示詞還有沒通過的檢查，套用後請先修改")
    return patch


def _film(engine: Any, doc: dict[str, Any]) -> dict[str, Any]:
    draft, result, skill = doc["input"]["draft"], doc["result"], doc["skill"] or {}
    bad = [u["n"] for u in doc["units"] if u["state"] == "fail"]
    if bad:
        raise ApiError(422, "md_invalid", f"第 {'、'.join(map(str, bad[:20]))} 段的提示詞沒有通過檢查，請修改、重寫或略過", {"units": bad})
    patch, form = _empty("md"), draft["form"]
    header = result["plan"]["doc"]["header"]
    new = {k: copy.deepcopy(form[k]) for k in FILM_FORM}
    pictures = any(k.startswith("image:") for k in draft["cards"])
    new["mode"] = "replace" if draft["ws"] == "rfilm" else "multi" if pictures else "t2v"
    if header.get("aspect"):
        new["ratio"] = header["aspect"]
    new["output"]["save"] = True
    new.update(prompt="", auto_fill=False, window={"on": False}, face={"mode": "off"})
    new["md"] = {"text": result["md_text"], "path": "", "name": result["name"], "start": "顺序生成", "numbers": "1", "edits": {},
                 "render": "blocks"}
    # ticks and joins of the film before would leave out blocks of this one
    patch.update(form=new, cards=copy.deepcopy(draft["cards"]), cards_replace=True, seed=copy.deepcopy(draft["seed"]),
                 film={"picks": None, "join": "auto", "sound": "auto"}, models=copy.deepcopy(draft["models"]),
                 loras=copy.deepcopy(draft["loras"]), recipe=draft["recipe"], must=draft["must"], triggers=draft["triggers"],
                 title=draft["title"] or doc["title"])
    base = {**forms.default_draft("md"), "title": patch["title"]}
    marked = forms.normalize(apply_patch(base, patch)[0])
    patch["stamp"] = stamp.make(marked, skill.get("profile", ""), skill.get("version", ""), 1, new["audio"], job=doc["id"],
                                skill=skill.get("id", ""), text=result["md_text"])
    patch["warnings"].append("會取代目前的分鏡 md 和它的素材")
    old = [u["n"] for u in doc["units"] if u["state"] == "stale"]
    if old:
        patch["warnings"].append(f"第 {'、'.join(map(str, old[:20]))} 段是你手動改過的文字，和目前的分鏡設定可能不同")
    return patch


# ---------------------------------------------------------------- check

def check(engine: Any, draft: dict[str, Any]) -> dict[str, Any]:
    """`{text, parts:[{errors, warnings, fixed}], stale, now}` for the prompt box or the md of a draft."""
    from .. import preflight
    app = engine.app
    result = preflight.run(app, draft, prompt=False)
    old, now = stamp.stale(draft, result), stamp.renew(draft, result)
    if draft["ws"] == "md":
        text = draft["form"]["md"]["text"]
        tags = [forms.tag_of(k) for k in draft["cards"]] + (["<Audio 1>"] if "video:1" in draft["cards"] else [])
        parts = [_part(check_free(block["prompt"], tags)) for block in md.parse(text)["blocks"]] if text.strip() else []
        return {"text": text, "parts": parts, "stale": old, "now": now}
    text = draft["form"]["prompt"]
    if draft["ws"] not in forms.GENERATE or not text.strip():
        return {"text": text, "parts": [], "stale": old, "now": now}
    facts = fx.collect(app, draft, cuts="known", strict=False, check=result)
    if not has_fields(text) and not draft["stamp"]:
        return {"text": text, "parts": [_part(check_free(text, facts.tags))], "stale": old, "now": now}
    pieces = forms.split_parts(text)
    profile = _profile(engine, draft, facts, pieces[0])
    found = []
    for k, piece in enumerate(pieces, 1):
        spec = fx.base_spec(facts, profile, part=k if len(pieces) > 1 else 0)
        # who says what was settled when the text was written; here only the form of the lines counts
        spec.free_lines, spec.lines = True, []
        spec.shots = spec.shots if draft["stamp"] else None
        if not draft["stamp"]:
            spec.must_tags = []
        found.append(check_text(piece, spec))
    return {"text": forms.join_parts([f["text"] for f in found]) if len(found) > 1 else found[0]["text"], "parts": [_part(f) for f in found],
            "stale": old, "now": now}


def _part(found: dict[str, Any]) -> dict[str, Any]:
    return {k: found[k] for k in ("errors", "warnings", "fixed")}


def _profile(engine: Any, draft: dict[str, Any], facts: fx.Facts, text: str) -> str:
    """The profile a text was written with, else the one that would be chosen now."""
    fitting = {p["id"] for p in engine.registry.map.get("profiles", []) if facts.mode in p["modes"]}
    old = (draft["stamp"] or {}).get("profile", "")
    if old in fitting and (facts.mode != "replace" or (old == "swap.remake") == facts.remake):
        return old
    if facts.mode not in forms.REF_MODES:
        return "frames"
    try:
        picked = fx.choose(engine.registry, facts)["profile"]
    except ApiError:
        picked = "swap.short" if facts.mode == "replace" else "ref"
    return "ref" if picked == "transfer.remake" else picked


# ---------------------------------------------------------------- plan

def plan(engine: Any, kind: str, draft: dict[str, Any]) -> dict[str, Any]:
    """What a job would do, without a call of the model."""
    registry, app = engine.registry, engine.app
    registry.refresh()
    error = registry.folder_error()
    if error:
        raise ApiError(422, "skills_missing", error)
    status = engine.llm.status() if app.cfg.llm_url else {"n_ctx": budget.ASSUMED_CTX, "tier": "full"}
    n_ctx = status["n_ctx"] or budget.ASSUMED_CTX
    lean = budget.tier(n_ctx) != "full"
    room = budget.room(n_ctx, budget.answer_tokens(3000, n_ctx))
    out: dict[str, Any] = {"profile": "", "profile_name": "", "reason": "", "mode_hint": "", "facts": "", "windows": [], "sections": [],
                           "dropped": [], "tokens": 0, "room": room, "warnings": [], "lora_hint": "",
                           "experience": app.experience.block(draft["ws"])[0] if app.experience is not None else ""}
    if not app.cfg.llm_url:
        out["warnings"].append("還沒設定 AI（語言模型）。請到「系統設定」填入「AI 位址」")
    if kind != "single":
        profile = registry.profile("film" if kind == "story_film" else "swap.remake" if stamp.is_remake(draft) else "swap.long")
        wanted, lost = registry.select(profile["id"], lean=lean)
        sections = [registry.info(*key) for key in wanted]
        out.update(profile=profile["id"], profile_name=profile["name"], reason="每個分鏡一條提示詞", dropped=lost,
                   sections=[{k: s[k] for k in ("id", "file", "tokens")} for s in sections])
        out["tokens"] = sum(s["tokens"] for s in sections) + budget.text_tokens(writer.ADAPTER)
        return out
    clip = draft["cards"].get("video:1")
    length = (lambda r: r[1] - r[0])(forms.range_of(clip)) if clip else 0
    facts = fx.collect(app, draft, cuts="measure" if length <= 20 else "known")
    choice = fx.choose(registry, facts)
    profile = registry.profile(choice["profile"])
    lines, _ = fx.speaker_lines(facts, facts.warnings)
    spec = fx.base_spec(facts, profile["id"])
    spec.wish = fx.wish_of(draft)
    spec.facts = fx.fact_lines(facts, profile["id"], lines=lines)
    windows = []
    for window in facts.windows:
        start, end, new = seconds_of(window)
        windows.append({**window, "seconds": [round(start, 2), round(end, 2)], "new_from": round(new, 2)})
    out.update(profile=profile["id"], profile_name=profile["name"], reason=choice["reason"], mode_hint=choice["mode_hint"],
               lora_hint=choice["lora_hint"], facts="\n".join(spec.facts), windows=windows,
               warnings=out["warnings"] + facts.warnings + choice["warnings"])
    if profile["status"] != "ok":
        out["warnings"].append(f"「{profile['name']}」現在不能用：{profile['reason']}")
        return out
    wanted, lost = registry.select(profile["id"], lean=lean, flags=tuple(writer.flags_of(spec, lean)))
    rules = registry.rules(wanted, lang="en" if spec.lang == "en" else "zh", profile=profile["id"])
    pictures = len(facts.pictures) + (2 if facts.source else 0) if facts.mode in forms.REF_MODES else \
        bool(draft["form"]["first"]) + bool(draft["form"]["last"]) if facts.mode == "fl" else 0
    text = "\n".join([writer.ADAPTER, rules, writer.output_rules(spec), *spec.facts, spec.wish, writer.unit_rules(spec)])
    out["sections"] = [{k: s[k] for k in ("id", "file", "tokens")} for s in (registry.info(*key) for key in wanted)]
    out["dropped"] = lost
    out["tokens"] = budget.text_tokens(text) + math.ceil(pictures * IMAGE_TOKENS * engine.llm.image_factor)
    if out["tokens"] > room:
        out["warnings"].append("內容比 AI 可讀長度長，撰寫時會縮小圖片或省略部分內容")
    return out
