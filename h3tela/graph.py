"""From a Draft to the ComfyUI graph (architecture 8.1, contracts C3, C5, C6).

`resolve` works out what a draft really means: models, preset, cards that are sent, passes and windows.
`preflight` turns the same Plan into checks, `build` turns it into the graph, so both always agree.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from . import forms, loras, numbers
from .errors import ApiError

STUDIO, LOADER = "2", "7"
INPUT_FOLDER = "h3tela"
REMAKE_BLANK = ("sampler", "steps", "cfg", "shift_v", "shift_a")
_JOB_LINE = re.compile(r"(?m)^[ \t]*#[ \t]*webui-job:[^\r\n]*(?:\r\n|\r|\n)?")
# Only until the catalog has been read once: id -> (name, steps, accelerator)
_PRESET_FACTS = {"remake": ("Remake", 6, ""), "pika6": ("Pika Flex", 6, "pika"), "turbo8": ("Turbo", 8, "turbo"),
                 "std25": ("25", 25, ""), "default": ("tela", 0, "")}
REASONS = {
    "mask": "遮罩，不當參考圖", "control": "ControlNet 控制素材，不當參考", "canvas": "局部重繪的底片，不當參考影片",
    "remake_audio": "Remake 不使用音訊", "remake_video": "Remake 只用影片 1", "fl": "首尾幀模式只送選中的圖片",
    "t2v": "文生影片不送素材", "blocks": "選取的分鏡都沒有用到", "pack": "製作包使用自己的素材",
}


@dataclass
class Pass:
    """One render: the whole job, one md block or one pack shot."""
    n: int | None                                   # block or shot number, None for a single render
    mode: str
    frames: int
    seconds: float = 0.0                            # length asked for
    prompt: str = ""
    sent: list[str] = field(default_factory=list)   # cards that tela gets as references or frames
    written: list[str] = field(default_factory=list)
    audio: str = ""
    audio_reason: str = ""
    size: tuple[int, int] | None = None
    windows: list[dict[str, int]] = field(default_factory=list)
    windowed: bool = False
    by_segment: bool = False
    block: dict[str, Any] | None = None             # md block with the header defaults


@dataclass
class Plan:
    draft: dict[str, Any]
    ws: str
    mode: str
    kind: str                                       # single, blocks, whole, pack
    catalog: dict[str, Any] | None
    rows: list[dict[str, Any]]
    words: str
    checkpoint: str
    remake_model: bool                              # checkpoint or a stacked LoRA is a Viggle Remake one
    remake: bool                                    # and the mode uses it
    remake_edit: bool
    accels: list[str]
    preset: dict[str, Any]
    preset_id: str
    preset_loras: list[tuple[str, str | None]]      # (wanted, name in models/loras, "" missing, None unknown)
    aux: dict[str, str]                             # mask and control cards -> reason
    unsent: list[dict[str, str]]
    passes: list[Pass]
    doc: dict[str, Any] | None = None
    blocks: list[dict[str, Any]] = field(default_factory=list)
    picks: list[int] = field(default_factory=list)
    span: list[int] = field(default_factory=list)   # whole mode: first to last picked block
    pack: dict[str, Any] | None = None
    gone: dict[str, ApiError] = field(default_factory=dict)
    join: str = "none"
    sound: str = "keep"
    canvas_cut: int = 0                             # frames wanted when an inpaint canvas is too short for them

    @property
    def form(self) -> dict[str, Any]:
        return self.draft["form"]

    @property
    def cards(self) -> dict[str, dict[str, Any]]:
        return self.draft["cards"]

    @property
    def main(self) -> Pass | None:
        """The longest pass; `numbers` of the preflight describes it."""
        return max(self.passes, key=lambda p: p.frames, default=None)

    @property
    def windowed(self) -> bool:
        return any(p.windowed for p in self.passes)


@dataclass
class Built:
    prompt: dict[str, Any]
    studio_node: str
    loader_node: str
    md_text: str
    assets: list[str]
    hash: str
    profile: dict[str, Any]
    loras: list[dict[str, Any]]
    triggers: str


# ---------------------------------------------------------------- models

def _base(name: str) -> str:
    return re.split(r"[\\/]", str(name))[-1].lower()


def _exact(name: str, known: list[str]) -> str:
    """The list's own spelling of a file name, so that the graph holds the exact string."""
    if name in known:
        return name
    key = loras.file_key(name)
    return next((k for k in known if loras.file_key(k) == key), name)


def preset_facts(catalog: dict[str, Any] | None, mode: str, preset_id: str) -> dict[str, Any]:
    """The preset object of the catalog plus `steps_n` (0 = tela decides)."""
    modes = (catalog or {}).get("modes") or {}
    found = next((p for p in (modes.get(mode) or {}).get("presets") or [] if p.get("id") == preset_id), None)
    if found is None and preset_id == "remake":
        found = (catalog or {}).get("remake")
    if isinstance(found, dict):
        knots = str(found.get("knots") or "")
        return {**found, "steps_n": len(knots.split(",")) - 1 if knots else int(found.get("steps") or 0)}
    name, steps, accel = _PRESET_FACTS.get(preset_id, ("", 0, ""))
    facts: dict[str, Any] = {"id": preset_id, "name": name, "steps_n": steps, "cfg": 1}
    if accel and mode in forms.REF_MODES:
        facts["accel"] = accel
    return facts


# ---------------------------------------------------------------- cards

def _aux_cards(form: dict[str, Any], mode: str) -> dict[str, str]:
    """Cards used as mask or control picture: written to the graph, but no reference for tela."""
    out: dict[str, str] = {}
    if mode in forms.REF_MODES and form["inpaint"]["on"] and form["inpaint"]["mask"]:
        out[form["inpaint"]["mask"]] = REASONS["mask"]
    if form["cn"]["on"] and form["cn"]["src"] != "edges":
        out.setdefault(form["cn"]["src"], REASONS["control"])
    return out


def _cards_of(plan: Plan, mode: str, pictures: list[int] | None = None, video: bool = True
              ) -> tuple[list[str], list[str], dict[str, str]]:
    """(sent, written, unsent with reason) of one pass. `pictures` None = all."""
    form, have = plan.form, [k for k in forms.CARD_KEYS if k in plan.cards]
    have = [k for k in have if not (k.startswith("image") and pictures is not None and forms.card_of(k)[1] not in pictures)
            and not (k.startswith("video") and not video)]
    aux = {k: r for k, r in plan.aux.items() if k in have}
    why: dict[str, str] = {}
    sent: list[str] = []
    if mode in numbers.FRAME_MODES:
        chosen = {f"image:{form[k]}" for k in ("first", "last") if form[k]} if mode == "fl" else set()
        for key in have:
            if key in chosen:
                sent.append(key)
            else:
                why[key] = aux.get(key) or REASONS[mode]
        edges = ["video:1"] if form["cn"]["on"] and form["cn"]["src"] == "edges" and "video:1" in have else []
        written = [k for k in have if k in sent or k in aux or k in edges]
        return sent, written, why
    canvas, remake = form["inpaint"]["on"], plan.remake_model
    written = []
    for key in have:
        kind, number = forms.card_of(key)
        if key in aux:
            why[key] = aux[key]
            written.append(key)
        elif remake and kind == "audio":
            why[key] = REASONS["remake_audio"]
        elif remake and kind == "video" and number > 1:
            why[key] = REASONS["remake_video"]
        elif canvas and key == "video:1":
            why[key] = REASONS["canvas"]
            written.append(key)
        else:
            sent.append(key)
            written.append(key)
    return sent, written, why


def _audio_of(plan: Plan, mode: str, wanted: str, written: list[str]) -> tuple[str, str]:
    """The sound the plugin will really use, and why it differs from the choice (F056)."""
    if mode not in forms.REF_MODES or wanted != "forced":
        return wanted, ""
    videos = [k for k in written if k.startswith("video") and k not in plan.aux]
    audios = [k for k in written if k.startswith("audio")]
    guide = "video:1" in videos
    silent = guide and not plan.cards["video:1"]["info"].get("has_audio")
    if len(audios) > 1:
        return "generate", "放了多段音訊，無法使用原片聲音，改為生成聲音"
    if guide and len(videos) > 1 and not audios:
        return "generate", "有多段參考影片，不知道要用哪一段的聲音，改為生成聲音"
    if not guide and not audios:
        return "generate", "沒有影片 1 也沒有音訊，沒有原聲可用，改為生成聲音"
    if silent and not audios:
        return "generate", "影片 1 沒有聲音，改為生成聲音"
    if plan.form["inpaint"]["on"] and silent:
        return "generate", "局部重繪的底片沒有聲音，改為生成聲音"
    if plan.form["inpaint"]["on"] and plan.kind == "whole":
        return "generate", "局部重繪的整段輸出無法沿用原片聲音，改為生成聲音"
    return "forced", ""


def sent_audio(plan: Plan) -> str:
    """The sound to ask the plugin for.

    With the source sound of an inpainted clip the plugin sends tela the path of the clip, which tela's server refuses.
    The pass is rendered silent instead and chain.py puts the sound of the canvas on it, as the author's own page does.
    """
    form = plan.form
    if not form["inpaint"]["on"] or form["audio"] != "forced":
        return form["audio"]
    kept = plan.kind in ("single", "blocks") and any(p.frames and p.audio == "forced" for p in plan.passes)
    return "none" if kept else "generate"


def _aspect_of(plan: Plan, mode: str, written: list[str]) -> float | None:
    """Width / height that an automatic ratio follows."""
    if mode == "fl":
        info = (plan.cards.get(f"image:{plan.form['first']}") or {}).get("info") or {} if plan.form["first"] else {}
        return info["w"] / info["h"] if info.get("w") and info.get("h") else None
    if "video:1" not in written:
        return None
    card = plan.cards["video:1"]
    first = next((plan.cards[k]["info"] for k in written if k.startswith("image")), {})
    w, h = numbers.decoded_size(card["info"]["w"], card["info"]["h"], (card["opts"] or {}).get("size", "720P"),
                                (first.get("w") or 0) * (first.get("h") or 0))
    return w / h if w and h else None


# ---------------------------------------------------------------- passes

def _finish(plan: Plan, item: Pass, ratio: str, wanted_audio: str, segment: tuple[int, int] | None = None,
            force_window: bool = False) -> Pass:
    form, window = plan.form, plan.form["window"]
    item.audio, item.audio_reason = _audio_of(plan, item.mode, wanted_audio, item.written)
    item.size = numbers.size_for(ratio, form["side"], form["cw"], form["ch"], _aspect_of(plan, item.mode, item.written), item.mode)
    span = None
    if segment and item.frames > segment[0]:
        span, item.by_segment = segment, True
    elif (window["on"] or force_window) and item.frames > window["frames"]:
        span = (window["frames"], window["overlap"])
    item.windowed = span is not None
    item.windows = numbers.window_table(item.frames, *span) if span else \
        [{"start": 0, "end": item.frames, "new_start": 0, "new_end": item.frames}]
    return item


def canvas_frames(card: dict[str, Any]) -> int:
    """Frames at 24 fps from the start of the chosen range to the end of the file; 0 = unknown."""
    total, rate = float(card["info"].get("duration") or 0), float(card["info"].get("fps") or 0)
    if total <= 0:
        return 0
    spare = 0 if abs(rate - numbers.FPS) < 0.01 else 1                # resampling may lose the last one
    return max(1, int(total * numbers.FPS + 0.01) - spare - round(forms.range_of(card)[0] * numbers.FPS))


def _fit_canvas(plan: Plan, seconds: float) -> float:
    """tela refuses a canvas that is shorter than the render, whose length is rounded up to 17k+5.

    The range is read a little further when the file goes on, else the render becomes shorter.
    """
    card, form = plan.cards["video:1"], plan.form
    frames, have = numbers.frames_for(max(seconds, 0.01)), canvas_frames(card)
    if have and frames > have:
        plan.canvas_cut = frames
        frames = numbers.frames_within(have) or frames                # too short for any render: preflight blocks
    start, end = card["trim"]
    if end > 0:
        card["trim"] = [start, max(end, math.ceil((start + frames / numbers.FPS) * 1000) / 1000)]
    form["follow"], form["seconds"] = False, frames / numbers.FPS
    return form["seconds"]


def _single(plan: Plan) -> list[Pass]:
    form = plan.form
    sent, written, why = _cards_of(plan, plan.mode)
    plan.unsent = [{"card": k, "reason": r} for k, r in why.items()]
    seconds = float(form["seconds"])
    if plan.mode in forms.REF_MODES and form["follow"] and "video:1" in written:
        start, end = forms.range_of(plan.cards["video:1"])
        seconds = end - start or seconds
    seconds = min(seconds, numbers.MAX_FRAMES / numbers.FPS)
    if form["inpaint"]["on"] and "video:1" in written:
        seconds = _fit_canvas(plan, seconds)
    return [_finish(plan, Pass(None, plan.mode, numbers.frames_for(max(seconds, 0.01)), seconds, form["prompt"], sent, written),
                    form["ratio"], form["audio"])]


def _md_passes(plan: Plan) -> list[Pass]:
    from . import md

    form = plan.form
    plan.doc = md.parse(form["md"]["text"])
    plan.blocks = md.effective(plan.doc)
    total = len(plan.blocks)
    chosen = plan.draft["film"]["picks"]
    plan.picks = list(range(1, total + 1)) if chosen is None else [n for n in chosen if n <= total]
    if plan.doc["errors"] or not plan.picks:
        plan.unsent = []
        return []
    whole = form["md"]["render"] == "whole"
    plan.kind = "whole" if whole else "blocks"
    plan.span = list(range(min(plan.picks), max(plan.picks) + 1)) if whole else []
    edits = form["md"]["edits"]

    def text_of(block: dict[str, Any]) -> str:
        return str(edits.get(str(block["n"])) or "").strip() or block["prompt"]

    def mode_of(block: dict[str, Any]) -> str:
        return "replace" if block["mode"] == "swap" else plan.mode

    def audio_of(block: dict[str, Any], mode: str) -> str:
        if block["sound"] and mode in forms.REF_MODES:
            return "forced" if block["sound"] == "source" else "generate"
        return form["audio"] if form["audio"] in forms.AUDIO[mode] else forms.AUDIO[mode][0]

    def ratio_of(block: dict[str, Any]) -> str:
        return block["aspect"] if block["aspect"] in numbers.RATIOS else form["ratio"]

    passes: list[Pass] = []
    if whole:
        blocks = [plan.blocks[n - 1] for n in plan.span]
        first, last = blocks[0], blocks[-1]
        segment = md.segment_window(first["segment"])
        if segment:                                  # the plugin splits the prompts with the form's window (T22)
            form["window"]["frames"], form["window"]["overlap"] = segment
        form["window"]["on"] = True
        explicit = all(b["pictures"] is not None for b in blocks)
        pictures = sorted({n for b in blocks for n in b["pictures"]}) if explicit else None
        mode = mode_of(first)
        frames = numbers.round_frames(numbers.frame_at(last["end"]) - numbers.frame_at(first["start"]))
        sent, written, _ = _cards_of(plan, mode, pictures, first["video"])
        item = Pass(None, mode, frames, last["end"] - first["start"], "\n\n".join(text_of(b) for b in blocks), sent, written,
                    block=first)
        passes.append(_finish(plan, item, ratio_of(first), audio_of(first, mode), None, True))
    else:
        for n in plan.picks:
            block = plan.blocks[n - 1]
            mode = mode_of(block)
            follows = bool(block["continue"] or block["relay"])
            if block["passthrough"]:
                item = Pass(n, mode, 0, block["end"] - block["start"], "", [], ["video:1"] if "video:1" in plan.cards else [],
                            block=block)
                item.audio = "source"
                passes.append(item)
                continue
            sent, written, _ = _cards_of(plan, mode, block["pictures"], block["video"])
            item = Pass(n, mode, numbers.pass_frames(block["start"], block["end"], block["transition"], follows),
                        block["end"] - block["start"], text_of(block), sent, written, block=block)
            passes.append(_finish(plan, item, ratio_of(block), audio_of(block, mode), md.segment_window(block["segment"])))
    used = {k for p in passes for k in p.written}
    used |= {f"image:{p.block['first']}" for p in passes if p.block and p.block["first"]}
    _, _, why = _cards_of(plan, passes[0].mode)
    sent_any = {k for p in passes for k in p.sent}
    plan.unsent = [{"card": k, "reason": why.get(k) or REASONS["blocks"]} for k in forms.CARD_KEYS
                   if k in plan.cards and k not in sent_any and (k in why or k not in used)]
    return passes


def _pack_passes(plan: Plan, app: Any) -> list[Pass]:
    plan.kind = "pack"
    plan.unsent = [{"card": k, "reason": REASONS["pack"]} for k in forms.CARD_KEYS if k in plan.cards]
    settings = plan.draft["pack"]
    if not settings["id"] or getattr(app, "packs", None) is None:
        return []
    try:
        plan.pack = app.packs.get(settings["id"])
    except ApiError:
        return []
    form, shots = plan.form, plan.pack.get("shots") or []
    if form["ratio"] == "auto" and plan.pack.get("aspect_ratio") in numbers.RATIOS:
        form["ratio"] = plan.pack["aspect_ratio"]
    chosen = plan.draft["film"]["picks"]
    plan.picks = [n for n in range(1, len(shots) + 1) if chosen is None or n in chosen]
    out = []
    for n in plan.picks:
        shot = shots[n - 1]
        seconds = min(max(0.5, float(shot.get("seconds") or 5)), numbers.MAX_FRAMES / numbers.FPS)
        prompt = str(shot.get("prompt_" + settings["lang"]) or shot.get("prompt_zh") or shot.get("prompt_en") or "")
        item = Pass(n, plan.mode, numbers.frames_for(seconds), seconds, prompt)
        item = _finish(plan, item, form["ratio"], "generate")
        item.audio = form["audio"]                 # depends on the shot's own media, the plugin decides
        out.append(item)
    return out


def _film(plan: Plan) -> None:
    """Join and sound of a film (architecture 8.3)."""
    wish = plan.draft["film"]
    renders = [p for p in plan.passes if p.frames]
    if plan.kind == "pack":
        plan.join = "none" if wish["join"] == "none" or len(plan.passes) < 2 else "own"
        plan.sound = "keep" if wish["sound"] in ("auto", "source") else wish["sound"]
        return
    if plan.kind != "blocks" or len(plan.passes) < 2 or wish["join"] == "none":
        plan.join = "none"
    elif wish["join"] == "auto":
        same = len({(p.size, p.audio) for p in plan.passes}) == 1 and len(renders) == len(plan.passes)
        plan.join = "plugin" if same and all(p.mode != "replace" for p in renders) else "own"
    else:
        plan.join = wish["join"]
    guide = plan.cards.get("video:1")
    sound = bool(guide and guide["info"].get("has_audio"))
    if wish["sound"] == "auto":
        plan.sound = "source" if sound and renders and all(p.mode == "replace" and p.audio == "forced" for p in renders) else "keep"
    elif wish["sound"] == "source" and not sound:
        plan.sound = "keep"
    else:
        plan.sound = wish["sound"]
    if plan.join == "plugin" and (plan.sound != "keep" or sent_audio(plan) != plan.form["audio"]):
        plan.join = "own"                            # the plugin can only keep the sound of its blocks


def _read_infos(app: Any, plan: Plan) -> None:
    """Real file facts; the copies in the draft are never trusted."""
    media = getattr(app, "media", None)
    if media is None:
        return
    for key, card in plan.cards.items():
        try:
            card["info"] = {**card["info"], **media.info(card["file"])}
            card["gone"] = False
        except ApiError as error:
            plan.gone[key] = error
            card["gone"] = True


def resolve(app: Any, draft: dict[str, Any]) -> Plan:
    """What the draft really does. Raises ApiError bad_field only for a malformed draft."""
    draft = forms.normalize(copy.deepcopy(draft))
    ws, form = draft["ws"], draft["form"]
    service = getattr(app, "catalog", None)
    catalog = service.get() if service is not None else None
    rows, words = loras.expand(app, draft)
    if service is not None:
        service.fill_model(draft)
        names = [r["name"] for r in service.loras()]
        for row in rows:
            row["lora"] = _exact(row["lora"], names)
        draft["models"]["checkpoint"] = _exact(draft["models"]["checkpoint"], service.combos("checkpoint"))
        draft["models"]["text_encoder"] = _exact(draft["models"]["text_encoder"], service.combos("text_encoder"))
    checkpoint = draft["models"]["checkpoint"]
    names = [_base(r["lora"]) for r in rows]
    remakes = [n for n in [_base(checkpoint), *names] if "remake" in n]
    accels = [kind for kind in ("pika", "turbo") if any(kind in n for n in names)]
    mode = form["mode"]
    ref = mode in forms.REF_MODES
    preset_id = form["preset"]
    remake = bool(remakes) and ref
    if remake:
        preset_id = "remake"
    elif ref and preset_id == "turbo8" and accels == ["pika"]:
        preset_id = "pika6"
    preset = preset_facts(catalog, mode, preset_id)
    known = (catalog or {}).get("preset_loras")
    wanted = [] if preset.get("accel") and preset["accel"] in accels else list(preset.get("loras") or [])
    if not ref:                                     # extras of the reference modes
        form.update(refmods=[], ref_size="match", inpaint=copy.deepcopy(forms.default_draft("multi")["form"]["inpaint"]))
        form["face"]["mode"] = "off"
        form["output"]["compare"] = False
    if remake:
        form["follow"] = True
        form.update({key: "" for key in REMAKE_BLANK})
    plan = Plan(draft=draft, ws=ws, mode=mode, kind="single", catalog=catalog, rows=rows, words=words, checkpoint=checkpoint,
                remake_model=bool(remakes), remake=remake, remake_edit=any(re.search(r"(?<![a-z])edit(?![a-z])", n) for n in remakes),
                accels=accels, preset=preset, preset_id=preset_id,
                preset_loras=[(w, (known.get(w) or "") if isinstance(known, dict) else None) for w in wanted],
                aux=_aux_cards(form, mode), unsent=[], passes=[])
    _read_infos(app, plan)
    if ws == "pack":
        plan.passes = _pack_passes(plan, app)
    elif ws == "md":
        plan.kind = "whole" if form["md"]["render"] == "whole" else "blocks"
        plan.passes = _md_passes(plan)
    else:
        plan.passes = _single(plan)
    _film(plan)
    return plan


# ---------------------------------------------------------------- graph

def final_text(prompt: str, words: str) -> str:
    """A prompt as it is sent: tags in the plugin's spelling, trigger words put in."""
    return loras.insert_words(forms.plain_tags(prompt), words)


def _studio(plan: Plan, run: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    """The complete studio form and the md text without a job line."""
    form = copy.deepcopy(plan.form)
    form["preset"] = plan.preset_id
    form["audio"] = sent_audio(plan)
    form["face_blur"] = "关"
    form["refmods"] = [r for r in form["refmods"] if r["file"]]
    form["dials"] = [r for r in form["dials"] if r["file"]]
    if plan.windowed:
        # with @segment the plugin leaves a negative prompt in the request (T31); it adds its own one to CFG > 1
        form["neg"] = form["cfg"] = ""
    text = ""
    if plan.kind == "single":
        form["prompt"] = final_text(form["prompt"], plan.words)
        form["md"] = {**form["md"], "text": "", "edits": {}, "start": "顺序生成", "numbers": "1", "merge": True}
        return form, text
    form["prompt"] = ""
    if plan.kind == "pack":
        form["auto_fill"] = False
        form["output"]["save"] = True
        form["md"] = {**form["md"], "text": "", "edits": {}, "start": "顺序生成", "numbers": "1", "merge": False}
        return form, text

    from . import md

    text = str((run or {}).get("md_text") or form["md"]["text"])
    text = md.map_prompts(text, lambda n, body: final_text(body, plan.words))
    start, numbers_ = (str(run["start"]), str(run["numbers"])) if run else \
        md.pick_values(plan.draft["film"]["picks"], len(plan.blocks))
    if run:
        merge = bool(run.get("merge"))
    else:
        merge = plan.join == "plugin"
    form["md"].update(text=text, path="", start=start, numbers=numbers_, merge=merge,
                      edits={n: final_text(t, plan.words) for n, t in form["md"]["edits"].items()})
    if plan.kind == "blocks":
        form["output"]["save"] = True               # the plugin fails after the render without it
    return form, text


def input_path(card: dict[str, Any]) -> str:
    """Name of a card's file as ComfyUI reads it."""
    ref = card["file"]
    if ref["src"] == "output":
        return ref["path"].replace("\\", "/").strip("/") + " [output]"
    stem, dot, ext = ref["path"].rpartition(".")
    return f"{INPUT_FOLDER}/{stem[:16]}{dot}{ext.lower()}"


def media_rows(cards: dict[str, dict[str, Any]], keys: list[str]) -> list[dict[str, Any]]:
    """`studio_media` entries in slot order."""
    out = []
    for key in sorted(keys, key=forms.slot_of):
        card, kind = cards[key], forms.card_of(key)[0]
        row: dict[str, Any] = {"slot": forms.slot_of(key), "media_type": kind, "path": input_path(card),
                               "trim": "" if kind == "image" else forms.trim_text(card["trim"])}
        opts = forms.video_opts(card) if kind == "video" else None
        if opts:
            row["opts"] = opts
        out.append(row)
    return out


def _written(plan: Plan) -> list[str]:
    if plan.kind == "pack":
        return []
    keys = {k for p in plan.passes for k in p.written}
    keys |= {f"image:{p.block['first']}" for p in plan.passes if p.block and p.block["first"]}      # @first (T25)
    return [k for k in forms.CARD_KEYS if k in keys and k in plan.cards]


def lora_list(plan: Plan) -> list[dict[str, Any]]:
    """All LoRAs of the run, the preset's own ones included."""
    return [dict(r) for r in plan.rows] + [{"lora": name or wanted, "strength": 1, "from": "preset"}
                                           for wanted, name in plan.preset_loras]


def profile_of(app: Any, plan: Plan) -> dict[str, Any]:
    """Everything that makes tela load its weights again when it changes (F019)."""
    engine = getattr(app, "engine", None)
    models = plan.draft["models"]
    return {"checkpoint": models["checkpoint"], "text_encoder": models["text_encoder"], "vae_encode": models["vae_encode"],
            "spark": models["spark"], "vae_dec": plan.form["engine"]["vae_dec"],
            "loras": [[r["lora"], r["strength"]] for r in lora_list(plan)],
            "engine": engine.settings_mark() if engine is not None else ""}


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def graph_hash(prompt: dict[str, Any]) -> str:
    """sha256 of the sorted graph; the job line of an md does not count."""
    plain = copy.deepcopy(prompt)
    inputs = plain[STUDIO]["inputs"]
    form = json.loads(inputs["studio"])
    form["md"]["text"] = _JOB_LINE.sub("", form["md"]["text"], count=1)
    inputs["studio"] = form
    return hashlib.sha256(json.dumps(plain, ensure_ascii=False, sort_keys=True).encode("utf-8", "replace")).hexdigest()


def from_plan(app: Any, plan: Plan, *, job_id: str, seed: int, run: dict[str, Any] | None = None) -> Built:
    if not plan.passes:
        raise ApiError(422, "preflight_failed", "沒有可以生成的內容", {"issues": []})
    if plan.kind == "pack" and not (run and run.get("package_id") and run.get("shot")):
        raise ApiError(422, "pack_invalid", "製作包還沒有準備好")
    form, text = _studio(plan, run)
    if plan.kind in ("blocks", "whole"):
        from . import md
        form["md"]["text"] = text = md.with_job_line(text, job_id) if job_id else text
    models, written = plan.draft["models"], _written(plan)
    model_inputs: dict[str, Any] = {
        "checkpoint": models["checkpoint"], "text_encoder": models["text_encoder"], "vae_encode": models["vae_encode"],
        "spark": models["spark"], "vram_budget": "自动", "tela_path": ""}
    prompt: dict[str, Any] = {}
    if plan.rows:
        prompt["6"] = {"class_type": "FeiHouEasyH3LoraStack", "inputs": {
            f"lora_{i}": {"on": True, "lora": r["lora"], "strength": r["strength"], "bypass": False}
            for i, r in enumerate(plan.rows, 1)}}
        model_inputs["lora_stack"] = ["6", 0]
    prompt["5"] = {"class_type": "FeiHouEasyH3TelaModels", "inputs": model_inputs}
    studio_inputs: dict[str, Any] = {"studio": _dump(form), "seed": int(seed) & forms.MAX_SEED, "h3_bundle": ["5", 0],
                                     "studio_media": _dump(media_rows(plan.cards, written))}
    if plan.kind == "pack":
        prompt[LOADER] = {"class_type": "FeiHouEasyH3ProductionPackLoader", "inputs": {
            "source": app.packs.source(plan.draft["pack"]["id"]), "shotlist_file": "", "audio_file": "",
            "shot_index": str(int(run["shot"])), "prompt_language": plan.draft["pack"]["lang"],
            "package_id": str(run["package_id"]), "continuous_runtime_config": "", "continuation": "硬切",
            "context_frames": "自动", "use_pack": True, "continue_video": "自动", "start": "手动设置"}}
        studio_inputs["production_shot"] = [LOADER, 0]
    prompt[STUDIO] = {"class_type": "FeiHouEasyH3TelaStudio", "inputs": studio_inputs}
    assets = [plan.cards[k]["file"]["path"].rsplit(".", 1)[0] for k in written if plan.cards[k]["file"]["src"] == "asset"]
    return Built(prompt=prompt, studio_node=STUDIO, loader_node=LOADER if plan.kind == "pack" else "", md_text=text,
                 assets=list(dict.fromkeys(assets)), hash=graph_hash(prompt), profile=profile_of(app, plan),
                 loras=lora_list(plan), triggers=plan.words)


def build(app: Any, draft: dict[str, Any], check: dict[str, Any], *, job_id: str, seed: int,
          run: dict[str, Any] | None = None) -> Built:
    """The graph of one run. `run` None = first run of the draft; `check` is the Preflight the job was accepted with."""
    plan = resolve(app, draft)
    film = (check or {}).get("film") or {}
    if film.get("join") in ("plugin", "own", "none") and not run:
        plan.join = film["join"]
    return from_plan(app, plan, job_id=job_id, seed=seed, run=run)


def body(built: Built, *, job_id: str, prompt_id: str, client_id: str) -> dict[str, Any]:
    """The complete body of POST /prompt. The workflow id is the job id: it comes back in every event."""
    return {"prompt": built.prompt, "prompt_id": prompt_id, "client_id": client_id,
            "extra_data": {"extra_pnginfo": {"workflow": {"id": job_id}}}}
