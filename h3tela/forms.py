"""The Draft: defaults, normalisation and small helpers around cards and prompt parts. Pure functions only.

Enum values that go back to the plugin stay in Simplified Chinese, byte for byte.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any

from . import numbers
from .errors import ApiError

WORKSPACES: tuple[str, ...] = ("multi", "replace", "fl", "t2v", "md", "pack", "story", "rfilm")
GENERATE: tuple[str, ...] = ("multi", "replace", "fl", "t2v")
MODES: tuple[str, ...] = ("multi", "replace", "fl", "t2v")
REF_MODES: tuple[str, ...] = ("multi", "replace")
CARD_COUNT: dict[str, int] = {"image": 9, "video": 3, "audio": 3}
CARD_KEYS: tuple[str, ...] = tuple(f"{kind}:{n}" for kind, top in CARD_COUNT.items() for n in range(1, top + 1))
SLOT_BASE: dict[str, int] = {"image": 0, "video": 9, "audio": 12}
TAG_KIND: dict[str, str] = {"Picture": "image", "Video": "video", "Audio": "audio"}

PRESETS: dict[str, tuple[str, ...]] = {
    "multi": ("remake", "pika6", "turbo8", "default", "std25"),
    "replace": ("remake", "pika6", "turbo8", "default", "std25"),
    "fl": ("turbo8", "std25", "default"),
    "t2v": ("turbo8", "std25", "default"),
}
AUDIO: dict[str, tuple[str, ...]] = {
    "multi": ("forced", "generate", "none"), "replace": ("forced", "generate", "none"),
    "fl": ("generate", "none"), "t2v": ("generate", "none"),
}
MULTISTEP: tuple[str, ...] = ("res_multistep", "dpmpp_2m", "dpmpp_2m_sde", "er_sde", "dpmpp_3m_sde")
RATIO_VALUES: tuple[str, ...] = ("auto", *numbers.RATIOS, "custom")
VIDEO_SIZES: tuple[str, ...] = ("原始", "匹配参考图", "360P", "480P", "540P", "640P", "720P")
ROLES: dict[str, tuple[str, ...]] = {
    "image": ("", "person", "face", "sheet", "scene", "object", "style", "storyboard", "other"),
    "video": ("", "source", "motion", "other"),
    "audio": ("", "song", "speech", "timbre", "other"),
}
LOOK_TEXT: tuple[str, ...] = ("who", "hair", "hairColor", "top", "bottom", "acc", "other",
                              "place", "time", "weather", "light", "mood", "envOther")
LOOK_ENV: tuple[str, ...] = ("place", "time", "weather", "light", "mood", "envOther")
LOOK_PERSON: tuple[str, ...] = tuple(k for k in LOOK_TEXT if k not in LOOK_ENV)
MAX_SEED = 4294967295
DEFAULT_PREFIX = "EasyH3_TelaStudio/video"
PART_SEP = "\n\n||\n\n"


def _r(low: float, high: float, step: float, *, blank: bool = False, whole: bool = False,
       values: list[Any] | None = None) -> dict[str, Any]:
    return {"min": low, "max": high, "step": step, "blank": blank, "whole": whole, "values": values}


# path in the form -> allowed numbers; also sent to the page with the catalog
RANGES: dict[str, dict[str, Any]] = {
    "form.steps": _r(1, 200, 1, blank=True, whole=True),
    "form.cfg": _r(1, 20, 0.1, blank=True),
    "form.shift_v": _r(0.1, 100, 0.5, blank=True),
    "form.shift_a": _r(0.1, 100, 0.5, blank=True),
    "form.seconds": _r(0.5, 3600, 0.5),
    "form.side": _r(480, 1088, 1, whole=True, values=list(numbers.SIDES)),
    "form.cw": _r(256, 4096, 32, whole=True),
    "form.ch": _r(256, 4096, 32, whole=True),
    "form.first": _r(0, 9, 1, whole=True),
    "form.last": _r(0, 9, 1, whole=True),
    "form.face.depth": _r(1, 6, 1, whole=True),
    "form.face.mask": _r(60, 300, 5, whole=True),
    "form.face.up": _r(-50, 50, 1, whole=True),
    "form.window.frames": _r(22, 1450, 17, whole=True),
    "form.window.overlap": _r(0, 400, 17, whole=True),
    "form.inpaint.grow": _r(0, 256, 1, whole=True),
    "form.inpaint.feather": _r(0, 256, 1, whole=True),
    "form.inpaint.denoise": _r(0.05, 1, 0.05),
    "form.cn.strength": _r(0, 3, 0.05),
    "form.cn.start": _r(0, 1, 0.05),
    "form.cn.end": _r(0, 1, 0.05),
    "form.up.scale": _r(1, 4, 0.25),
    "form.up.s1": _r(1, 200, 1, blank=True, whole=True),
    "form.up.s2": _r(1, 50, 1, whole=True),
    "form.up.denoise": _r(0.05, 1, 0.05),
    "form.up.detail": _r(0, 1, 0.05, blank=True),
    "form.up.interval": _r(1, 120, 1, blank=True, whole=True),
    "form.up.tile": _r(0, 2048, 64, whole=True),
    "form.output.crf": _r(0, 51, 1, whole=True),
    "form.refmods.strength": _r(0, 1, 0.05),
    "form.refmods.copies": _r(1, 10, 1, whole=True),
    "form.dials.strength": _r(-5, 5, 0.1),
    "loras.strength": _r(-10, 10, 0.05),
    "seed.value": _r(0, MAX_SEED, 1, whole=True),
    "cards.opts.fps": _r(0, 120, 1),
    "ai.retries": _r(0, 2, 1, whole=True),
}

_FORM: dict[str, Any] = {
    "mode": "replace", "prompt": "", "neg": "", "auto_fill": True, "fill_lang": "zh", "looks": {},
    "md": {"text": "", "path": "", "name": "", "start": "顺序生成", "numbers": "1", "edits": {}, "merge": True,
           "render": "whole"},
    "preset": "turbo8", "sampler": "", "steps": "", "cfg": "", "shift_v": "", "shift_a": "",
    "follow": True, "seconds": 5, "ratio": "auto", "side": 736, "cw": 1280, "ch": 720,
    "audio": "forced", "first": 1, "last": 0, "ref_size": "match", "face_blur": "关",
    "face": {"mode": "off", "depth": 6, "region": "head", "mask": 130, "up": -10},
    "window": {"on": False, "frames": 141, "overlap": 39, "blend": "warmup"},
    "inpaint": {"on": False, "mask": "", "invert": False, "grow": 0, "feather": 0, "denoise": 1, "facefix": False},
    "cn": {"on": False, "file": "", "src": "edges", "strength": 1, "start": 0, "end": 1},
    "up": {"mode": "", "file": "", "scale": 1.5, "how": "split", "s1": "", "s2": 1, "denoise": 0.55,
           "pixel": "relayvsr-x2", "detail": "", "interval": "", "cfix": "lab", "tile": 0},
    "refmods": [], "dials": [], "engine": {"vae_dec": "auto"},
    "output": {"save": True, "prefix": DEFAULT_PREFIX, "crf": 19, "compare": False},
    "release_vram": False,
}
_PER_WS: dict[str, dict[str, Any]] = {
    "multi": {"mode": "multi"},
    "replace": {"mode": "replace"},
    "fl": {"mode": "fl", "audio": "generate", "first": 1, "last": 0},
    "t2v": {"mode": "t2v", "audio": "generate", "ratio": "16:9", "first": 0},
    "md": {"mode": "multi", "audio": "generate", "auto_fill": False},
    "pack": {"mode": "multi", "auto_fill": False},
    "story": {"mode": "multi", "audio": "generate", "ratio": "16:9"},
    "rfilm": {"mode": "replace"},
}
_STORY: dict[str, Any] = {
    "text": "", "title": "", "visual": "", "narrative": "", "genre": "", "release": "single", "auto": ["style"],
    "seconds": 60, "shots": 0, "style": "", "dialogue": "locked",
    "custom": {k: {"label": "", "detail": ""} for k in ("visual", "narrative", "genre")},
}
_RFILM: dict[str, Any] = {"long_take": "segment", "merge_short": True}
_AI: dict[str, Any] = {
    "profile": "auto", "wish": "", "lang": "zh", "dance": False, "mouth": "source", "dialogue": "none", "lines": [],
    "looks_in_text": True, "retries": 2, "background": "",
}
_STAMP: dict[str, Any] = {
    "job": "", "profile": "", "skill": "", "version": "", "mode": "", "remake": False, "cards": [], "trim": [0, 0],
    "frames": 0, "windows": 1, "audio": "", "ratio": "", "prompt_sha": "", "wish_sha": "", "ask_sha": "",
}
_INFO: dict[str, Any] = {"kind": "", "ext": "", "size": 0, "w": 0, "h": 0, "duration": 0, "fps": 0, "frames": 0,
                         "has_audio": False, "ratio": ""}


_LABELS: dict[str, str] = {
    "form.steps": "步數", "form.cfg": "CFG", "form.shift_v": "Shift 影像", "form.shift_a": "Shift 聲音",
    "form.seconds": "時長", "form.side": "短邊", "form.cw": "自訂寬", "form.ch": "自訂高", "form.first": "首幀圖片",
    "form.last": "尾幀圖片", "form.face.depth": "白模強度", "form.face.mask": "白模範圍", "form.face.up": "白模上下位置",
    "form.window.frames": "窗口長度", "form.window.overlap": "窗口重疊", "form.inpaint.grow": "遮罩擴張",
    "form.inpaint.feather": "遮罩羽化", "form.inpaint.denoise": "重繪強度", "form.cn.strength": "ControlNet 強度",
    "form.cn.start": "ControlNet 開始", "form.cn.end": "ControlNet 結束", "form.up.scale": "放大倍率",
    "form.up.s1": "第一段步數", "form.up.s2": "第二段步數", "form.up.denoise": "二採重繪強度", "form.up.detail": "細節強度",
    "form.up.interval": "關鍵幀間隔", "form.up.tile": "分塊大小", "form.output.crf": "畫質 CRF", "form.refmods": "RefMod",
    "form.dials": "Dial", "loras": "LoRA", "seed.value": "種子", "cards": "素材", "ai.retries": "重試次數", "film.picks": "選取的分鏡",
}


def label(field: str) -> str:
    """Name of a field for messages: 「步數」, 「LoRA 第 2 列」, 「圖片 3」."""
    if field in _LABELS:
        return f"「{_LABELS[field]}」"
    head, _, tail = field.rpartition(".")
    if head in _LABELS and tail.isdigit():
        return f"「{_LABELS[head]} 第 {int(tail) + 1} 列」"
    if head == "cards" and tail in CARD_KEYS:
        return f"「{card_name(tail)}」"
    return f"「{field}」"


def card_name(key: str) -> str:
    kind, number = card_of(key)
    return {"image": "圖片", "video": "影片", "audio": "音訊"}[kind] + f" {number}"


# ---------------------------------------------------------------- readers with a clear error

def _bad(field: str, text: str) -> ApiError:
    return ApiError(400, "bad_field", text, {"field": field})


def _dict(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _bad(field, f"{label(field)}的格式不對")
    return value


def _list(value: Any, field: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise _bad(field, f"{label(field)}的格式不對")
    return value


def _text(value: Any, field: str, default: str = "", limit: int = 0) -> str:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _bad(field, f"{label(field)}要是文字")
    text = str(value).replace("\x00", "")
    # a lone surrogate cannot be written as UTF-8 and would break the file and the request
    text = text.encode("utf-8", "replace").decode("utf-8") if any("\ud800" <= c <= "\udfff" for c in text) else text
    return text[:limit] if limit else text


def _bool(value: Any, default: bool, field: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    raise _bad(field, f"{label(field)}要是開或關")


def _tidy(value: float) -> int | float:
    """Whole numbers as int, others with at most 6 decimals, so that equal settings give equal JSON."""
    value = round(float(value), 6)
    return int(value) if value == int(value) else value


def read_number(value: Any, field: str) -> int | float | None:
    """A finite number, None for a blank; ApiError bad_field for anything else."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            raise _bad(field, f"{label(field)}要是數字") from None
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise _bad(field, f"{label(field)}要是數字")
    except OverflowError:                            # a whole number with hundreds of digits
        raise _bad(field, f"{label(field)}要是數字") from None
    return value


def _num(value: Any, default: Any, rule: str, field: str | None = None) -> Any:
    spec = RANGES[rule]
    number = read_number(value, field or rule)
    if number is None:
        return "" if spec["blank"] else default
    number = min(spec["max"], max(spec["min"], number))
    return int(round(number)) if spec["whole"] else _tidy(number)


def _pick(value: Any, allowed: tuple[str, ...], default: str, field: str) -> str:
    text = _text(value, field, default)
    return text if text in allowed else default


# ---------------------------------------------------------------- defaults

def default_draft(ws: str) -> dict[str, Any]:
    """A complete empty draft of a workspace."""
    if ws not in WORKSPACES:
        raise _bad("ws", "沒有這個工作區")
    form = copy.deepcopy(_FORM)
    form.update(copy.deepcopy(_PER_WS[ws]))
    form["md"]["render"] = "blocks"
    film_in = copy.deepcopy(_STORY) if ws == "story" else copy.deepcopy(_RFILM) if ws == "rfilm" else None
    return {
        "schema": 1, "ws": ws, "title": "", "form": form,
        "models": {"checkpoint": "", "text_encoder": "自动", "vae_encode": "自动", "spark": "开"},
        "loras": [], "recipe": "", "must": True, "triggers": True,
        "seed": {"mode": "random", "value": 42}, "cards": {},
        "film": {"picks": None, "join": "auto", "sound": "auto", "cut": True},
        "pack": {"id": "", "lang": "zh", "transitions": {}},
        "ai": copy.deepcopy(_AI), "film_in": film_in, "stamp": None,
    }


def default_card() -> dict[str, Any]:
    return {"file": {"src": "asset", "path": ""}, "name": "", "info": dict(_INFO), "trim": [0, 0], "opts": None,
            "role": "", "person": "", "desc": "", "no_bg": False, "gone": False}


# ---------------------------------------------------------------- normalise

def normalize(draft: dict[str, Any], ws: str | None = None) -> dict[str, Any]:
    """A complete draft: missing keys filled, unknown ones dropped, numbers clamped.

    Raises ApiError bad_field for values of a wrong type. Pure and idempotent.
    """
    draft = _dict(draft, "draft")
    ws = ws or _text(draft.get("ws"), "ws")
    if ws not in WORKSPACES:
        raise _bad("ws", "沒有這個工作區")
    out = default_draft(ws)
    out["title"] = _text(draft.get("title"), "title", "", 120)
    out["form"] = _form(_dict(draft.get("form"), "form"), ws, out["form"])

    models = _dict(draft.get("models"), "models")
    out["models"] = {
        "checkpoint": _text(models.get("checkpoint"), "models.checkpoint", "", 1000),
        "text_encoder": _text(models.get("text_encoder"), "models.text_encoder", "", 1000) or "自动",
        "vae_encode": _pick(models.get("vae_encode"), ("自动", "int8", "fp16"), "自动", "models.vae_encode"),
        "spark": _pick(models.get("spark"), ("开", "关"), "开", "models.spark"),
    }
    for index, row in enumerate(_list(draft.get("loras"), "loras")[:50]):
        field = f"loras.{index}"
        row = _dict(row, field)
        out["loras"].append({"on": _bool(row.get("on"), True, field), "lora": _text(row.get("lora"), field, "", 1000),
                             "strength": _num(row.get("strength"), 1, "loras.strength", field)})
    out["recipe"] = _text(draft.get("recipe"), "recipe", "", 64)
    out["must"] = _bool(draft.get("must"), True, "must")
    out["triggers"] = _bool(draft.get("triggers"), True, "triggers")
    seed = _dict(draft.get("seed"), "seed")
    out["seed"] = {"mode": _pick(seed.get("mode"), ("random", "fixed", "inc", "dec"), "random", "seed.mode"),
                   "value": _num(seed.get("value"), 42, "seed.value")}
    cards = _dict(draft.get("cards"), "cards")
    out["cards"] = {key: _card(cards[key], key) for key in CARD_KEYS if cards.get(key) is not None}
    out["film"] = _film(_dict(draft.get("film"), "film"))
    pack = _dict(draft.get("pack"), "pack")
    changes = _dict(pack.get("transitions"), "pack.transitions")
    out["pack"] = {"id": _text(pack.get("id"), "pack.id", "", 64),
                   "lang": _pick(pack.get("lang"), ("zh", "en"), "zh", "pack.lang"),
                   "transitions": {str(k)[:200]: v for k, v in changes.items() if v in ("硬切", "接续")}}
    out["ai"] = _ai(_dict(draft.get("ai"), "ai"))
    if ws == "story":
        out["film_in"] = _story(_dict(draft.get("film_in"), "film_in"))
    elif ws == "rfilm":
        given = _dict(draft.get("film_in"), "film_in")
        out["film_in"] = {"long_take": _pick(given.get("long_take"), ("segment", "split"), "segment", "film_in.long_take"),
                          "merge_short": _bool(given.get("merge_short"), True, "film_in.merge_short")}
    out["stamp"] = _stamp(draft.get("stamp"))
    return out


def _mode(value: Any, ws: str) -> str:
    fixed = {"multi": "multi", "replace": "replace", "fl": "fl", "t2v": "t2v", "rfilm": "replace"}
    if ws in fixed:
        return fixed[ws]
    allowed = {"story": ("multi", "t2v"), "pack": REF_MODES}.get(ws, MODES)
    return _pick(value, allowed, "multi", "form.mode")


def _card_ref(value: Any, field: str, default: str, extra: tuple[str, ...] = ()) -> str:
    text = _text(value, field, default)
    if text in extra:
        return text
    return text if text in CARD_KEYS and not text.startswith("audio") else default


def _form(given: dict[str, Any], ws: str, base: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    mode = out["mode"] = _mode(given.get("mode"), ws)
    out["prompt"] = _text(given.get("prompt"), "form.prompt")
    out["neg"] = _text(given.get("neg"), "form.neg")
    out["auto_fill"] = _bool(given.get("auto_fill"), base["auto_fill"], "form.auto_fill")
    out["fill_lang"] = _pick(given.get("fill_lang"), ("zh", "en"), "zh", "form.fill_lang")
    out["looks"] = _looks(_dict(given.get("looks"), "form.looks"))

    md = _dict(given.get("md"), "form.md")
    out["md"]["render"] = _pick(md.get("render"), ("whole", "blocks"), "blocks", "form.md.render")
    if ws == "md":
        out["md"]["text"] = _text(md.get("text"), "form.md.text")
        out["md"]["name"] = _text(md.get("name"), "form.md.name", "", 200)
        edits = _dict(md.get("edits"), "form.md.edits")
        pairs = sorted((int(str(k)), _text(v, "form.md.edits")) for k, v in edits.items()
                       if re.fullmatch(r"[1-9]\d{0,4}", str(k)))
        out["md"]["edits"] = {str(n): text for n, text in pairs if text.strip()}      # an empty edit means: use the md

    audio = given.get("audio", base["audio"])
    fallback = AUDIO[mode][0]
    out["audio"] = _pick(audio, AUDIO[mode], base["audio"] if audio is None and base["audio"] in AUDIO[mode] else fallback,
                         "form.audio")
    out["preset"] = _pick(given.get("preset"), PRESETS[mode], "turbo8", "form.preset")
    sampler = _text(given.get("sampler"), "form.sampler")
    out["sampler"] = sampler if re.fullmatch(r"[A-Za-z0-9_]{1,40}", sampler) else ""
    for key in ("steps", "cfg", "shift_v", "shift_a"):
        out[key] = _num(given.get(key), "", f"form.{key}")
    out["follow"] = _bool(given.get("follow"), True, "form.follow")
    for key in ("seconds", "first", "last"):
        out[key] = _num(given.get(key), base[key], f"form.{key}")
    out["ratio"] = _pick(given.get("ratio"), RATIO_VALUES, base["ratio"], "form.ratio")
    side = _num(given.get("side"), 736, "form.side")
    out["side"] = side if side in numbers.SIDES else numbers.DEFAULT_SIDE
    out["cw"] = _num(given.get("cw"), 1280, "form.cw")
    out["ch"] = _num(given.get("ch"), 720, "form.ch")
    out["ref_size"] = _pick(given.get("ref_size"), ("match", "max"), "match", "form.ref_size")
    out["face_blur"] = "关"

    face = _dict(given.get("face"), "form.face")
    out["face"] = {"mode": _pick(face.get("mode"), ("off", "white"), "off", "form.face.mode"),
                   "depth": _num(face.get("depth"), 6, "form.face.depth"),
                   "region": _pick(face.get("region"), ("head", "face"), "head", "form.face.region"),
                   "mask": _num(face.get("mask"), 130, "form.face.mask"), "up": _num(face.get("up"), -10, "form.face.up")}
    win = _dict(given.get("window"), "form.window")
    out["window"] = {"on": _bool(win.get("on"), False, "form.window.on"),
                     "frames": _num(win.get("frames"), 141, "form.window.frames"),
                     "overlap": _num(win.get("overlap"), 39, "form.window.overlap"),
                     "blend": _pick(win.get("blend"), ("warmup", "pin", "auto"), "warmup", "form.window.blend")}
    paint = _dict(given.get("inpaint"), "form.inpaint")
    out["inpaint"] = {"on": _bool(paint.get("on"), False, "form.inpaint.on"),
                      "mask": _card_ref(paint.get("mask"), "form.inpaint.mask", ""),
                      "invert": _bool(paint.get("invert"), False, "form.inpaint.invert"),
                      "grow": _num(paint.get("grow"), 0, "form.inpaint.grow"),
                      "feather": _num(paint.get("feather"), 0, "form.inpaint.feather"),
                      "denoise": _num(paint.get("denoise"), 1, "form.inpaint.denoise"),
                      "facefix": _bool(paint.get("facefix"), False, "form.inpaint.facefix")}
    cn = _dict(given.get("cn"), "form.cn")
    out["cn"] = {"on": _bool(cn.get("on"), False, "form.cn.on"), "file": _text(cn.get("file"), "form.cn.file", "", 1000),
                 "src": _card_ref(cn.get("src"), "form.cn.src", "edges", ("edges",)),
                 "strength": _num(cn.get("strength"), 1, "form.cn.strength"),
                 "start": _num(cn.get("start"), 0, "form.cn.start"), "end": _num(cn.get("end"), 1, "form.cn.end")}
    out["up"] = _up(_dict(given.get("up"), "form.up"))
    for index, row in enumerate(_list(given.get("refmods"), "form.refmods")[:50]):
        row = _dict(row, f"form.refmods.{index}")
        file = _text(row.get("file"), f"form.refmods.{index}", "", 1000)
        out["refmods"].append({"file": file, "name": _text(row.get("name"), f"form.refmods.{index}", "", 200) or _stem(file),
                               "strength": _num(row.get("strength"), 1, "form.refmods.strength", f"form.refmods.{index}"),
                               "copies": _num(row.get("copies"), 1, "form.refmods.copies", f"form.refmods.{index}")})
    for index, row in enumerate(_list(given.get("dials"), "form.dials")[:50]):
        row = _dict(row, f"form.dials.{index}")
        out["dials"].append({"file": _text(row.get("file"), f"form.dials.{index}", "", 1000),
                             "strength": _num(row.get("strength"), 1, "form.dials.strength", f"form.dials.{index}"),
                             "hold": _bool(row.get("hold"), False, f"form.dials.{index}")})
    engine = _dict(given.get("engine"), "form.engine")
    out["engine"] = {"vae_dec": _pick(engine.get("vae_dec"), ("auto", "int8", "int4"), "auto", "form.engine.vae_dec")}
    save = _dict(given.get("output"), "form.output")
    out["output"] = {"save": _bool(save.get("save"), True, "form.output.save"),
                     "prefix": _text(save.get("prefix"), "form.output.prefix", "", 300).strip() or DEFAULT_PREFIX,
                     "crf": _num(save.get("crf"), 19, "form.output.crf"),
                     "compare": _bool(save.get("compare"), False, "form.output.compare")}
    out["release_vram"] = _bool(given.get("release_vram"), False, "form.release_vram")
    return out


def _stem(file: str) -> str:
    return re.split(r"[\\/]", file)[-1].rsplit(".", 1)[0]


def _up(up: dict[str, Any]) -> dict[str, Any]:
    tile = _num(up.get("tile"), 0, "form.up.tile")
    pixel = _text(up.get("pixel"), "form.up.pixel", "relayvsr-x2")
    return {"mode": _pick(up.get("mode"), ("", "latent", "pixel"), "", "form.up.mode"),
            "file": _text(up.get("file"), "form.up.file", "", 1000),
            "scale": _num(up.get("scale"), 1.5, "form.up.scale"),
            "how": _pick(up.get("how"), ("split", "refine", "plain"), "split", "form.up.how"),
            "s1": _num(up.get("s1"), "", "form.up.s1"), "s2": _num(up.get("s2"), 1, "form.up.s2"),
            "denoise": _num(up.get("denoise"), 0.55, "form.up.denoise"),
            "pixel": pixel if re.fullmatch(r"[a-z0-9-]{1,40}", pixel) else "relayvsr-x2",
            "detail": _num(up.get("detail"), "", "form.up.detail"),
            "interval": _num(up.get("interval"), "", "form.up.interval"),
            "cfix": _pick(up.get("cfix"), ("lab", "wavelet", "adain", "off"), "lab", "form.up.cfix"),
            "tile": 0 if tile <= 0 else max(256, tile)}


def _looks(given: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for n in range(1, CARD_COUNT["image"] + 1):
        raw = given.get(str(n))
        if raw is None:
            continue
        raw = _dict(raw, f"form.looks.{n}")
        look: dict[str, Any] = {}
        for key in LOOK_TEXT:
            text = re.sub(r"[<>()（）]", "", re.sub(r"\s*[\r\n]+\s*", " ", _text(raw.get(key), f"form.looks.{n}"))).strip()[:80]
            if text:
                look[key] = text
        if raw.get("scene") is not None and n > 1:
            scene = _bool(raw.get("scene"), False, f"form.looks.{n}")
            if look or not scene:
                look["scene"] = scene
        if look:
            out[str(n)] = look
    return out


def _file_ref(value: Any, field: str) -> dict[str, str]:
    ref = _dict(value, field)
    src, path = ref.get("src"), ref.get("path")
    if src not in ("asset", "output") or not isinstance(path, str) or not path.strip():
        raise _bad(field, "素材卡只能用已上傳的素材或 ComfyUI 的輸出檔")
    return {"src": src, "path": path}


def _info(value: Any, kind: str, field: str) -> dict[str, Any]:
    given = _dict(value, field)
    out = dict(_INFO)
    out["kind"] = kind
    for key in ("ext", "ratio"):
        out[key] = _text(given.get(key), field, "", 20)
    for key in ("size", "w", "h", "frames"):
        out[key] = max(0, int(read_number(given.get(key), field) or 0))
    for key in ("duration", "fps"):
        out[key] = _tidy(max(0.0, float(read_number(given.get(key), field) or 0)))
    out["has_audio"] = _bool(given.get("has_audio"), False, field)
    return out


def _seconds(value: Any, field: str) -> int | float:
    return _tidy(round(max(0.0, float(read_number(value, field) or 0)), 3))


def _card(value: Any, key: str) -> dict[str, Any]:
    field = f"cards.{key}"
    kind = key.split(":")[0]
    given = _dict(value, field)
    out = default_card()
    out["file"] = _file_ref(given.get("file"), field)
    out["name"] = _text(given.get("name"), field, "", 260)
    out["info"] = _info(given.get("info"), kind, field)
    trim = _list(given.get("trim"), field) or [0, 0]
    if len(trim) != 2:
        raise _bad(field, "截取範圍要有開始和結束兩個數字")
    if kind != "image":
        out["trim"] = [_seconds(trim[0], field), _seconds(trim[1], field)]
    if kind == "video" and given.get("opts") is not None:
        opts = _dict(given.get("opts"), field)
        out["opts"] = {"fps": _num(opts.get("fps"), 24, "cards.opts.fps", field),
                       "size": _pick(opts.get("size"), VIDEO_SIZES, "720P", field)}
    out["role"] = _pick(given.get("role"), ROLES[kind], "", field)
    person = _text(given.get("person"), field)
    out["person"] = person if kind == "image" and re.fullmatch(r"[A-I]", person) else ""
    out["desc"] = _text(given.get("desc"), field, "", 2000)
    out["no_bg"] = _bool(given.get("no_bg"), False, field) if kind == "image" else False
    out["gone"] = _bool(given.get("gone"), False, field)
    return out


def _film(given: dict[str, Any]) -> dict[str, Any]:
    picks = given.get("picks")
    if picks is not None:
        found = [read_number(x, "film.picks") for x in _list(picks, "film.picks")]
        picks = sorted({int(x) for x in found if x is not None and x >= 1})
    sound = _text(given.get("sound"), "film.sound", "auto")
    if sound not in ("auto", "keep", "source") and not (sound.startswith("card:") and sound[5:] in CARD_KEYS
                                                       and sound[5:].startswith("audio")):
        sound = "auto"
    return {"picks": picks, "join": _pick(given.get("join"), ("auto", "plugin", "own", "none"), "auto", "film.join"),
            "sound": sound, "cut": _bool(given.get("cut"), True, "film.cut")}


def _ai(given: dict[str, Any]) -> dict[str, Any]:
    profile = _text(given.get("profile"), "ai.profile", "auto")
    lines = []
    for index, row in enumerate(_list(given.get("lines"), "ai.lines")[:200]):
        row = _dict(row, f"ai.lines.{index}")
        lines.append({"speaker": _text(row.get("speaker"), "ai.lines", "", 80), "text": _text(row.get("text"), "ai.lines", "", 2000),
                      "lang": _text(row.get("lang"), "ai.lines", "", 40) or "Chinese"})
    return {"profile": profile if re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", profile) else "auto",
            "wish": _text(given.get("wish"), "ai.wish", "", 20000), "lang": _pick(given.get("lang"), ("zh", "en"), "zh", "ai.lang"),
            "dance": _bool(given.get("dance"), False, "ai.dance"),
            "mouth": _pick(given.get("mouth"), ("source", "closed"), "source", "ai.mouth"),
            "dialogue": _pick(given.get("dialogue"), ("none", "free", "locked"), "none", "ai.dialogue"), "lines": lines,
            "looks_in_text": _bool(given.get("looks_in_text"), True, "ai.looks_in_text"),
            "retries": _num(given.get("retries"), 2, "ai.retries"), "background": _text(given.get("background"), "ai.background", "", 2000)}


def _story(given: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(_STORY)
    out["text"] = _text(given.get("text"), "film_in.text")
    out["title"] = _text(given.get("title"), "film_in.title", "", 120)
    for key in ("visual", "narrative", "genre", "style"):
        out[key] = _text(given.get(key), f"film_in.{key}", "", 80)
    out["release"] = _text(given.get("release"), "film_in.release", "", 80) or "single"
    if given.get("auto") is not None:
        names = _list(given["auto"], "film_in.auto")
        out["auto"] = [k for k in ("visual", "narrative", "genre", "release", "style") if k in names]
    out["seconds"] = _tidy(min(7200.0, max(1.0, float(read_number(given.get("seconds"), "film_in.seconds") or 60))))
    out["shots"] = int(min(500, max(0, read_number(given.get("shots"), "film_in.shots") or 0)))
    out["dialogue"] = _pick(given.get("dialogue"), ("locked", "free", "none"), "locked", "film_in.dialogue")
    custom = _dict(given.get("custom"), "film_in.custom")
    for key in out["custom"]:
        row = _dict(custom.get(key), f"film_in.custom.{key}")
        out["custom"][key] = {"label": _text(row.get("label"), "film_in.custom", "", 80),
                              "detail": _text(row.get("detail"), "film_in.custom", "", 4000)}
    return out


def _stamp(given: Any) -> dict[str, Any] | None:
    if given is None:
        return None
    given = _dict(given, "stamp")
    out = copy.deepcopy(_STAMP)
    for key in ("job", "profile", "skill", "version", "mode", "audio", "ratio", "prompt_sha", "wish_sha", "ask_sha"):
        out[key] = _text(given.get(key), "stamp", "", 200)
    out["remake"] = _bool(given.get("remake"), False, "stamp")
    marks = [_text(x, "stamp", "", 200) for x in _list(given.get("cards"), "stamp")[:50]]
    out["cards"] = [x for x in marks if re.fullmatch(r"(?:image|video|audio):\d+:[^:]*:[^:]*", x)]
    trim = (_list(given.get("trim"), "stamp") + [0, 0])[:2]
    out["trim"] = [_seconds(trim[0], "stamp"), _seconds(trim[1], "stamp")]
    out["frames"] = max(0, int(read_number(given.get("frames"), "stamp") or 0))
    out["windows"] = max(1, int(read_number(given.get("windows"), "stamp") or 1))
    return out


# ---------------------------------------------------------------- numbers outside their range

def number_problems(draft: Any) -> list[tuple[str, str]]:
    """(field, text) of numbers in a raw draft that `normalize` would refuse or change."""
    out: list[tuple[str, str]] = []
    if not isinstance(draft, dict):
        return out

    def look(value: Any, rule: str, field: str) -> None:
        spec = RANGES[rule]
        try:
            number = read_number(value, field)
        except ApiError:
            out.append((field, f"{label(field)}不是數字"))
            return
        if number is not None and not spec["min"] <= number <= spec["max"]:
            out.append((field, f"{label(field)}要在 {spec['min']} 到 {spec['max']} 之間"))

    form = draft.get("form") if isinstance(draft.get("form"), dict) else {}
    for path in RANGES:
        parts = path.split(".")
        if parts[0] != "form" or parts[1] in ("refmods", "dials", "cw", "ch", "side"):
            continue
        node: Any = form
        for part in parts[1:]:
            node = node.get(part) if isinstance(node, dict) else None
        look(node, path, path)
    if form.get("ratio") == "custom":
        look(form.get("cw"), "form.cw", "form.cw")
        look(form.get("ch"), "form.ch", "form.ch")
    for name, keys in (("refmods", ("strength", "copies")), ("dials", ("strength",))):
        rows = form.get(name) if isinstance(form.get(name), list) else []
        for index, row in enumerate(rows):
            for key in keys if isinstance(row, dict) else ():
                look(row.get(key), f"form.{name}.{key}", f"form.{name}.{index}")
    for index, row in enumerate(draft["loras"] if isinstance(draft.get("loras"), list) else []):
        if isinstance(row, dict):
            look(row.get("strength"), "loras.strength", f"loras.{index}")
    seed = draft.get("seed")
    if isinstance(seed, dict):
        look(seed.get("value"), "seed.value", "seed.value")
    return out


# ---------------------------------------------------------------- prompt parts and cards

def split_parts(prompt: str) -> list[str]:
    """Parts of a prompt for windows. The separator is `||` with white space on both sides."""
    parts = [part.strip() for part in re.split(r"\s\|\|\s", str(prompt or "").strip())]
    return [part for part in parts if part]


def join_parts(parts: list[str]) -> str:
    return PART_SEP.join(part.strip() for part in parts if part.strip())


def card_of(key: str) -> tuple[str, int]:
    kind, _, number = key.partition(":")
    return kind, int(number)


def slot_of(key: str) -> int:
    """Slot of a card in `studio_media`."""
    kind, number = card_of(key)
    return SLOT_BASE[kind] + number


def tag_of(key: str) -> str:
    """`<Picture 2>` for `image:2`."""
    kind, number = card_of(key)
    name = {"image": "Picture", "video": "Video", "audio": "Audio"}[kind]
    return f"<{name} {number}>"


_TAG = re.compile(r"<\s*(Picture|Video|Audio)\s*(\d+)\s*>", re.I)


def plain_tags(text: str) -> str:
    """`<picture3>` as `<Picture 3>`: the plugin gives no other spelling the number tela knows the card by."""
    return _TAG.sub(lambda m: f"<{m[1].capitalize()} {int(m[2])}>", str(text or ""))


def tags_in(text: str) -> list[str]:
    """Card keys of the tags a text uses, in order, each once."""
    found: list[str] = []
    for name, number in _TAG.findall(str(text or "")):
        key = f"{TAG_KIND[name.capitalize()]}:{int(number)}"
        if key not in found:
            found.append(key)
    return found


def _tenth(seconds: float) -> float:
    """The plugin reads trims without video options in steps of 0.1 s."""
    return math.floor(seconds * 10 + 0.5) / 10


def trim_text(trim: list[float]) -> str:
    """"00:02:500-00:07:000", or "" for the whole file. End 0 = to the end."""
    start, end = float(trim[0]), float(trim[1])
    return "" if start <= 0 and end <= 0 else f"{numbers.clock(start)}-{numbers.clock(end)}"


def is_whole(card: dict[str, Any]) -> bool:
    return card["trim"][0] <= 0 and card["trim"][1] <= 0


def video_opts(card: dict[str, Any]) -> dict[str, Any] | None:
    """The plugin's options of a video card; None when the card is sent as it is."""
    if is_whole(card) and card["opts"] is None:
        return None
    opts = card["opts"] or {"fps": 24, "size": "720P"}
    rate = float(opts["fps"]) or float(card["info"].get("fps") or 0) or 24.0
    start, end = card["trim"]
    skip = int(round(start * rate))
    cap = max(1, int(round(end * rate)) - skip) if end > 0 else 0
    return {"fps": opts["fps"], "size": opts["size"], "skip": skip, "cap": cap}


def range_of(card: dict[str, Any]) -> tuple[float, float]:
    """Real start and end of a card in seconds of its file, as the plugin will read it."""
    total = float(card["info"].get("duration") or 0)
    opts = video_opts(card) if card["info"].get("kind") == "video" else None
    if opts:
        rate = float(opts["fps"]) or float(card["info"].get("fps") or 0) or 24.0
        start = opts["skip"] / rate
        end = start + opts["cap"] / rate if opts["cap"] else 0.0
    else:
        start, end = _tenth(card["trim"][0]), _tenth(card["trim"][1])
    if total > 0:
        start = min(start, total)
        end = min(end, total) if end > 0 else total
    return start, max(start, end)
