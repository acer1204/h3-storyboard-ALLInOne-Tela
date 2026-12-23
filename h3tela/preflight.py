"""Everything that can be said about a draft before it is sent (architecture 4.10 and 8.2)."""
from __future__ import annotations

import copy
import hashlib
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import forms, graph, loras, numbers
from .errors import ApiError
from .graph import Pass, Plan, canvas_frames
from .prompts.stamp import moved, options_changed, swapped, wish_changed

SIZE_WARN = 736
LORA_FOLDER = "models/loras"
TURBO_LINK = "https://huggingface.co/lightx2v/Minimax-h3-Turbo"       # source named by the plugin's own workflows
_DATE = re.compile(r"%date(?::([^%]*))?%", re.I)
_DATE_PART = re.compile(r"yyyy|yy|MM|M|dd|d|hh|h|mm|m|ss|s")
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.I)
# words by which the plugin decides whether a one-line prompt is a motion transfer or a swap
_MOVES = re.compile(r"迁移|做出|做.{0,24}动作|跳.{0,24}舞|舞蹈|模仿|照着.{0,24}[动跳做]|motion|dance", re.I)
_SWAPS = re.compile(r"替换|换(?:成|为|脸|人|掉)|replace|swap", re.I)
_SCENE = re.compile(r"(?:场景|背景|环境)[^。；;\n]{0,12}<Picture\s*\d+>|<Picture\s*\d+>[^。；;\n]{0,12}(?:场景|背景|环境)")
_SECTIONS = re.compile(r"subject_definitions|detailed_description|retention_analysis", re.I)
_TIME_TAG = re.compile(r"\[\s*\d[\d:.]*\s*[-–~]\s*\d[\d:.]*\s*\]")        # removed by the plugin in md blocks
_busy = threading.local()


def _names(keys: list[str]) -> str:
    return "、".join(forms.card_name(k) for k in keys)


def _blocks(items: list[int]) -> str:
    return "、".join(map(str, items[:8])) + ("…" if len(items) > 8 else "")


# ---------------------------------------------------------------- output name

def _expand_dates(prefix: str, now: float | None = None) -> str:
    t = time.localtime(now)
    values = {"yyyy": f"{t.tm_year:04}", "yy": f"{t.tm_year % 100:02}"}
    for long, value in (("MM", t.tm_mon), ("dd", t.tm_mday), ("hh", t.tm_hour), ("mm", t.tm_min), ("ss", t.tm_sec)):
        values[long], values[long[0]] = f"{value:02}", str(value)
    return _DATE.sub(lambda m: _DATE_PART.sub(lambda p: values[p.group(0)], m.group(1) or "yyyy-MM-dd"), prefix)


def output_name(prefix: str, size: tuple[int, int] | None = None, now: float | None = None) -> str:
    """The prefix as the plugin and ComfyUI resolve it (T10), without the counter."""
    text = re.sub(r'[:*?"<>|]', "-", _expand_dates(prefix.strip(), now)).replace("\\", "/").strip("/")
    t = time.localtime(now)
    fields = {"%year%": str(t.tm_year), "%month%": f"{t.tm_mon:02}", "%day%": f"{t.tm_mday:02}", "%hour%": f"{t.tm_hour:02}",
              "%minute%": f"{t.tm_min:02}", "%second%": f"{t.tm_sec:02}"}
    if size:
        fields.update({"%width%": str(size[0]), "%height%": str(size[1])})
    for key, value in fields.items():
        text = text.replace(key, value)
    return text or forms.DEFAULT_PREFIX


def prefix_problem(prefix: str) -> str:
    """Why a file name prefix cannot be used, "" when it can."""
    text = prefix.strip()
    if any(ord(c) < 32 for c in text):
        return "檔名前綴不能有控制字元"
    if re.match(r"[A-Za-z]:", text) or text[:1] in ("/", "\\"):
        return "檔名前綴不能是絕對路徑，請寫 ComfyUI 的 output 裡面的位置，例如 我的影片/video"
    parts = output_name(text).split("/")
    if ".." in parts:
        return "檔名前綴不能有 .."
    if any(_DEVICE.fullmatch(p) for p in parts):
        return "檔名前綴裡有 Windows 不能用的名稱"
    return ""


def output_example(app: Any, prefix: str, size: tuple[int, int] | None) -> dict[str, str]:
    """Folder and next file name below ComfyUI's output."""
    folder, _, name = output_name(prefix, size).rpartition("/")
    counter = 1
    root = app.cfg.media_root
    if root is not None:
        head = name.casefold() + "_"
        try:
            with os.scandir(Path(root) / folder) as entries:
                for entry in entries:
                    if entry.name.casefold().startswith(head):
                        digits = entry.name[len(head):].split("_")[0].split(".")[0]
                        if digits.isdecimal():
                            counter = max(counter, int(digits) + 1)
        except (OSError, ValueError):
            pass
    return {"folder": folder, "example": f"{folder}/{name}_{counter:05}_.mp4".lstrip("/")}


# ---------------------------------------------------------------- auto-fill

def fill_state(plan: Plan, item: Pass | None) -> tuple[bool, str]:
    """Will the plugin turn the prompt into six sections (F089, T29)? With the reason when not."""
    if item is None or plan.kind == "pack":
        return False, "製作包的提示詞原樣送出"
    if item.mode not in forms.REF_MODES:
        return False, "首尾幀和文生影片不用補格式"
    if plan.remake_model:
        return False, "Remake 模型不用補格式"
    if not plan.form["auto_fill"]:
        return False, "已關閉自動補上格式"
    parts = forms.split_parts(item.prompt)
    if not parts:
        return False, "還沒有提示詞"
    done = [bool(_SECTIONS.search(p)) for p in parts]
    if any(done):
        return False, "提示詞已經有完整格式" if len(parts) == 1 or all(done) else "其中一段已經有完整格式"
    if not any(k.startswith("image") for k in item.sent) or not any(k.startswith("video") for k in item.sent):
        return False, "要有圖片和參考影片才會補"
    return True, ""


def fill_preview(app: Any, draft: dict[str, Any], plan: Plan | None = None) -> dict[str, Any]:
    """Final prompt as tela gets it. The plugin fills; its preview does not split `||`, so that is done here (F090)."""
    plan = plan or graph.resolve(app, draft)
    item = plan.main
    text = graph.final_text(item.prompt, plan.words) if item else ""
    will, reason = fill_state(plan, item)
    parts = forms.split_parts(text) or ([text] if text else [])
    if item is None or item.mode not in forms.REF_MODES or not parts or plan.kind == "pack":
        return {"prompt": text, "filled": False, "note": reason, "parts": [{"prompt": p, "filled": False} for p in parts]}
    form = copy.deepcopy(plan.form)
    form.update(mode=item.mode, audio=item.audio, preset=plan.preset_id, md={**form["md"], "text": "", "edits": {}})
    cards = {kind: [forms.card_of(k)[1] for k in item.written if k.startswith(kind)] for kind in forms.CARD_COUNT}
    remake = plan.remake_model
    rows = []
    for part in parts:
        answer = app.comfy.plugin("POST", "/tela/studio/fill_preview",
                                  {"form": {**form, "prompt": part, "auto_fill": will}, "cards": cards, "remake": remake})
        rows.append({"prompt": str(answer.get("prompt") or part), "filled": bool(answer.get("filled"))})
    filled = will and all(r["filled"] for r in rows)
    if will and not filled:                          # one part that stays makes all of them stay
        rows = []
        for part in parts:
            answer = app.comfy.plugin("POST", "/tela/studio/fill_preview",
                                      {"form": {**form, "prompt": part, "auto_fill": False}, "cards": cards, "remake": remake})
            rows.append({"prompt": str(answer.get("prompt") or part), "filled": False})
        reason = "外掛沒有補上格式，提示詞原樣送出"
    note = "已補上格式；素材編號是送給引擎的順序" if filled else reason
    return {"prompt": forms.join_parts([r["prompt"] for r in rows]), "filled": filled, "note": note, "parts": rows}


# ---------------------------------------------------------------- the checks

class _Check:
    def __init__(self, app: Any, plan: Plan, prompt: bool):
        self.app, self.plan, self.prompt = app, plan, prompt
        self.issues: list[dict[str, Any]] = []
        self.catalog = getattr(app, "catalog", None)
        # the lists of models were read once: an empty one then means that ComfyUI has none
        self.listed = self.catalog is not None and self.catalog.get() is not None
        self.film = plan.kind in ("blocks", "whole")
        self.text_field = "form.md.text" if self.film else "form.prompt"

    # -- helpers

    def add(self, level: str, code: str, text: str, field: str = "", *, block: int | None = None,
            actions: list[tuple[str, str]] | None = None, **details: Any) -> None:
        self.issues.append({"code": code, "level": level, "text": text, "field": field, "block": block,
                            "actions": [{"id": i, "label": t} for i, t in actions or []], "details": details})

    def block(self, code: str, text: str, field: str = "", **kw: Any) -> None:
        self.add("block", code, text, field, **kw)

    def confirm(self, code: str, text: str, field: str = "", **kw: Any) -> None:
        self.add("confirm", code, text, field, **kw)

    def warn(self, code: str, text: str, field: str = "", **kw: Any) -> None:
        self.add("warn", code, text, field, **kw)

    @property
    def renders(self) -> list[Pass]:
        return [p for p in self.plan.passes if p.frames]

    def used(self, key: str) -> bool:
        return any(key in p.written for p in self.plan.passes)

    # -- in the order in which the user should repair things

    def all(self) -> None:
        self.server()
        self.models()
        self.files()
        if self.plan.kind == "pack":
            self.pack()
        elif self.film:
            self.md()
        self.material()
        self.extras()
        if self.prompt:
            self.prompts()
        self.lengths()
        self.output()
        self.notes()

    def server(self) -> None:
        comfy = getattr(self.app, "comfy", None)
        if comfy is None or not comfy.online:
            self.block("comfy_offline", "ComfyUI 沒有開啟，打開後才能生成", actions=[("goto", "怎麼處理")], route="settings/service")
        else:
            tela = (comfy.status or {}).get("tela") or {}
            if tela.get("state") == "missing":
                self.block("engine_missing", tela.get("error") or "找不到可用的 tela 引擎", actions=[("goto", "打開引擎頁")], route="engine")
        needs = self.plan.join == "own" or any(e.code == "ffmpeg_missing" for e in self.plan.gone.values())
        if needs:
            try:
                from . import ff
                ff.tools(self.app)
            except ImportError:
                pass
            except ApiError as error:
                self.block("ffmpeg_missing", error.message, "film.join" if self.plan.join == "own" else "")

    # -- models and LoRAs

    def models(self) -> None:
        plan, service = self.plan, self.catalog
        models = plan.draft["models"]
        if not plan.checkpoint:
            self.block("checkpoint_missing", "還沒有選主模型", "models.checkpoint")
        elif self.listed and plan.checkpoint not in service.combos("checkpoint"):
            self.block("checkpoint_missing", f"ComfyUI 沒有這個主模型：{plan.checkpoint}", "models.checkpoint", file=plan.checkpoint)
        else:
            self.readable("checkpoint", plan.checkpoint, "models.checkpoint", "主模型")
        encoder = models["text_encoder"]
        if encoder != "自动":
            known = service.combos("text_encoder") if service is not None else []
            if known and encoder not in known:
                self.block("encoder_missing", f"ComfyUI 沒有這個文字編碼器：{encoder}", "models.text_encoder", file=encoder)
            else:
                self.readable("text_encoder", encoder, "models.text_encoder", "文字編碼器")
        self.lora_files()
        if service is not None and plan.catalog and plan.checkpoint:
            rules = {p.mode: ((plan.catalog["modes"].get(p.mode) or {}).get("rec") or "") for p in self.renders}
            name = re.split(r"[\\/]", plan.checkpoint)[-1]
            for mode, rule in rules.items():
                try:
                    fits = (not rule or re.search(rule, name, re.I) or "remake" in name.lower()
                            or plan.checkpoint == service.default_checkpoint(mode))
                except re.error:
                    fits = True
                if not fits:
                    self.warn("family_mismatch", f"這個模式通常使用名稱含「{rule}」的主模型，目前是 {name}。可以照樣生成", "models.checkpoint")
                    break
        self.presets()

    def readable(self, kind: str, name: str, field: str, label: str) -> None:
        """T20: tela cannot open a path with characters outside ASCII unless Windows has a short name for it."""
        state = self.catalog.readable(kind, name) if self.catalog is not None else "ok" if name.isascii() else "unknown"
        if state == "no":
            self.block("path_not_ascii", f"{label}的檔名或資料夾含中文等字元，tela 無法讀取：{name}。請改成英文檔名後重新整理", field, name=name)
        elif state == "unknown":
            self.confirm("path_unknown", f"{label}的名稱含中文等字元，而且找不到檔案位置，tela 可能無法讀取：{name}", field,
                         actions=[("back", "回去修改"), ("keep", "仍要生成")], name=name)

    def lora_files(self) -> None:
        plan = self.plan
        rows = self.catalog.loras() if self.catalog is not None else []
        known = {r["name"] for r in rows}
        if plan.draft["recipe"] and loras.find_recipe(self.app, plan.draft["recipe"]) is None:
            self.block("lora_missing", "選用的 LoRA 配方已經被刪除，請重新選擇", "recipe")
        for row in plan.rows:
            field = {"must": "must", "recipe": "recipe"}.get(row["from"], "loras")
            if row["from"] == "stack":
                field = next((f"loras.{i}" for i, r in enumerate(plan.draft["loras"])
                              if r["on"] and loras.file_key(r["lora"]) == loras.file_key(row["lora"])), "loras")
            origin = {"must": "必載 LoRA", "recipe": "配方裡的 LoRA"}.get(row["from"], "LoRA")
            if self.listed and row["lora"] not in known:
                self.block("lora_missing", f"ComfyUI 沒有這個{origin}：{row['lora']}", field, file=row["lora"], folder=LORA_FOLDER)
            else:
                self.readable("lora", row["lora"], field, origin)
        for wanted, name in plan.preset_loras:
            file = re.split(r"[\\/]", wanted)[-1]
            if name == "":
                link = TURBO_LINK if "turbo" in file.lower() else ""
                self.block("preset_lora_missing", f"採樣預設「{_preset(plan)}」要用的 LoRA 不在 {LORA_FOLDER}："
                           f"{file}。放進去後重新整理，或換一個採樣預設", "form.preset", file=file, folder=LORA_FOLDER,
                           actions=[("copy_link", "複製下載網址")] if link else [], **({"link": link} if link else {}))
            elif name:
                self.readable("lora", name, "form.preset", "採樣預設的 LoRA")

    def presets(self) -> None:
        plan, mode = self.plan, self.plan.mode
        ref, asked, accels = mode in forms.REF_MODES, plan.form["preset"], plan.accels
        if ref and asked == "remake" and not plan.remake:
            self.block("remake_model_missing", "Remake 預設需要 viggle_remake 的主模型或 LoRA。請換模型，或換一個採樣預設", "form.preset")
        elif ref and asked != plan.preset_id:
            why = "因為選了 Remake 模型" if plan.remake else "因為 LoRA 裡已有 Pika 加速"
            self.warn("preset_changed", f"實際採用「{_preset(plan)}」，{why}", "form.preset", preset=plan.preset_id)
        if plan.remake_edit and (plan.remake or any(p.mode in forms.REF_MODES for p in self.renders)):
            self.block("remake_edit_model", "這是 Remake 的 edit 版模型，外掛沒有它需要的採樣設定，請改用 swap 版", "models.checkpoint")
        if not accels:
            return
        text = ""
        if len(accels) > 1:
            text = "LoRA 裡同時有 Pika 和 Turbo 兩個加速 LoRA，請只留一個"
        elif not ref:
            text = ("首尾幀和文生的加速預設會再載入自己的 LoRA，和你加的加速 LoRA 重複" if plan.preset_id == "turbo8"
                    else "預設與加速 LoRA 不符：這個預設不是給加速 LoRA 用的")
        elif plan.remake:
            text = "Remake 模型不需要另外的加速 LoRA"
        elif not plan.preset.get("accel"):
            text = "預設與加速 LoRA 不符：這個預設不是給加速 LoRA 用的"
        elif plan.preset["accel"] not in accels:
            text = "預設會載入自己的加速 LoRA，和你加的不同，會變成兩個加速 LoRA"
        if text:
            self.warn("accel_mix", text, "loras")

    # -- cards

    def files(self) -> None:
        plan = self.plan
        for key in graph._written(plan):
            card, field = plan.cards[key], f"cards.{key}"
            if key in plan.gone and plan.gone[key].code != "ffmpeg_missing":
                self.block("file_gone", f"{forms.card_name(key)}的檔案不見了或無法讀取，請重新放入", field)
                continue
            if key.startswith("image"):
                continue
            start, end = card["trim"]
            length = float(card["info"].get("duration") or 0)
            stop = min(end, length) if end and length else end or length
            if (length and start >= length) or (end and end <= start):
                self.block("trim_invalid", f"{forms.card_name(key)}的截取範圍不對：開始要在結束之前，並在片長 {length:.1f} 秒之內", field)
            elif not forms.is_whole(card) and stop and stop - start < 0.5 - 1e-6:
                self.block("trim_invalid", f"{forms.card_name(key)}的截取範圍太短，至少要 0.5 秒", field)

    def material(self) -> None:
        """Does every pass have what its mode needs?"""
        plan, form = self.plan, self.plan.form
        if plan.kind == "pack":
            return
        said: set[str] = set()
        for item in self.renders:
            n = item.n
            lead = f"第 {n} 塊：" if n else ""
            refs = [k for k in item.written if k not in plan.aux]
            has_ref = any(not k.startswith("audio") for k in refs) or bool(form["refmods"])
            if item.mode == "fl":
                for key, name in (("first", "首幀"), ("last", "尾幀")):
                    if form[key] and f"image:{form[key]}" not in item.sent:
                        self.block(f"{key}_missing", f"{lead}{name}用的圖片 {form[key]} 還沒有放。請放入圖片，或改選別張", f"form.{key}", block=n)
            if item.block is not None and item.block["mode"] == "swap" and not plan.remake_model:
                self.block("remake_model_missing", f"{lead}寫了 @mode swap，需要 viggle_remake 的主模型或 LoRA", "form.md.text", block=n)
            if item.mode not in forms.REF_MODES:
                continue
            if item.mode == "replace" and "video:1" not in refs:
                if n and "video:1" in plan.cards and "video:1" not in plan.aux:
                    self.block("md_block_media", f"{lead}人物替換需要影片 1，但這一塊寫了 @video none", "form.md.text", block=n)
                elif "video:1" in plan.aux:
                    if not (form["inpaint"]["on"] and form["inpaint"]["mask"] == "video:1") and "reserved" not in said:
                        said.add("reserved")
                        self.block("video1_reserved", "人物替換的影片 1 是原片，不能同時當 ControlNet 控制素材。請改用「影片 1 的線稿」",
                                   "form.cn.src")
                elif "video1" not in said:
                    said.add("video1")
                    self.block("video1_missing", "請先在影片 1 放要換人的原片", "cards.video:1")
            elif not has_ref:
                if n:
                    self.block("md_block_media", f"{lead}沒有任何圖片、影片或 RefMod，無法生成", "form.md.text", block=n)
                else:
                    self.block("media_missing", "請先放素材：至少一張圖片或一段影片", "cards.image:1")
            if plan.remake_model and "remake" not in said and (
                    "video:1" not in refs or not (any(k.startswith("image") for k in refs) or form["refmods"])):
                said.add("remake")
                self.block("remake_media_missing", f"{lead}Remake 需要影片 1，再加至少一張人物圖（或一個 RefMod）",
                           "cards.image:1" if "video:1" in refs else "cards.video:1", block=n)
            if item.size is None and "video:1" not in refs and "ratio" not in said:
                said.add("ratio")
                picture = next((plan.cards[k] for k in item.sent if k.startswith("image")), None)
                info = picture["info"] if picture else {}
                value = numbers.nearest_ratio(info.get("w") or 0, info.get("h") or 0) or "16:9"
                self.block("ratio_required", f"請選畫面比例。沒有影片 1 可以跟隨，建議 {value}", "form.ratio", block=n,
                           actions=[("ratio", f"改成 {value}")], value=value)

    def extras(self) -> None:
        plan, form, catalog = self.plan, self.plan.form, self.plan.catalog or {}
        if plan.kind == "pack" and (form["inpaint"]["on"] or form["cn"]["on"]):
            pass                                     # both work on the shot's own media, nothing more is known here
        paint, cn, up = form["inpaint"], form["cn"], form["up"]
        single_cards = plan.kind != "pack"
        if paint["on"]:
            if not paint["mask"]:
                self.block("inpaint_mask_missing", "局部重繪要選一張圖片或一段影片當遮罩（白色 = 要重畫的地方）", "form.inpaint.mask")
            elif paint["mask"] == "video:1":
                self.block("inpaint_mask_video1", "影片 1 是局部重繪的底片，不能同時當遮罩", "form.inpaint.mask")
            elif single_cards and paint["mask"] not in plan.cards:
                self.block("inpaint_mask_missing", f"遮罩選的{forms.card_name(paint['mask'])}是空的", "form.inpaint.mask")
            if single_cards and "video:1" not in plan.cards:
                self.block("inpaint_canvas_missing", "局部重繪要在影片 1 放入底片（要修改的影片）", "cards.video:1")
            for code, key, name in (("inpaint_mask_missing", paint["mask"], "遮罩"), ("inpaint_canvas_missing", "video:1", "底片")):
                lost = next((p for p in self.renders if p.mode in forms.REF_MODES and key not in p.written), None)
                if self.film and key in plan.cards and lost:
                    self.block(code, (f"第 {lost.n} 塊：" if lost.n else "") + f"局部重繪的{name}（{forms.card_name(key)}）"
                               "被 @pictures 或 @video none 排除了", "form.md.text", block=lost.n)
            self.canvas_length()
            if cn["on"]:
                self.block("inpaint_with_cn", "局部重繪不能和 ControlNet 一起使用，請關掉其中一個", "form.cn.on")
        if cn["on"]:
            files = {str(x.get("file")) for x in catalog.get("controlnets") or []}
            if not cn["file"]:
                self.block("cn_file_missing", "請選擇 ControlNet 模型（放在 models/model_patches）", "form.cn.file")
            elif catalog and cn["file"] not in files:
                self.block("cn_file_missing", f"找不到 ControlNet 模型：{cn['file']}", "form.cn.file", file=cn["file"])
            if cn["end"] <= cn["start"]:
                self.block("cn_range", "ControlNet 的結束要比開始晚", "form.cn.end")
            source = "video:1" if cn["src"] == "edges" else cn["src"]
            missing = [p.n for p in self.renders if source not in p.written]
            if single_cards and (source not in plan.cards or missing):
                text = ("ControlNet 選了「影片 1 的線稿」，但影片 1 沒有送出或是空的" if cn["src"] == "edges"
                        else f"ControlNet 的控制素材{forms.card_name(source)}是空的，或這一塊沒有送出")
                self.block("cn_source_missing", text, "form.cn.src", block=missing[0] if source in plan.cards and missing else None)
            elif cn["src"] == "video:1" and plan.mode == "multi":
                self.warn("cn_video1", "影片 1 當控制素材後就不再是動作參考。要沿用原片構圖，建議改選「影片 1 的線稿」", "form.cn.src")
            windowed = [p for p in self.renders if p.windowed]
            if windowed:
                self.block("cn_windowed", "ControlNet 不能和分窗口一起使用。請關掉 ControlNet，或把長度縮到一個窗口以內", "form.cn.on",
                           block=windowed[0].n)
        if up["mode"] == "latent":
            files = {str(x.get("file")) for x in catalog.get("latent_upscalers") or []}
            if plan.remake_model and any(p.mode in forms.REF_MODES for p in self.renders):
                self.block("up_remake", "Remake 不能和 latent 二採一起使用，請關掉二採或改用像素超分", "form.up.mode")
            if not up["file"]:
                self.block("up_file_missing", "請選擇 latent 二採的放大模型（放在 models/latent_upscale_models）", "form.up.file")
            elif catalog and up["file"] not in files:
                self.block("up_file_missing", f"找不到二採放大模型：{up['file']}", "form.up.file", file=up["file"])
        elif up["mode"] == "pixel" and catalog and not (catalog.get("upscalers") or {}).get(up["pixel"]):
            name = (catalog.get("upscaler_names") or {}).get(up["pixel"]) or up["pixel"]
            self.block("up_model_missing", f"缺少 {name} 的模型或 VAE", "form.up.pixel")
        for key, folder in (("refmods", "models/refmods"), ("dials", "models/dials")):
            files = {str(x.get("file")) for x in catalog.get(key) or []}
            for i, row in enumerate(form[key]):
                if row["file"] and catalog and row["file"] not in files:
                    self.block("up_file_missing", f"找不到 {'RefMod' if key == 'refmods' else 'Dial'} 檔案：{row['file']}（{folder}）",
                               f"form.{key}.{i}", file=row["file"], folder=folder)
        self.white()
        if any(p.windowed for p in self.renders) and (paint["on"] or up["mode"]):
            self.warn("unverified_combo", "局部重繪或放大和分窗口一起使用，尚未驗證，建議先用短片試", "form.window.on")
        if paint["on"] and plan.remake:
            self.warn("unverified_combo", "局部重繪和 Remake 一起使用，尚未驗證，建議先用短片試", "form.inpaint.on")

    def white(self) -> None:
        plan, form = self.plan, self.plan.form
        wanted = [p for p in self.renders if p.mode in forms.REF_MODES and self.face_of(p, wish=True) == "white"]
        if not wanted:
            return
        reason = str((plan.catalog or {}).get("white") or "")
        real = [p for p in wanted if self.face_of(p) == "white" or plan.kind == "pack"]
        if real and reason:
            self.block("white_unavailable", f"目前不能使用白模：{reason}", "form.face.mode", block=real[0].n)
        elif not real:
            why = "局部重繪開啟時不做白模" if form["inpaint"]["on"] else "沒有影片 1，不會做白模"
            self.warn("face_skipped", why, "form.face.mode", block=wanted[0].n)

    def face_of(self, item: Pass, wish: bool = False) -> str:
        """`off` or `white`; `wish` = what is written, without looking at the material."""
        mode = (item.block or {}).get("face") or self.plan.form["face"]["mode"]
        if wish or mode != "white":
            return mode
        guide = "video:1" in item.written and "video:1" not in self.plan.aux
        return "white" if guide and not self.plan.form["inpaint"]["on"] and item.mode in forms.REF_MODES else "off"

    # -- films

    def pack(self) -> None:
        plan = self.plan
        settings = plan.draft["pack"]
        if plan.pack is None:
            self.block("pack_missing", "找不到這個製作包，請重新匯入" if settings["id"] else "請先選擇製作包", "pack.id")
            return
        shots = plan.pack.get("shots") or []
        if not shots:
            self.block("pack_invalid", "製作包還沒有讀出分鏡，請在製作包頁開啟它" if plan.pack.get("needs_browser")
                       else "製作包裡沒有分鏡", "pack.id")
            return
        if not plan.picks:
            self.block("md_none_picked", "至少要勾選一個分鏡", "film.picks")
        numbers_of = {str(s.get("id")): n for n, s in enumerate(shots, 1)}
        for error in (plan.pack.get("errors") or [])[:20]:
            n = numbers_of.get(str(error.get("id") or ""))
            if n is None or n in plan.picks:
                self.block("pack_invalid", (f"第 {n} 鏡：" if n else "") + str(error.get("text") or "製作包內容不正確"), "pack.id", block=n)
        for n in plan.picks:
            shot = shots[n - 1]
            wish = settings["transitions"].get(str(shot.get("id"))) or shot.get("transition")
            if wish == "接续" and n > 1 and n - 1 not in plan.picks:
                self.warn("pack_cut_forced", f"第 {n} 鏡要接續上一鏡，但上一鏡沒有勾選，會改成硬切", "film.picks", block=n)

    def md(self) -> None:
        plan, form = self.plan, self.plan.form
        doc = plan.doc
        if not form["md"]["text"].strip():
            self.block("md_invalid", "還沒有分鏡 md", "form.md.text")
            return
        for error in doc["errors"][:20]:
            self.block("md_invalid", (f"第 {error['line']} 行：" if error.get("line") else "") + error["text"], "form.md.text",
                       block=error.get("block"), line=error.get("line"))
        for note in doc["warnings"][:20]:
            self.warn("md_directive_ignored", note["text"], "form.md.text", block=note.get("block"), line=note.get("line"))
        if doc["errors"]:
            return
        if not plan.blocks:
            self.block("md_invalid", "分鏡 md 裡沒有任何分鏡", "form.md.text")
            return
        if not plan.picks:
            self.block("md_none_picked", "至少要勾選一塊", "film.picks")
            return
        chosen = [plan.blocks[n - 1] for n in (plan.span or plan.picks)]
        guide = "video:1" in plan.cards and "video:1" not in plan.aux
        for block in chosen:
            n = block["n"]
            if block["passthrough"]:
                text = ("整片一次生成不能有 @passthrough，請改用逐塊生成" if plan.kind == "whole"
                        else "原片直出需要影片 1" if not guide
                        else "原片直出不能同時寫 @video none" if not block["video"]
                        else "原片直出一塊最多 20 秒" if block["end"] - block["start"] > 20 + 1e-6 else "")
                if text:
                    self.block("md_passthrough", f"第 {n} 塊：{text}", "form.md.text", block=n)
            empty = [x for x in block["pictures"] or [] if f"image:{x}" not in plan.cards]
            if empty:
                self.warn("md_directive_ignored", f"第 {n} 塊的 @pictures 指到空的圖片 {_blocks(empty)}", "form.md.text", block=n)
            if block["first"] and f"image:{block['first']}" not in plan.cards:
                self.warn("md_directive_ignored", f"第 {n} 塊的 @first 指到空的圖片 {block['first']}，不會有首幀", "form.md.text", block=n)
        if plan.kind == "whole":
            self.whole(chosen)
        else:
            for item in self.renders:
                self.ignored(item)

    def ignored(self, item: Pass) -> None:
        """Directives without effect in a run block by block (T8, T24, T25)."""
        block, words = item.block or {}, []
        follows = "@continue" if block["continue"] else "@relay" if block["relay"] else ""
        if item.mode not in forms.REF_MODES:
            words = [w for w, on in (("@sound", block["sound"]), ("@first", block["first"]), (follows, follows)) if on]
            why = "在首尾幀和文生影片裡沒有作用"
        elif self.plan.remake_model:
            words = [w for w, on in (("@first", block["first"]), (follows, follows)) if on]
            why = "在 Remake 裡沒有作用"
        elif item.mode == "replace" and follows:
            words, why = [follows], "在人物替換裡不接上一塊的尾幀，會照影片 1 生成"
        elif block["first"] and block["transition"]:
            words, why = ["@first"], "在有疊化的分鏡裡沒有作用"
        if words:
            self.warn("md_directive_ignored", f"第 {item.n} 塊的 {'、'.join(words)} {why}", "form.md.text", block=item.n)

    def whole(self, blocks: list[dict[str, Any]]) -> None:
        plan, item = self.plan, self.plan.passes[0]
        extra = [b["n"] for b in blocks if b["n"] not in plan.picks]
        gaps = [b["n"] for a, b in zip(blocks, blocks[1:]) if b["start"] - a["end"] > 1 / numbers.FPS]
        if extra:
            self.warn("md_gap_included", f"整片會從最前面勾選的塊算到最後面，沒勾選的第 {_blocks(extra)} 塊也會生成", "film.picks", blocks=extra)
        elif gaps:
            self.warn("md_gap_included", f"第 {_blocks(gaps)} 塊之前有空檔，空檔的時間也會生成", "form.md.text", blocks=gaps)
        if len(blocks) > 1 and len(item.windows) <= 1:
            longest = numbers.owner_map(blocks, item.windows)[0]
            self.warn("md_one_window", f"整片只有一個窗口，只會用最長的第 {longest} 塊的提示詞。要分開請改用逐塊生成", "form.md.render",
                      block=longest)
        else:
            owners = set(numbers.owner_map(blocks, item.windows))
            lost = [b["n"] for b in blocks if b["n"] not in owners]
            if lost:
                self.warn("md_block_unused", f"第 {_blocks(lost)} 塊太短，沒有自己的窗口，提示詞不會用到", "form.md.text", block=lost[0], blocks=lost)
        lists = [b["pictures"] for b in blocks]
        if any(x != lists[0] for x in lists) and any(x is not None for x in lists):
            text = ("有的塊沒寫 @pictures，所以整片會送出全部圖片" if any(x is None for x in lists)
                    else "整片會送出各塊 @pictures 的全部圖片，每一塊都看得到")
            self.warn("md_union_pictures", text, "form.md.text")
        head = blocks[0]
        words = {"@passthrough": lambda b: False, "@first": lambda b: b["first"] and b is not head,
                 "@continue": lambda b: b["continue"], "@relay": lambda b: b["relay"], "@transition": lambda b: b["transition"],
                 "@video": lambda b: b["video"] != head["video"], "@sound": lambda b: b["sound"] != head["sound"],
                 "@aspect": lambda b: b["aspect"] != head["aspect"], "@mode": lambda b: b["mode"] != head["mode"],
                 "@segment": lambda b: b["segment"] != head["segment"], "@face_mode": lambda b: b["face"] != head["face"]}
        for word, differs in words.items():
            found = [b["n"] for b in blocks if differs(b)]
            if found:
                why = "整片一次生成時沒有作用" if word in ("@continue", "@relay", "@transition") else f"整片只看第 {head['n']} 塊的設定"
                self.warn("md_directive_ignored", f"第 {_blocks(found)} 塊的 {word}：{why}", "form.md.text", block=found[0], blocks=found)

    # -- prompts

    def texts(self) -> list[tuple[int | None, str, Pass]]:
        """(block, prompt, pass) of everything that is written by the user."""
        plan = self.plan
        if plan.kind == "pack" or not self.renders:
            return []
        if plan.kind != "whole":
            return [(p.n, p.prompt, p) for p in self.renders]
        edits = plan.form["md"]["edits"]
        return [(n, str(edits.get(str(n)) or "") or plan.blocks[n - 1]["prompt"], self.renders[0]) for n in plan.span]

    def prompts(self) -> None:
        plan, form = self.plan, self.plan.form
        texts = self.texts()
        reasons = {row["card"]: row["reason"] for row in plan.unsent}
        for n, text, item in texts:
            field, lead = self.text_field, f"第 {n} 塊：" if n else ""
            if not (_TIME_TAG.sub("", text) if n else text).strip():
                if n:
                    self.block("block_prompt_empty", f"第 {n} 塊沒有提示詞", field, block=n)
                else:
                    self.block("prompt_empty", "還沒有完整提示詞。可以讓 AI 照「想拍什麼」來寫，或自己寫"
                               if plan.draft["ai"]["wish"].strip() and self.app.cfg.llm_url else "請先寫「完整提示詞」"
                               if not self.app.cfg.llm_url else "請先在「想拍什麼」寫一句話，或自己寫「完整提示詞」", field)
                continue
            tags = forms.tags_in(text)
            if item.mode not in forms.REF_MODES:
                if tags:
                    self.warn("tags_in_frame_mode", f"{lead}首尾幀和文生影片不使用素材標籤，{forms.tag_of(tags[0])} 會當成一般文字", field, block=n)
                continue
            # with the source sound and no recording, <Audio 1> is the sound track of video 1 (it has no card)
            own = item.audio == "forced" and not any(k.startswith("audio") for k in plan.cards)
            for key in tags:
                if key not in item.sent and not (own and key == "audio:1"):
                    why = "這格沒有素材" if key not in plan.cards else reasons.get(key) or "這一塊沒有送出這個素材"
                    valid = key in forms.CARD_KEYS
                    tag = forms.tag_of(key)
                    self.block("tag_not_sent", f"{lead}提示詞用了 {tag}，但{why if valid else '沒有這個編號'}。請修改提示詞或素材", field,
                               block=n, tag=tag, card=key)
        weighted = [n for n, text, _ in texts if loras.has_weight_syntax(text)]
        if weighted:
            self.warn("weight_syntax", "提示詞有 (詞:1.2) 這種權重寫法，H3 會把它當成一般文字", self.text_field, block=weighted[0])
        self.parts(texts)
        self.filling()
        self.stamp()

    def parts(self, texts: list[tuple[int | None, str, Pass]]) -> None:
        plan = self.plan
        for n, text, item in texts:
            count = len(forms.split_parts(text))
            if plan.kind == "whole":
                if count > 1:
                    self.warn("parts_one_window", f"第 {n} 塊的提示詞裡有 ||，整片一次生成時每一塊只能是一段", self.text_field, block=n)
                    return
            elif count > 1 and not item.windowed:
                self.warn("parts_one_window", (f"第 {n} 塊的" if n else "") + f"提示詞分成 {count} 段，但這次不會分窗口，"
                          "分隔符號 || 會原樣送出", self.text_field, block=n)
                if n:
                    return
        if plan.kind != "single" or not self.renders:
            return
        item = self.renders[0]
        count = len(forms.split_parts(item.prompt))
        guided = item.mode in forms.REF_MODES and "video:1" in item.written and "video:1" not in plan.aux
        if item.windowed and count and not guided and count != len(item.windows):
            self.confirm("window_parts", f"影片會分成 {len(item.windows)} 個窗口，提示詞有 {count} 段。"
                         + ("每個窗口都用同一段提示詞，動作會重複" if count == 1 else "段數不同，內容會對不上時間"), "form.prompt",
                         actions=[("back", "回去修改"), ("split_shots", "按 [Shot] 標記分段"), ("llm_parts", "請 AI 分段"), ("keep", "照樣生成")],
                         windows=len(item.windows), parts=count)

    def canvas_length(self) -> None:
        """tela needs a canvas at least as long as the render (seen live: "canvas has 48 frames, 56 needed")."""
        plan, card = self.plan, self.plan.cards.get("video:1")
        have = canvas_frames(card) if card else 0
        if not have or plan.kind == "pack":
            return
        if plan.kind == "single":
            if have < numbers.MIN_FRAMES:
                self.block("canvas_short", f"局部重繪的底片至少要 {numbers.MIN_FRAMES / numbers.FPS:.1f} 秒", "cards.video:1")
            elif plan.canvas_cut:
                self.warn("canvas_short", f"底片不夠長，輸出會縮短成 {plan.passes[0].frames / numbers.FPS:.2f} 秒", "form.seconds")
            return
        for item in self.renders:
            if item.mode not in forms.REF_MODES or not item.block:
                continue
            where = f"第 {item.n} 塊：" if item.n else ""
            if item.block["sound"] == "source":
                self.block("inpaint_sound", f"{where}局部重繪不能用 @sound source，請刪掉這一行，並把聲音設成「原片聲音」",
                           "form.md.text", block=item.n)
            block, hold = item.block, float((plan.doc or {}).get("header", {}).get("hold") or 0)
            lead = numbers.lead_frames(block["start"], block["transition"], bool(block["continue"] or block["relay"])) if item.n else 0
            first = numbers.frame_at(block["start"]) - lead - numbers.frame_at(hold)
            if first + item.frames > have:
                self.block("canvas_short", f"{where}局部重繪要讀到影片 1 的 {(first + item.frames) / numbers.FPS:.2f} 秒，"
                           f"但影片只到 {have / numbers.FPS:.2f} 秒。請把這一塊的結束時間提早", "form.md.text", block=item.n)

    def filling(self) -> None:
        plan, form = self.plan, self.plan.form
        item = plan.main
        if item is None or plan.kind == "pack":
            return
        filled, reason = fill_state(plan, item)
        ref = item.mode in forms.REF_MODES
        if filled:
            swap = item.mode == "replace"           # live test: one sentence often leaves the person of the clip unchanged
            self.warn("autofill_on", "送出時會自動補上模型需要的格式"
                      + ("。只寫一句話時，人物常常換不乾淨，建議先請 AI 撰寫完整提示詞" if swap else ""), "form.auto_fill")
        elif ref and form["auto_fill"] and not plan.remake_model and item.prompt.strip():
            self.warn("autofill_off", f"這次照原文送出：{reason}", "form.auto_fill")
        if filled:
            self.same_person(item)
        looks = {f"image:{n}": look for n, look in form["looks"].items() if set(look) - {"scene"}}
        write = [("write_looks", "寫進提示詞")]
        if not looks:
            return
        if not filled:
            if not (plan.draft["stamp"] and plan.draft["ai"]["looks_in_text"]):
                self.warn("looks_unused", "人物／環境卡只在自動補上格式時才會用到，這次不會送出", "form.looks", actions=write)
            return
        pictures = [k for k in item.sent if k.startswith("image")]
        lost = [k for k in looks if k not in pictures]
        people = [k for k in pictures if any(looks.get(k, {}).get(x) for x in forms.LOOK_PERSON)]
        if people and people[0] != pictures[0]:
            self.warn("looks_unused", f"{_names(people[:1])}的人物卡會被套在第一張人物圖（{_names(pictures[:1])}）上", "form.looks", actions=write)
        elif lost or len(people) > 1:
            self.warn("looks_unused", f"只會採用第一張人物卡，{_names(lost + people[1:])}的人物／環境卡不會用到", "form.looks", actions=write)
        environment = [k for k in pictures if any(looks.get(k, {}).get(x) for x in forms.LOOK_ENV)]
        moves = [p for p in forms.split_parts(item.prompt) if _MOVES.search(p) and not _SWAPS.search(p)]
        if environment and moves:
            why = "場景只看圖片" if all(self.scene_picture(pictures, p) for p in moves) else "也沒有指定場景圖"
            self.warn("looks_env_dropped", f"這是動作遷移的句子，環境卡的文字不會用到，{why}", "form.looks", actions=write)

    def scene_picture(self, pictures: list[str], text: str) -> bool:
        """Does the fill treat one of the pictures after the first as the scene?"""
        looks = self.plan.form["looks"]
        for key in pictures[1:]:
            look = looks.get(key.split(":")[1]) or {}
            person = any(look.get(x) for x in forms.LOOK_PERSON)
            if look.get("scene", not person and any(look.get(x) for x in forms.LOOK_ENV)):
                return True
        return len(pictures) > 1 and bool(_SCENE.search(text))

    def same_person(self, item: Pass) -> None:
        plan = self.plan
        pictures = [k for k in item.sent if k.startswith("image")]
        if len(pictures) < 2:
            return
        first = plan.cards[pictures[0]]["person"]
        scene = self.scene_picture(pictures, item.prompt)
        doubtful = [k for k in pictures[1:] if plan.cards[k]["role"] not in ("face", "sheet")
                    and not (first and plan.cards[k]["person"] == first)
                    and not (plan.form["looks"].get(k.split(":")[1]) or {}).get("scene")]
        if doubtful and not (scene and len(pictures) == 2):
            self.warn("same_person_cards", f"自動補上格式時，會把{_names([pictures[0], *doubtful])}當成同一個人。不是同一個人時，請自己寫清楚每張圖的用途",
                      "form.auto_fill")

    def stamp(self) -> None:
        """A prompt written by the LLM: does it still fit, and does it pass the checks?"""
        draft, service = self.plan.draft, getattr(self.app, "prompts", None)
        stamp = draft["stamp"]
        if not stamp or service is None or self.plan.kind == "pack" or getattr(_busy, "on", False):
            return
        _busy.on = True                              # the prompt engine may run a preflight of its own
        try:
            answer = service.check(copy.deepcopy(draft))
        except ApiError as error:
            self.app.log.warn(f"preflight: prompt check: {error.code}")
            return
        finally:
            _busy.on = False
        now = answer.get("now") or {}                # the stamp if the user keeps the text
        rewrite = ("rewrite", "請 AI 重寫")
        old_text = ("keep", "照舊的提示詞生成")
        if wish_changed(draft) or options_changed(draft):
            what = "「想拍什麼」" if wish_changed(draft) else "給 AI 的設定（台詞、背景等）"
            self.confirm("wish_changed", f"{what}改過了，但「完整提示詞」還是照舊的寫的", "ai.wish", actions=[rewrite, old_text],
                         stamp={k: now[k] for k in ("wish_sha", "ask_sha") if k in now})
        other = swapped(draft)
        changed = [k for k in other if not self.film or (self.used(k) and not k.startswith("audio"))]
        begins = moved(draft) and "video:1" not in changed and (not self.film or self.used("video:1"))
        if changed or begins:
            what = "影片 1 改成從別的時間開始" if not changed else "首幀或尾幀換過" if self.plan.form["mode"] == "fl" else f"{_names(changed)}換過"
            self.confirm("cards_changed", f"{what}了，但提示詞還是照舊的素材寫的", self.text_field,
                         actions=[("back", "回去修改") if self.film else rewrite, old_text], stamp=_kept(stamp, now, set(other) - set(changed)))
        stale = [str(x) for x in answer.get("stale") or []]
        if stale:
            self.warn("prompt_stale", "提示詞寫好之後，設定已經改變：" + "、".join(stale[:6]), self.text_field,
                      actions=[rewrite, ("keep_prompt", "保留這份提示詞")],
                      stamp={k: v for k, v in now.items() if k not in ("wish_sha", "ask_sha")})
        text = draft["form"]["md"]["text"] if self.film else draft["form"]["prompt"]
        if stamp["prompt_sha"] and stamp["prompt_sha"] in _digests(text):
            errors = [e for part in answer.get("parts") or [] for e in part.get("errors") or []]
            if errors:
                texts = [str(e.get("text") or e.get("code") or "") if isinstance(e, dict) else str(e) for e in errors[:4]]
                self.confirm("prompt_failed", "AI 寫的提示詞沒有通過檢查：" + "；".join(texts), self.text_field,
                             actions=[("back", "回去修改"), rewrite, ("keep", "照樣生成")], count=len(errors))

    # -- length, memory, output

    def lengths(self) -> None:
        plan, form = self.plan, self.plan.form
        most = int(self.app.cfg.max_frames)
        long = [p for p in self.renders if p.frames > most and not p.windowed]
        if long:
            worst = max(long, key=lambda p: p.frames)
            limit = f"超過 {most} 幀（約 {most / numbers.FPS:.0f} 秒）"
            tail = "，顯示卡記憶體可能放不下，會變得很慢"
            keep = ("keep", "仍要一次生成")
            if plan.kind == "single":
                guided = worst.mode in forms.REF_MODES and "video:1" in worst.written
                follow = guided and form["follow"]
                actions = [("trim10", "截取前 10 秒")] if follow else []
                actions += [("by_cuts", "按鏡頭分段")] if guided else []
                actions += [] if form["cn"]["on"] else [("windows", "分段計算（分窗口）")]
                actions += [] if follow else [("seconds10", "改成 10 秒")]
                self.confirm("long_pass", f"這次一次要算 {worst.frames} 幀（{worst.frames / numbers.FPS:.1f} 秒），{limit}{tail}",
                             "cards.video:1" if follow else "form.seconds", actions=[*actions, keep], frames=worst.frames)
            else:
                found = [p.n for p in long if p.n] or list(plan.span)
                word = "鏡" if plan.kind == "pack" else "塊"
                self.confirm("long_pass", f"第 {_blocks(found)} {word}一次要算{limit}{tail}",
                             "pack.id" if plan.kind == "pack" else "form.md.text", block=found[0],
                             actions=[keep] if plan.kind == "pack" else [("segment", "改成分窗口"), keep], blocks=found, frames=worst.frames)
        item = plan.main
        if item is None:
            return
        gigabytes = _memory(plan, item)
        limit_gb = float(self.app.cfg.mem_warn_gb)
        if gigabytes > limit_gb:
            advice = "建議改用逐塊生成" if plan.kind == "whole" else "建議縮短長度、降低尺寸或關掉放大"
            self.warn("memory", f"完成的影片在 ComfyUI 裡約需 {gigabytes:.1f} GB 記憶體，{advice}",
                      "form.md.render" if plan.kind == "whole" else "form.seconds", gb=round(gigabytes, 1))
        high = next((p for p in self.renders if p.size and min(p.size) > SIZE_WARN), None)
        if high:
            self.warn("size_high", f"短邊 {min(high.size)} 高於建議的 {SIZE_WARN}，會更慢也更佔顯示卡記憶體", "form.side", block=high.n)

    def output(self) -> None:
        plan, form = self.plan, self.plan.form
        problem = prefix_problem(form["output"]["prefix"])
        if problem:
            self.block("prefix_invalid", problem, "form.output.prefix")
        if plan.kind in ("blocks", "pack") and not form["output"]["save"]:
            self.warn("save_forced", "逐塊生成和製作包一定要存到 output，已自動開啟", "form.output.save")

    def notes(self) -> None:
        plan, form = self.plan, self.plan.form
        changed = next((p for p in self.renders if p.audio_reason), None)
        if changed:
            self.warn("audio_generated", (f"第 {changed.n} 塊：" if changed.n else "") + changed.audio_reason, "form.audio", block=changed.n)
        cfg = _cfg(plan)
        windowed = any(p.windowed for p in self.renders)
        if windowed and cfg > 1:
            self.warn("cfg_windows", "分窗口時 CFG 固定為 1", "form.cfg")
        if form["neg"].strip() and self.renders and (windowed or cfg <= 1):
            self.warn("neg_inactive", "分窗口時不使用反向提示詞" if windowed else "CFG 是 1 時不使用反向提示詞", "form.neg")
        if plan.unsent and plan.kind != "pack":
            groups: dict[str, list[str]] = {}
            for row in plan.unsent:
                groups.setdefault(row["reason"], []).append(row["card"])
            text = "；".join(f"{_names(keys)}（{reason}）" for reason, keys in groups.items())
            self.warn("cards_unsent", f"這些素材這次不會送給模型當參考：{text}", f"cards.{plan.unsent[0]['card']}", cards=plan.unsent)
        silent = [k for k in forms.CARD_KEYS if k.startswith("audio") and any(k in p.sent for p in self.renders)
                  and not plan.cards[k]["desc"].strip()]
        if silent:
            self.warn("desc_missing_audio", f"{_names(silent)}沒有說明。AI 聽不到聲音，請 AI 撰寫前先填內容，例如誰在說什麼", f"cards.{silent[0]}")


# ---------------------------------------------------------------- numbers

def _preset(plan: Plan) -> str:
    """The name the page shows (gen.preset.* in static/js/i18n/gen.js)."""
    names = {"turbo8": "快速 8 步", "std25": "標準 25 步", "pika6": "Pika 6 步", "default": "引擎自動", "remake": "Remake 6 步"}
    return names.get(plan.preset_id) or str(plan.preset.get("name") or plan.preset_id)


def _kept(old: dict[str, Any], now: dict[str, Any], others: set[str]) -> dict[str, Any]:
    """The cards of a stamp after 照舊的提示詞生成. `others`: changed too, but not used now, so nobody was asked about them."""
    if not now:
        return {}
    before = {x.rsplit(":", 2)[0]: x for x in old["cards"]}
    return {"cards": [before[k] if (k := x.rsplit(":", 2)[0]) in others else x for x in now["cards"]], "trim": now["trim"]}


def _digests(text: str) -> set[str]:
    return {hashlib.sha256(t.encode("utf-8", "replace")).hexdigest() for t in (text, text.strip())}


def _cfg(plan: Plan) -> float:
    value = plan.form["cfg"] if not plan.remake and plan.form["cfg"] != "" else plan.preset.get("cfg")
    return float(value) if isinstance(value, (int, float)) else 1.0


def _scale(plan: Plan) -> float:
    up = plan.form["up"]
    if up["mode"] == "latent":
        return float(up["scale"])
    return (4.0 if up["pixel"].endswith("-x4") else 2.0) if up["mode"] == "pixel" else 1.0


def _memory(plan: Plan, item: Pass) -> float:
    """GB (decimal) of the finished clip as float32."""
    w, h = item.size or numbers.area_guess(plan.form["side"])
    return numbers.mem_bytes(item.frames, w, h) * _scale(plan) ** 2 / 1e9


def _steps(plan: Plan) -> int:
    """Sampling steps, 0 = tela decides."""
    form, up = plan.form, plan.form["up"]
    own = int(plan.preset.get("steps_n") or 0)
    if up["mode"] == "latent" and up["how"] == "split":
        return int(up["s1"] or own or 6) + int(up["s2"])        # the plugin splits 6 steps when tela decides
    if form["steps"] != "":
        return int(form["steps"])
    return 0 if form["sampler"] == "piflow" else own


def _numbers(plan: Plan) -> dict[str, Any]:
    item = plan.main
    if item is None:
        return copy.deepcopy(_EMPTY["numbers"])
    w, h = item.size or (0, 0)
    text = f"{w}×{h}" if item.size else ""
    scale = _scale(plan)
    if text and scale != 1:
        text += f" → {round(w * scale)}×{round(h * scale)}"
    parts = len(item.windows) if plan.kind == "whole" else max(1, len(forms.split_parts(item.prompt)))
    return {"frames": item.frames, "seconds": round(item.frames / numbers.FPS, 2), "w": w, "h": h, "size": text,
            "side_high": bool(item.size and min(item.size) > SIZE_WARN), "steps": _steps(plan),
            "passes": sum(1 for p in plan.passes if p.frames), "windowed": item.windowed, "windows": item.windows, "parts": parts,
            "mem_gb": round(_memory(plan, item), 1)}


def _effective(check: _Check, plan: Plan) -> dict[str, Any]:
    form, item = plan.form, plan.main
    cfg = 1.0 if plan.windowed else _cfg(plan)
    filled, reason = fill_state(plan, item)
    sampler = form["sampler"] if not plan.remake and form["sampler"] else str(plan.preset.get("sampler") or "")
    pinned = sampler in forms.MULTISTEP
    mode = item.mode if item else plan.mode
    ref = plan.mode in forms.REF_MODES
    locked: list[str] = []
    if plan.remake:
        locked += ["form.preset", *(f"form.{k}" for k in graph.REMAKE_BLANK), "form.follow", "form.auto_fill"]
    if plan.windowed:
        locked += ["form.cfg", "form.neg"]
    elif cfg <= 1:
        locked.append("form.neg")
    if pinned:
        locked.append("form.window.blend")
    if form["up"]["mode"] == "latent" and form["up"]["how"] == "split":
        locked.append("form.steps")
    if plan.kind == "single" and ref and form["follow"] and "video:1" in (item.written if item else []):
        locked.append("form.seconds")
    if plan.kind == "whole":
        locked += ["form.window.on"]
        from . import md
        if plan.span and md.segment_window(plan.blocks[plan.span[0] - 1]["segment"]):
            locked += ["form.window.frames", "form.window.overlap"]
    if plan.kind != "single":
        locked += ["form.follow", "form.seconds"]
    if plan.kind in ("blocks", "pack"):
        locked.append("form.output.save")
    if plan.kind == "pack" or not ref:
        locked.append("form.auto_fill")
    if form["inpaint"]["on"]:
        locked.append("form.face.mode")
    return {"mode": mode, "preset": plan.preset_id, "preset_name": str(plan.preset.get("name") or plan.preset_id),
            "audio": item.audio if item else form["audio"], "audio_reason": item.audio_reason if item else "", "cfg": cfg,
            "neg": bool(form["neg"].strip()) and not plan.windowed and cfg > 1,
            "blend": "pin" if pinned else form["window"]["blend"], "face": check.face_of(item) if item else "off",
            "remake": plan.remake, "autofill": filled, "autofill_reason": reason,
            "save": form["output"]["save"] or plan.kind in ("blocks", "pack"), "locked": list(dict.fromkeys(locked))}


def _film(plan: Plan) -> dict[str, Any] | None:
    if plan.kind == "single":
        return None
    rows = []
    if plan.kind == "pack":
        by_number = {p.n: p for p in plan.passes}
        for n in range(1, len((plan.pack or {}).get("shots") or []) + 1):
            item = by_number.get(n)
            seconds = float(plan.pack["shots"][n - 1].get("seconds") or 5)
            rows.append({"n": n, "frames": item.frames if item else numbers.frames_for(max(0.5, seconds)),
                         "windows": len(item.windows) if item else 1, "picked": item is not None, "used": item is not None})
        return {"blocks": rows, "join": plan.join, "sound": plan.sound}
    from . import md
    if plan.doc is None or plan.doc["errors"]:
        return {"blocks": [], "join": "none", "sound": "keep"}
    by_number = {p.n: p for p in plan.passes}
    owners = set(numbers.owner_map([plan.blocks[n - 1] for n in plan.span], plan.passes[0].windows)) \
        if plan.kind == "whole" and plan.passes else set()
    for block in plan.blocks:
        n, item = block["n"], by_number.get(block["n"])
        frames = 0 if block["passthrough"] else numbers.pass_frames(
            block["start"], block["end"], block["transition"], bool(block["continue"] or block["relay"]))
        window = md.segment_window(block["segment"])
        count = len(item.windows) if item and item.windows else len(numbers.window_plan(frames, *window)) if window and frames else 1
        rows.append({"n": n, "frames": frames, "windows": count, "picked": n in plan.picks,
                     "used": n in owners if plan.kind == "whole" else n in plan.picks})
    return {"blocks": rows, "join": plan.join, "sound": plan.sound}


_PROFILE_NAMES = {"checkpoint": "主模型", "text_encoder": "文字編碼器", "vae_encode": "VAE 編碼精度", "spark": "Spark 加速",
                  "vae_dec": "VAE 解碼精度", "loras": "LoRA（包含採樣預設的 LoRA）", "engine": "引擎設定"}


def _reload(app: Any, plan: Plan) -> dict[str, Any]:
    jobs = getattr(app, "jobs", None)
    last = jobs.last_profile() if jobs is not None else None
    if not last:
        return {"will": False, "changes": []}
    now = graph.profile_of(app, plan)
    changes = [name for key, name in _PROFILE_NAMES.items() if key in last and last[key] != now[key]
               and not (key == "engine" and not (last[key] and now[key]))]
    return {"will": bool(changes), "changes": changes}


_EMPTY: dict[str, Any] = {
    "ok": False, "issues": [],
    "numbers": {"frames": 0, "seconds": 0, "w": 0, "h": 0, "size": "", "side_high": False, "steps": 0, "passes": 0,
                "windowed": False, "windows": [], "parts": 0, "mem_gb": 0},
    "effective": {"mode": "", "preset": "", "preset_name": "", "audio": "", "audio_reason": "", "cfg": 1.0, "neg": False,
                  "blend": "warmup", "face": "off", "remake": False, "autofill": False, "autofill_reason": "", "save": True,
                  "locked": []},
    "cards": {"sent": [], "unsent": []}, "loras": [], "triggers": "", "reload": {"will": False, "changes": []},
    "same_as": "", "hash": "", "film": None, "output": {"folder": "", "example": ""}, "prompt_final": "",
}


def run(app: Any, draft: dict[str, Any], *, fill: bool = False, prompt: bool = True) -> dict[str, Any]:
    """The Preflight of 4.10. Never raises for something the user can repair.

    fill    also ask the plugin for the final prompt (display only)
    prompt  False leaves out the checks of the written prompt
    """
    out = copy.deepcopy(_EMPTY)
    problems = forms.number_problems(draft)
    issues = [{"code": "number_invalid", "level": "block", "text": text, "field": field, "block": None, "actions": [], "details": {}}
              for field, text in problems]
    try:
        plan = graph.resolve(app, draft)
    except ApiError as error:
        field = str(error.details.get("field") or "")
        if not any(i["field"] == field for i in issues):
            issues.append({"code": "number_invalid", "level": "block", "text": error.message, "field": field, "block": None,
                           "actions": [], "details": {"reason": error.code}})
        out["issues"] = issues
        return out
    check = _Check(app, plan, prompt)
    check.issues = issues
    check.all()
    out["numbers"] = _numbers(plan)
    out["effective"] = _effective(check, plan)
    sent = {k for p in plan.passes for k in p.sent}
    out["cards"] = {"sent": [k for k in forms.CARD_KEYS if k in sent], "unsent": plan.unsent}
    out["loras"], out["triggers"] = graph.lora_list(plan), plan.words
    out["reload"] = _reload(app, plan)
    if out["reload"]["will"]:
        check.warn("reload", "這次要先重新載入模型，會比較久。改變的是：" + "、".join(out["reload"]["changes"]), "models.checkpoint")
    out["film"] = _film(plan)
    item = plan.main
    out["output"] = output_example(app, plan.form["output"]["prefix"], item.size if item else None) \
        if not prefix_problem(plan.form["output"]["prefix"]) else {"folder": "", "example": ""}
    seed = plan.draft["seed"]
    if seed["mode"] == "fixed" and plan.kind != "pack" and plan.passes:
        out["hash"] = graph.from_plan(app, plan, job_id="", seed=seed["value"]).hash
        jobs = getattr(app, "jobs", None)
        if plan.kind == "single" and jobs is not None:
            out["same_as"] = jobs.same_hash(out["hash"]) or ""
            if out["same_as"]:
                check.confirm("same_graph", "還沒有改任何東西，現在生成會得到同一支影片", "seed.value",
                              actions=[("new_seed", "換種子"), ("show", "看上次結果"), ("keep", "仍要送出")], job=out["same_as"])
    if fill:
        try:
            out["prompt_final"] = fill_preview(app, draft, plan)["prompt"]
        except ApiError:                             # offline: the text without the filling
            out["prompt_final"] = graph.final_text(item.prompt, plan.words) if item else ""
    order = {"block": 0, "confirm": 1, "warn": 2}
    out["issues"] = sorted(check.issues, key=lambda i: order[i["level"]])
    out["ok"] = not any(i["level"] == "block" for i in out["issues"])
    return out
