"""One saved draft per workspace, with a revision; patches from prompt jobs and old jobs. Sections 4.4 and 7.6."""
from __future__ import annotations

import copy
import threading
import time
from typing import Any

from . import forms
from .errors import ApiError, bad_request, conflict, not_found

WS_NAMES = {"multi": "多圖參考", "replace": "人物替換", "fl": "首尾幀", "t2v": "文生影片", "md": "分鏡 md",
            "pack": "製作包", "story": "故事成片", "rfilm": "長片換人"}
# dictionaries that are one value: a patch replaces them whole
WHOLE = ("form.md.edits",)
LABELS = {
    "title": "標題", "form.mode": "模式", "form.prompt": "完整提示詞", "form.neg": "反向提示詞", "form.auto_fill": "自動填入",
    "form.fill_lang": "填入語言", "form.looks": "外觀卡", "form.md.text": "分鏡 md", "form.md.name": "md 檔名",
    "form.md.edits": "分鏡改寫", "form.md.render": "md 生成方式", "form.preset": "採樣預設", "form.sampler": "採樣器",
    "form.steps": "步數", "form.cfg": "CFG", "form.shift_v": "Shift 影像", "form.shift_a": "Shift 聲音",
    "form.follow": "跟隨影片 1 長度", "form.seconds": "時長", "form.ratio": "比例", "form.side": "短邊",
    "form.cw": "自訂寬", "form.ch": "自訂高", "form.audio": "聲音", "form.first": "首幀圖片", "form.last": "尾幀圖片",
    "form.ref_size": "參考圖尺寸", "form.face_blur": "面部模糊", "form.face": "面部處理", "form.window": "分窗口",
    "form.window.on": "分窗口", "form.window.frames": "窗口長度", "form.window.overlap": "窗口重疊",
    "form.window.blend": "窗口混合", "form.inpaint": "局部重繪", "form.cn": "ControlNet", "form.up": "放大",
    "form.refmods": "RefMod", "form.dials": "Dial", "form.engine": "引擎選項", "form.output": "輸出",
    "form.output.save": "存到 output", "form.output.prefix": "檔名前綴", "form.output.crf": "畫質 CRF",
    "form.output.compare": "對比版", "form.release_vram": "生成完釋放顯示卡記憶體",
    "models": "模型", "models.checkpoint": "主模型", "models.text_encoder": "文字編碼器", "models.vae_encode": "VAE 編碼",
    "models.spark": "Spark", "loras": "LoRA", "recipe": "LoRA 配方", "must": "必載 LoRA", "triggers": "觸發詞",
    "seed": "種子", "film": "長片", "film.picks": "選取的分鏡", "film.join": "合併方式", "film.sound": "長片聲音",
    "film.cut": "依秒數裁切", "pack": "製作包", "pack.id": "製作包", "ai": "AI 撰寫", "film_in": "長片設定", "stamp": "提示詞來源",
}


# ---------------------------------------------------------------- pure helpers

def field_label(field: str) -> str:
    """Traditional Chinese name of a draft field; the name of its group when it has none of its own."""
    if field.startswith("cards."):
        _, key, *rest = field.split(".")
        return forms.card_name(key) + ("範圍" if rest[:1] == ["trim"] else "設定" if rest else "")
    name = field
    while name:
        if name in LABELS:
            return LABELS[name]
        name = name.rpartition(".")[0]
    return field


def diff(old: dict, new: dict) -> list[dict]:
    """`[{field, label, from, to}]` for everything a user would notice. `info`, `gone` and `ws` are left out."""
    changes: list[dict] = []

    def add(field: str, before: Any, after: Any) -> None:
        if before != after:
            changes.append({"field": field, "label": field_label(field),
                            "from": copy.deepcopy(before), "to": copy.deepcopy(after)})

    def walk(field: str, before: Any, after: Any) -> None:
        if isinstance(before, dict) and isinstance(after, dict) and field not in (*WHOLE, "form.looks", "seed", "stamp"):
            for key in [*before, *(k for k in after if k not in before)]:
                walk(f"{field}.{key}" if field else key, before.get(key), after.get(key))
        else:
            add(field, before, after)

    a = {k: v for k, v in old.items() if k not in ("cards", "schema", "ws")}
    b = {k: v for k, v in new.items() if k not in ("cards", "schema", "ws")}
    walk("", a, b)
    cards_a, cards_b = old.get("cards") or {}, new.get("cards") or {}
    for key in forms.CARD_KEYS:
        x, y = cards_a.get(key), cards_b.get(key)
        if x is None and y is None:
            continue
        if x is None or y is None or x.get("file") != y.get("file"):
            before = "" if x is None else x.get("name") or "素材"
            after = "" if y is None else y.get("name") or "素材"
            add(f"cards.{key}", before, after + "（不同檔案）" if before == after else after)
        if x is not None and y is not None:
            for part in ("trim", "opts", "role", "person", "desc", "no_bg"):
                add(f"cards.{key}.{part}", x.get(part), y.get(part))
    return changes


def _merge(base: dict, patch: dict, path: str) -> None:
    for key, value in patch.items():
        here = f"{path}.{key}"
        if isinstance(value, dict) and isinstance(base.get(key), dict) and here not in WHOLE:
            _merge(base[key], value, here)
        else:
            base[key] = copy.deepcopy(value)


def _merge_looks(form: dict, looks: Any) -> None:
    if isinstance(looks, dict) and looks:
        mine = form.setdefault("looks", {})
        for number, look in looks.items():
            if isinstance(look, dict):
                mine[str(number)] = {**(mine.get(str(number)) or {}), **copy.deepcopy(look)}


def apply_patch(draft: dict, patch: dict) -> tuple[dict, list[dict]]:
    """Patch of section 7.6 on a draft. Pure: returns the new draft and the list of changes.

    Keys are only set, never deleted, except the card set with `cards_replace`. None keeps the old value.
    """
    new = copy.deepcopy(draft)
    form = dict(patch.get("form") or {})
    looks = form.pop("looks", None)
    _merge(new.setdefault("form", {}), form, "form")
    _merge_looks(new["form"], looks)
    _merge_looks(new["form"], patch.get("looks"))
    cards = patch.get("cards") or {}
    if patch.get("cards_replace"):
        new["cards"] = copy.deepcopy(cards)
    else:
        mine = new.setdefault("cards", {})
        for key, change in cards.items():
            if not isinstance(change, dict):
                continue
            if key in mine:
                mine[key] = {**mine[key], **copy.deepcopy(change)}
            elif change.get("file"):            # a trim for a card that is gone cannot make a card
                mine[key] = copy.deepcopy(change)
    for name in ("film", "models", "ai"):
        for key, value in (patch.get(name) or {}).items():
            new.setdefault(name, {})[key] = copy.deepcopy(value)
    for name in ("loras", "recipe", "must", "triggers", "title", "stamp", "seed"):
        if patch.get(name) is not None:
            new[name] = copy.deepcopy(patch[name])
    return new, diff(draft, new)


# ---------------------------------------------------------------- helpers shared with items.py

def refresh_cards(app: Any, draft: dict) -> dict:
    """Updates `info` and `gone` of every card in place. May run ffprobe, so never call it with a lock held."""
    if app.media is None:
        return draft
    for card in (draft.get("cards") or {}).values():
        try:
            card["info"] = app.media.info(card["file"])
            card["gone"] = False
        except ApiError as error:
            if error.status in (400, 404):      # file_gone, bad_path; ffmpeg_missing says nothing about the file
                card["gone"] = True
        except Exception:
            app.log.exception("reading the information of a card failed")
    return draft


def uses_asset(draft: dict, asset_id: str) -> bool:
    for card in (draft.get("cards") or {}).values():
        file = card.get("file") or {}
        if file.get("src") == "asset" and str(file.get("path", "")).split(".", 1)[0] == asset_id:
            return True
    return False


# ---------------------------------------------------------------- service

class Drafts:
    """`drafts/<ws>.json` = `{"rev","ts","draft"}`. rev 0 = never saved, the draft is the default."""

    def __init__(self, app: Any):
        self._app = app
        self._lock = threading.RLock()
        self._docs: dict[str, dict] = {}
        for ws in forms.WORKSPACES:
            doc = app.store.read_json(f"drafts/{ws}.json")
            if doc is None:
                continue
            try:
                rev, ts = doc["rev"], doc["ts"]
                if not isinstance(rev, int) or not isinstance(ts, int):
                    raise TypeError
                self._docs[ws] = {"rev": max(1, rev), "ts": ts, "draft": forms.normalize(doc["draft"], ws)}
            except (ApiError, KeyError, TypeError):
                app.log.error(f"draft {ws} has a wrong form, a copy is kept")
                app.store.write_json(f"drafts/old/{ws}-{int(time.time() * 1000)}.json", doc)

    def _doc(self, ws: str) -> dict:
        """The live document; call with the lock held and copy before giving it away."""
        if ws not in forms.WORKSPACES:
            raise not_found("沒有這個工作區")
        return self._docs.get(ws) or {"rev": 0, "ts": 0, "draft": self._fresh(ws)}

    def _fresh(self, ws: str) -> dict:
        """The default draft, or the parameter set chosen as the start default."""
        draft = forms.default_draft(ws)
        settings = self._app.settings
        if settings is None:
            return draft
        wanted = settings.get("param_default").get(ws)
        row = next((s for s in settings.get("param_sets") if s["id"] == wanted and s["ws"] == ws), None)
        if row is None:
            return draft
        try:
            changed, _ = apply_patch(draft, {"form": row["form"], "models": row["models"], "loras": row["loras"],
                                             "recipe": row["recipe"]})
            return forms.normalize(changed, ws)
        except (ApiError, TypeError, AttributeError):
            self._app.log.warn(f"parameter set of {ws} cannot be used")
            return draft

    def _fill(self, draft: dict) -> dict:
        """The page shows the main model that a draft without one would be sent with."""
        return draft if self._app.catalog is None else self._app.catalog.fill_model(draft)

    # -- reading

    def get(self, ws: str) -> dict:
        """A copy of `{rev, ts, draft}` with fresh file information."""
        with self._lock:
            doc = copy.deepcopy(self._doc(ws))
        self._fill(refresh_cards(self._app, doc["draft"]))
        return doc

    def all(self) -> dict[str, dict]:
        return {ws: self.get(ws) for ws in forms.WORKSPACES}

    def uses(self, asset_id: str) -> list[str]:
        with self._lock:
            return [ws for ws, doc in self._docs.items() if uses_asset(doc["draft"], asset_id)]

    # -- changes

    def put(self, ws: str, base_rev: Any, draft: Any, client: str = "") -> dict:
        """Saves a normalized draft. `base_rev` None overwrites, another revision is a conflict."""
        with self._lock:
            self._check(ws, base_rev)
        clean = self._fill(refresh_cards(self._app, forms.normalize(draft, ws)))
        with self._lock:
            self._check(ws, base_rev)
            doc = {"rev": self._doc(ws)["rev"] + 1, "ts": int(time.time() * 1000), "draft": clean}
            self._app.store.write_json(f"drafts/{ws}.json", doc)
            self._docs[ws] = doc
            answer = {"rev": doc["rev"], "draft": copy.deepcopy(clean)}
        self._app.bus.publish("draft", {"ws": ws, "rev": answer["rev"], "client": client}, ws)
        return answer

    def _check(self, ws: str, base_rev: Any) -> None:
        doc = self._doc(ws)
        if base_rev is None:
            return
        if isinstance(base_rev, bool) or not isinstance(base_rev, int):
            raise bad_request("base_rev 必須是整數")
        if base_rev != doc["rev"]:
            raise conflict(copy.deepcopy(doc), "這份草稿剛在別的分頁或裝置改過")

    def reset(self, ws: str, base_rev: Any) -> dict:
        with self._lock:
            self._check(ws, base_rev)
            draft = self._fresh(ws)
        return self.put(ws, base_rev, draft)

    def apply(self, ws: str, base_rev: Any, *, prompt_job: str = "", job: str = "") -> dict:
        """Takes over the result of a prompt job, or every setting of an old job."""
        if bool(prompt_job) == bool(job):
            raise bad_request("prompt_job 和 job 只能給其中一個")
        with self._lock:
            self._check(ws, base_rev)
            doc = copy.deepcopy(self._doc(ws))
        old, notes = doc["draft"], []
        if prompt_job:
            if self._app.prompts is None:
                raise not_found("找不到這個撰寫工作")
            patch = self._app.prompts.patch(prompt_job)
            self._same_ws(ws, patch.get("ws") or ws)
            new, _ = apply_patch(old, patch)
        else:
            if self._app.jobs is None:
                raise not_found("找不到這個任務")
            record = self._app.jobs.get(job)
            self._same_ws(ws, record["draft"].get("ws") or record.get("ws") or ws)
            new = copy.deepcopy(record["draft"])
            new["seed"] = {"mode": "fixed", "value": record["seed"]}
            notes = self._lora_note(new, record)
        # the revision seen above, so that nothing saved in between is lost
        saved = self.put(ws, doc["rev"], new)
        return {"rev": saved["rev"], "draft": saved["draft"], "changes": diff(old, saved["draft"]) + notes,
                "missing": [key for key, card in saved["draft"]["cards"].items() if card.get("gone")]}

    @staticmethod
    def _same_ws(ws: str, target: str) -> None:
        if ws != target:
            raise bad_request(f"這個結果屬於「{WS_NAMES.get(target, target)}」，不能套用到「{WS_NAMES.get(ws, ws)}」", ws=target)

    def _lora_note(self, draft: dict, record: dict) -> list[dict]:
        """An entry when today's recipe or always-on set gives other LoRA rows than the job really used."""
        sent = record.get("sent") or {}
        if not sent.get("prompt"):              # never sent, so there is nothing to compare with
            return []
        try:
            from . import loras

            rows, _ = loras.expand(self._app, draft)
        except (ImportError, ApiError):
            return []
        preset = {row.get("lora") for row in (record.get("check") or {}).get("loras") or [] if row.get("from") == "preset"}
        then = [{"lora": r["lora"], "strength": r["strength"]} for r in sent.get("loras") or [] if r["lora"] not in preset]
        now = [{"lora": r["lora"], "strength": r["strength"]} for r in rows if r.get("from") != "preset"]
        if {r["lora"]: r["strength"] for r in then} == {r["lora"]: r["strength"] for r in now}:
            return []
        return [{"field": "recipe" if draft.get("recipe") else "must", "label": "實際使用的 LoRA（配方或必載已改過）",
                 "from": then, "to": now}]


def create(app: Any) -> Drafts:
    return Drafts(app)
