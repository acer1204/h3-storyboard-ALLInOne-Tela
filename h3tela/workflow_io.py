"""ComfyUI workflow files: a job as a workflow (F162), and a workflow or API graph as a Draft (F116, F162)."""
from __future__ import annotations

import copy
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any

from . import forms, graph, loras
from .errors import ApiError
from .security import inside

STUDIO = "FeiHouEasyH3TelaStudio"
MODELS = "FeiHouEasyH3TelaModels"
MEDIA = "FeiHouEasyH3Media"
STACK = "FeiHouEasyH3LoraStack"
PACK = "FeiHouEasyH3ProductionPackLoader"
SHOTS = "FeiHouEasyH3ShotPrompts"
OFF = (2, 4)                                             # muted, bypassed: counts as not connected (T45)
IN_ORDER, BY_HAND = "顺序生成", "手动设置"
SEED_MODES = {"randomize": "random", "fixed": "fixed", "increment": "inc", "decrement": "dec"}
MAX_NODES = 5000
# what the plugin takes for a key that is missing in a form, where a new draft of ours has another value
PLUGIN_FORM = {"mode": "replace", "audio": "", "auto_fill": True, "ratio": "auto", "face_blur": "自动"}

# widget names of the nodes, in the order of `widgets_values`
WIDGETS: dict[str, tuple[str, ...]] = {
    STUDIO: ("studio", "seed", "control_after_generate", "studio_panel"),
    MODELS: ("checkpoint", "text_encoder", "vae_encode", "spark", "vram_budget", "tela_path", "tela_status"),
    PACK: ("source", "shotlist_file", "audio_file", "shot_index", "start", "prompt_language", "package_id",
           "continuous_runtime_config", "continuation", "context_frames", "continue_video", "use_pack"),
    SHOTS: ("prompt_text", "md_path", "start", "shot_numbers"),
}


# ---------------------------------------------------------------- export

def _widget(name: str, kind: str = "STRING", **more: Any) -> dict[str, Any]:
    return {"name": name, "type": kind, "widget": {"name": name}, "link": None, **more}


def _node(ident: int, kind: str, pos: tuple[int, int], size: tuple[int, int], order: int, inputs: list[dict[str, Any]],
          outputs: list[dict[str, Any]], values: list[Any], named: dict[str, Any], **properties: Any) -> dict[str, Any]:
    return {"id": ident, "type": kind, "pos": list(pos), "size": list(size), "flags": {}, "order": order, "mode": 0,
            "inputs": inputs, "outputs": outputs, "properties": {"Node name for S&R": kind, **properties},
            "widgets_values": values, "widgets_values_named": named}


def _split_path(path: str) -> tuple[str, str, str]:
    """(file name, subfolder, storage) of a `studio_media` path."""
    storage = "input"
    found = re.fullmatch(r"(.*) \[(input|output|temp)\]", path)
    if found:
        path, storage = found.group(1), found.group(2)
    folder, _, name = path.replace("\\", "/").rpartition("/")
    return name, folder, storage


def export(app: Any, job: dict[str, Any], *, local: bool = False) -> dict[str, Any]:
    """The workflow of a job, ready to be opened in ComfyUI. The pack folder is only written for local clients."""
    from . import md

    prompt = copy.deepcopy(job["sent"].get("prompt") or {})
    if not prompt:
        if job["kind"] == "pack":
            raise ApiError(409, "wrong_state", "這次還沒有送出，沒有可以匯出的工作流")
        prompt = graph.build(app, job["draft"], job.get("check") or {}, job_id=job["id"], seed=job["seed"]).prompt
    by_class = {str(node.get("class_type")): node["inputs"] for node in prompt.values() if isinstance(node, dict)}
    studio, models = by_class[STUDIO], by_class[MODELS]
    form = json.loads(studio["studio"])
    plan = job.get("plan") or {}
    picks, total = plan.get("picks"), int(plan.get("total") or 0)
    if form["md"]["text"].strip():
        text = graph._JOB_LINE.sub("", form["md"]["text"], count=1)
        total = total or len(md.parse(text)["blocks"])
        start, chosen = md.pick_values(picks or job["draft"]["film"]["picks"], total)     # the whole selection, not the last run
        form["md"].update(text=text, start=start, numbers=chosen, merge=job["draft"]["film"]["join"] != "none")
    links: list[list[Any]] = []
    nodes: list[dict[str, Any]] = []

    def link(source: int, target: int, slot: int, kind: str) -> int:
        links.append([len(links) + 1, source, 0, target, slot, kind])
        return len(links)

    stack = by_class.get(STACK)
    rows = [row for row in (stack or {}).values() if isinstance(row, dict)]
    if rows:
        ident = link(6, 5, 6, "FEIHOU_MERGE_LORA_STACK")
        named: dict[str, Any] = {"divider": {}, "FeiHouEasyH3LoraHeaderWidget": {"type": "FeiHouEasyH3LoraHeaderWidget"}}
        named.update({f"lora_{i}": row for i, row in enumerate(rows, 1)})
        named.update({"divider#2": {}, "+ 添加 LoRA": ""})
        nodes.append(_node(6, STACK, (-690, 420), (504, 110 + 26 * len(rows)), 0,
                           [{"name": "optional_lora_stack", "shape": 7, "type": "FEIHOU_MERGE_LORA_STACK", "link": None}],
                           [{"name": "lora_stack", "type": "FEIHOU_MERGE_LORA_STACK", "links": [ident]}],
                           list(named.values()), named))
    bundle = link(5, 2, 2, "MINIMAX_H3_BUNDLE")
    values = {name: models.get(name, "") for name in WIDGETS[MODELS]}
    nodes.append(_node(5, MODELS, (-690, 64), (504, 290), 2,
                       [_widget(n, "STRING" if n in ("vram_budget", "tela_path") else "COMBO") for n in WIDGETS[MODELS][:6]]
                       + [{"name": "lora_stack", "shape": 7, "type": "FEIHOU_MERGE_LORA_STACK", "link": 1 if rows else None}],
                       [{"name": "h3_bundle", "type": "MINIMAX_H3_BUNDLE", "links": [bundle]}], list(values.values()), values))

    cards = []
    for row in json.loads(studio.get("studio_media") or "[]"):
        name, folder, storage = _split_path(row["path"])
        card = {"media_type": row["media_type"], "ordinal": row["slot"] - forms.SLOT_BASE[row["media_type"]], "filename": name,
                "subfolder": folder, "storage": storage, "audio_trim": row.get("trim") or ""}
        if row.get("opts"):
            card["video_opts"] = row["opts"]
        cards.append(card)
    media = link(1, 2, 3, "FEIHOU_H3_MEDIA")
    nodes.append(_node(1, MEDIA, (-138, 64), (460, 1000), 1,
                       [{"label": " ", "name": "image_1", "type": "IMAGE", "link": None},
                        {"label": " ", "name": "video_1", "type": "IMAGE,VIDEO", "link": None},
                        {"label": " ", "name": "audio_1", "type": "AUDIO", "link": None}],
                       [{"name": "h3_media", "type": "FEIHOU_H3_MEDIA", "links": [media]}], [], {}, feihou_h3_embedded_media=cards))

    loader, shot_link = by_class.get(PACK), None
    if loader:
        everything = not picks or len(picks) == total
        numbers_ = "1" if everything else md.pick_values(picks, max(picks) + 1)[1]
        values = {name: loader.get(name, "") for name in WIDGETS[PACK]}
        values.update(source=values["source"] if local else "", start=IN_ORDER if everything else BY_HAND, shot_index=numbers_)
        shot_link = link(7, 2, 4, "FEIHOU_H3_PRODUCTION_SHOT")
        kinds = {"prompt_language": "COMBO", "continuation": "COMBO", "context_frames": "COMBO", "start": "COMBO", "use_pack": "BOOLEAN"}
        order = ("source", "shotlist_file", "audio_file", "shot_index", "prompt_language", "package_id",
                 "continuous_runtime_config", "continuation", "context_frames", "use_pack", "continue_video", "start")
        nodes.append(_node(7, PACK, (-690, 640), (508, 460), 3, [_widget(n, kinds.get(n, "STRING")) for n in order],
                           [{"name": "production_shot", "type": "FEIHOU_H3_PRODUCTION_SHOT", "links": [shot_link]}],
                           list(values.values()), values))
    values = {"studio": json.dumps(form, ensure_ascii=False, separators=(",", ":")), "seed": studio["seed"],
              "control_after_generate": "fixed", "studio_panel": ""}
    nodes.append(_node(2, STUDIO, (366, 52), (1565, 1000), 4,
                       [_widget("studio"), _widget("seed", "INT"),
                        {"name": "h3_bundle", "shape": 7, "type": "MINIMAX_H3_BUNDLE", "link": bundle},
                        {"name": "h3_media", "shape": 7, "type": "FEIHOU_H3_MEDIA", "link": media},
                        {"name": "production_shot", "shape": 7, "type": "FEIHOU_H3_PRODUCTION_SHOT", "link": shot_link}],
                       [{"name": "images", "type": "IMAGE", "links": []}, {"name": "audio", "type": "AUDIO", "links": []},
                        {"name": "fps", "type": "FLOAT", "links": []}], list(values.values()), values))
    # not the job id: a prompt that carries it is taken for a late successor of that job and followed or canceled
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, f"h3tela:{job['id']}"))
    return {"id": ident, "revision": 0, "last_node_id": max(n["id"] for n in nodes), "last_link_id": len(links), "nodes": nodes,
            "links": links, "groups": [], "config": {}, "extra": {}, "version": 0.4}


# ---------------------------------------------------------------- reading a workflow

def _bad(text: str) -> ApiError:
    return ApiError(400, "bad_request", text)


class _Node:
    """One node of either format: `values` by input name, `links` to the nodes that feed an input."""

    def __init__(self, ident: str, kind: str, values: dict[str, Any], links: dict[str, str], mode: int = 0,
                 cards: list[Any] | None = None):
        self.id, self.kind, self.values, self.links = ident, kind, values, links
        self.off = mode in OFF
        self.cards = cards


def _read_api(data: dict[str, Any]) -> dict[str, _Node]:
    out = {}
    for ident, node in data.items():
        if not isinstance(node, dict) or not isinstance(node.get("class_type"), str):
            continue
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        links = {k: str(v[0]) for k, v in inputs.items() if isinstance(v, list) and len(v) == 2 and isinstance(v[1], int)}
        out[str(ident)] = _Node(str(ident), node["class_type"], {k: v for k, v in inputs.items() if k not in links}, links)
    return out


def _read_ui(nodes: Any, links: Any) -> dict[str, _Node]:
    if not isinstance(nodes, list) or len(nodes) > MAX_NODES:
        raise _bad("看不懂這個工作流檔案")
    origin: dict[str, str] = {}
    for link in links if isinstance(links, list) else []:
        if isinstance(link, list) and len(link) >= 5:
            origin[str(link[0])] = str(link[1])
        elif isinstance(link, dict):                      # inside a subgraph
            origin[str(link.get("id"))] = str(link.get("origin_id"))
    out = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("type"), str):
            continue
        kind, raw = node["type"], node.get("widgets_values")
        values: dict[str, Any] = {}
        if isinstance(raw, dict):
            values.update(raw)
        elif isinstance(raw, list):
            if kind == STACK:
                rows = [x for x in raw if isinstance(x, dict) and "lora" in x]
                values.update({f"lora_{i}": row for i, row in enumerate(rows, 1)})
            else:
                values.update(zip(WIDGETS.get(kind, ()), raw))
        named = node.get("widgets_values_named")
        if isinstance(named, dict):
            if kind == STACK and any(k.startswith("lora_") for k in named):
                values = {}
            values.update(named)
        fed = {}
        for item in node.get("inputs") if isinstance(node.get("inputs"), list) else []:
            if isinstance(item, dict) and str(item.get("link")) in origin:
                fed[str(item.get("name"))] = origin[str(item["link"])]
        properties = node.get("properties") if isinstance(node.get("properties"), dict) else {}
        cards = properties.get("feihou_h3_embedded_media")
        out[str(node.get("id"))] = _Node(str(node.get("id")), kind, values, fed, node.get("mode") or 0,
                                         cards if isinstance(cards, list) else None)
    return out


def _nodes(workflow: Any) -> dict[str, _Node]:
    if not isinstance(workflow, dict):
        raise _bad("請提供工作流 JSON")
    if isinstance(workflow.get("prompt"), dict) and "nodes" not in workflow:
        workflow = workflow["prompt"]
    if "nodes" not in workflow:
        return _read_api(workflow)
    nodes = _read_ui(workflow["nodes"], workflow.get("links"))
    if not any(n.kind == STUDIO for n in nodes.values()):
        definitions = workflow.get("definitions") if isinstance(workflow.get("definitions"), dict) else {}
        for part in definitions.get("subgraphs") if isinstance(definitions.get("subgraphs"), list) else []:
            if isinstance(part, dict) and isinstance(part.get("nodes"), list):
                inner = _read_ui(part["nodes"], part.get("links"))
                if any(n.kind == STUDIO for n in inner.values()):
                    return inner
    return nodes


def _seconds(text: str) -> float:
    """One end of a trim as the plugin reads it: `mm:ss:mmm`, `mm:ss` or seconds."""
    parts = text.strip().split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 1000
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return max(0.0, float(parts[0] or 0))
    except ValueError:
        return 0.0


def _trim(text: Any, opts: Any, info: dict[str, Any]) -> tuple[list[float], dict[str, Any] | None]:
    """(trim, opts) of our card. Written video options replace the trim."""
    first, _, last = str(text or "").partition("-")
    trim = [_seconds(first), _seconds(last)]
    if not isinstance(opts, dict):
        return trim, None
    try:
        rate = float(opts.get("fps", 24))
        real = rate or float(info.get("fps") or 24)
        skip, cap = int(opts.get("skip") or 0), int(opts.get("cap") or 0)
    except (TypeError, ValueError):
        return trim, None
    exact = [skip / real, (skip + cap) / real if cap else 0]
    # the trim is written with milliseconds; use it when it says the same
    if any(abs(a - b) * real > 1 or bool(a) != bool(b) for a, b in zip(trim, exact)):
        trim = [round(x, 3) for x in exact]
    return trim, {"fps": rate, "size": opts.get("size") or "720P"}


class _Import:
    def __init__(self, app: Any, nodes: dict[str, _Node]):
        self.app, self.nodes = app, nodes
        self.warnings: list[str] = []

    def warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    def feeding(self, node: _Node, name: str, kind: str | None = None) -> _Node | None:
        """The node behind an input, through reroutes. Muted and bypassed nodes are not there."""
        for _ in range(20):
            other = self.nodes.get(node.links.get(name, ""))
            if other is None or other.off:
                return None
            if kind is None or other.kind == kind:
                return other
            if len(other.links) != 1:
                return None
            node, name = other, next(iter(other.links))
        return None

    # -- parts

    def run(self) -> dict[str, Any]:
        found = [n for n in self.nodes.values() if n.kind == STUDIO]
        active = [n for n in found if not n.off] or found
        if not active:
            raise _bad("這個檔案裡沒有「FeiHou Easy H3 Tela Studio」節點")
        if len(active) > 1:
            self.warn("工作流裡有多個 Studio 節點，只匯入第一個")
        studio = active[0]
        raw = studio.values.get("studio")
        try:
            form = json.loads(raw) if isinstance(raw, str) and raw.strip() else copy.deepcopy(raw) if isinstance(raw, dict) else {}
        except (ValueError, RecursionError):
            raise _bad("Studio 節點的設定內容損壞，無法匯入") from None
        if not isinstance(form, dict):
            raise _bad("Studio 節點的設定內容損壞，無法匯入")
        if not form:
            self.warn("Studio 節點沒有保存設定，使用預設值")
        form = {**PLUGIN_FORM, **{k: v for k, v in form.items() if v is not None}}
        if form["mode"] not in forms.MODES:
            form["mode"] = PLUGIN_FORM["mode"]
        self.old_face(form)
        md_part = form.get("md") if isinstance(form.get("md"), dict) else {}
        shot = next((s for s in (self.feeding(studio, "production_shot", kind) for kind in (PACK, SHOTS)) if s), None)
        if shot is not None and shot.kind == SHOTS:
            text = shot.values.get("prompt_text")
            md_part = {"text": text if isinstance(text, str) else "", "start": shot.values.get("start"),
                       "numbers": shot.values.get("shot_numbers"), "render": "blocks", "edits": {}}
            form["md"] = md_part
            if not md_part["text"].strip():
                self.warn("分鏡提示詞節點讀的是檔案，內容不在工作流裡，請另外載入 md")
        ws = "pack" if shot is not None and shot.kind == PACK else \
            "md" if str(md_part.get("text") or "").strip() or shot is not None else form["mode"]
        draft = forms.default_draft(ws)
        draft.update(form=form, must=False, triggers=False)
        self.models(studio, draft)
        self.seed(studio, draft)
        if ws == "md":
            self.md(md_part, draft)
        elif ws == "pack":
            self.pack(shot, draft)
        self.cards(studio, draft)
        try:
            draft = forms.normalize(draft, ws)
        except ApiError as error:
            raise ApiError(400, error.code, f"工作流裡的設定不正確：{error.message}", error.details) from None
        if ((self.app.settings.get("lora_must") if self.app.settings is not None else None) or {}).get("loras"):
            self.warn("這份草稿已關閉必載 LoRA，內容才會和工作流相同")
        return {"ws": ws, "draft": draft, "warnings": self.warnings}

    def old_face(self, form: dict[str, Any]) -> None:
        """Forms from before 白模 have a blur level instead; the plugin turns that into 白模 (F078)."""
        face = form.get("face") if isinstance(form.get("face"), dict) else {}
        if face.get("mode") not in ("off", "white"):
            blurred = face.get("mode") == "blur" or str(form.get("face_blur") or "关") != "关"
            form["face"] = {**face, "mode": "white" if blurred else "off"}
            if blurred:
                self.warn("舊的面部模糊設定已改成白模")

    def models(self, studio: _Node, draft: dict[str, Any]) -> None:
        node = self.feeding(studio, "h3_bundle", MODELS)
        if node is None:
            self.warn("沒有找到連接的 Tela 模型節點，請自行選擇主模型")
            return
        for key in ("checkpoint", "text_encoder", "vae_encode", "spark"):
            value = node.values.get(key)
            if isinstance(value, str):
                draft["models"][key] = value
            elif key in node.links:
                self.warn(f"Tela 模型節點的 {key} 接了其他節點，沒有匯入")
        if str(node.values.get("vram_budget") or "自动") != "自动" or str(node.values.get("tela_path") or "").strip():
            self.warn("顯示卡記憶體上限和 tela 位置沒有匯入，請在「引擎」頁設定")
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        stack = self.feeding(node, "lora_stack", STACK)
        while stack is not None and stack.id not in seen:
            seen.add(stack.id)
            own = sorted(((int(k[5:]), v) for k, v in stack.values.items() if re.fullmatch(r"lora_\d{1,4}", k) and isinstance(v, dict)),
                         key=lambda item: item[0])
            found = [{"on": bool(v.get("on", True)), "lora": v["lora"], "strength": v.get("strength", 1)} for _, v in own
                     if isinstance(v.get("lora"), str) and v["lora"] not in ("", "None")]
            rows = found + rows
            stack = self.feeding(stack, "optional_lora_stack", STACK)
        if "lora_stack" in node.links and not seen:
            self.warn("LoRA 堆疊沒有匯入（節點已停用或不是 FeiHou 的堆疊）")
        unique: dict[str, dict[str, Any]] = {}
        for row in rows:                                 # a row that is off does not hide a later one that is on
            key = loras.file_key(row["lora"])
            if key not in unique or (row["on"] and not unique[key]["on"]):
                unique[key] = row
            elif row["on"]:
                self.warn(f"LoRA 堆疊裡有重複的檔案，只保留第一個：{row['lora']}")
        draft["loras"] = list(unique.values())[:loras.MAX_ROWS]

    def seed(self, studio: _Node, draft: dict[str, Any]) -> None:
        value = studio.values.get("seed")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            self.warn("種子接了其他節點或沒有保存，改用隨機種子")
            return
        mode = SEED_MODES.get(str(studio.values.get("control_after_generate")), "fixed")
        draft["seed"] = {"mode": mode, "value": int(value) & forms.MAX_SEED}

    def md(self, given: dict[str, Any], draft: dict[str, Any]) -> None:
        from . import md

        text = graph._JOB_LINE.sub("", str(given.get("text") or ""), count=1)
        blocks = md.parse(text)["blocks"]
        done = given.get("edits") if isinstance(given.get("edits"), dict) else {}
        draft["form"]["prompt"] = ""
        draft["form"]["md"] = {"text": text, "name": str(given.get("name") or ""), "render": given.get("render") or "whole", "edits": done}
        chosen: set[int] = set()
        for part in re.split(r"[,，;；、\s]+", str(given.get("numbers") or "").replace("!", "")):
            found = re.fullmatch(r"(\d{1,5})(?:-(\d{1,5}))?", part)
            if found:
                low, high = int(found[1]), int(found[2] or found[1])
                chosen.update(range(max(1, low), min(high, len(blocks)) + 1))
        if given.get("start") == BY_HAND:
            picks: list[int] | None = sorted(chosen) or None
        else:
            first = min(chosen, default=1)
            picks = None if first <= 1 else list(range(first, len(blocks) + 1))
        draft["film"]["picks"] = picks if picks is None or len(picks) < len(blocks) else None

    def pack(self, node: _Node, draft: dict[str, Any]) -> None:
        values, packs = node.values, self.app.packs
        draft["pack"]["lang"] = values.get("prompt_language") if values.get("prompt_language") in ("zh", "en") else "zh"
        for row in packs.list() if packs is not None else []:
            same = bool(values.get("package_id")) and values["package_id"] in (row.get("package_id"),
                                                                             (row.get("prepared") or {}).get("package_id"))
            try:
                same = same or bool(values.get("source")) and packs.source(row["id"]) == values["source"]
            except ApiError:
                continue
            if same:
                draft["pack"]["id"] = row["id"]
                break
        else:
            self.warn("這裡還沒有工作流用的製作包，請先匯入製作包再選擇")
        if values.get("start") == BY_HAND:
            picks: set[int] = set()
            for low, high in re.findall(r"(\d{1,4})(?:-(\d{1,4}))?", str(values.get("shot_index") or "")):
                picks.update(range(int(low), min(int(high or low), 2000) + 1))
            draft["film"]["picks"] = sorted(picks) or None

    # -- cards

    def cards(self, studio: _Node, draft: dict[str, Any]) -> None:
        rows: list[dict[str, Any]] = []
        given = studio.values.get("studio_media")
        if isinstance(given, str) and given.strip():
            try:
                found = json.loads(given)
            except (ValueError, RecursionError):
                found = []
            for row in found if isinstance(found, list) else []:
                if isinstance(row, dict) and row.get("media_type") in forms.CARD_COUNT and isinstance(row.get("slot"), int):
                    rows.append({**row, "n": row["slot"] - forms.SLOT_BASE[row["media_type"]]})
        else:
            media = self.feeding(studio, "h3_media")
            if media is not None:
                if any(re.fullmatch(r"(image|video|audio)_\d+", name) for name in media.links):
                    self.warn("素材節點接了其他節點的圖片、影片或音訊，那些素材沒有匯入")
                for row in media.cards or []:
                    if isinstance(row, dict) and isinstance(row.get("filename"), str):
                        path = "/".join(p for p in (str(row.get("subfolder") or "").strip("/\\"), row["filename"]) if p)
                        storage = row.get("storage") or "input"
                        rows.append({"media_type": str(row.get("media_type") or "").lower(), "n": row.get("ordinal"),
                                     "path": path if storage == "input" else f"{path} [{storage}]", "trim": row.get("audio_trim"),
                                     "opts": row.get("video_opts")})
                if media.kind == MEDIA and media.cards is None:
                    self.warn("這是 API 格式，素材卡不在檔案裡，請自行放入素材")
        for row in rows:
            key = f"{row['media_type']}:{row['n']}"
            if key not in forms.CARD_KEYS or not isinstance(row.get("path"), str):
                continue
            try:
                card = self.card(row["path"])
            except (ApiError, OSError) as error:
                self.app.log.info(f"import: card {key}: {getattr(error, 'code', error.__class__.__name__)}")
                card = None
            if card is None or card["info"].get("kind") not in ("", row["media_type"]):
                self.warn(f"{forms.card_name(key)}的檔案找不到，請重新放入")
                continue
            if row["media_type"] != "image":
                card["trim"], opts = _trim(row.get("trim"), row.get("opts") if row["media_type"] == "video" else None, card["info"])
                if row["media_type"] == "video":
                    card["opts"] = opts
            draft["cards"][key] = card

    def card(self, path: str) -> dict[str, Any] | None:
        name, folder, storage = _split_path(path)
        relative = f"{folder}/{name}" if folder else name
        app, card = self.app, forms.default_card()
        if storage == "output":
            card["file"] = {"src": "output", "path": relative}
            card["name"], card["info"] = name, app.media.info(card["file"])
            return card
        if storage != "input":
            return None
        asset = self.known(name) if folder == graph.INPUT_FOLDER else None
        if asset is None:
            root = app.cfg.input_root
            if root is None:
                return None
            file: Path = inside(Path(root), relative)
            if not file.is_file():
                return None
            asset = app.assets.add_file(file, name)
        card.update(file=asset["file"], name=asset.get("name") or name, info=asset["info"])
        return card

    def known(self, name: str) -> dict[str, Any] | None:
        """Our own asset behind `<16 hex>.<ext>`."""
        stem, _, ext = name.partition(".")
        if not re.fullmatch(r"[0-9a-f]{16}", stem):
            return None
        folder = self.app.store.root / "assets" / stem[:2]
        for path in folder.glob(f"{stem}*.{ext}") if re.fullmatch(r"[a-z0-9]{2,4}", ext) and folder.is_dir() else ():
            if re.fullmatch(r"[0-9a-f]{64}", path.stem):
                return self.app.assets.get(path.stem)
        return None


def read(app: Any, workflow: Any) -> dict[str, Any]:
    """{ws, draft, warnings} from a workflow file in UI or API format."""
    return _Import(app, _nodes(workflow)).run()
