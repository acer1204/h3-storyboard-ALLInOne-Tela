"""What ComfyUI and the plugin offer: modes, presets, model lists, LoRA details. Cached on disk for offline use."""
from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from . import forms
from .errors import ApiError

CACHE = "cache/catalog.json"
LORA_CACHE_S = 60.0
MODEL_FOLDERS: dict[str, tuple[str, ...]] = {
    "checkpoint": ("diffusion_models", "unet"), "text_encoder": ("text_encoders", "clip"), "lora": ("loras",),
}
_H3 = re.compile(r"h3|minimax", re.I)
# main model of a draft without one: patterns of the file name, best first
# (owner decision: the model of the skills' author in every mode, the official ones only without it)
_AUTHOR = (r"feihou.*remix.*animate.*pruned", r"feihou.*remix.*pruned", r"feihou.*remix")
_REF_MODELS = (r"ref2va.*pruned|pruned.*ref2va",)
_FL_MODELS = (r"fl2va.*pruned|pruned.*fl2va",)
_MODELS = {"multi": (*_AUTHOR, *_REF_MODELS), "replace": (*_AUTHOR, *_REF_MODELS), "fl": (*_AUTHOR, *_FL_MODELS),
           "t2v": (*_AUTHOR, *_FL_MODELS, *_REF_MODELS)}


def is_ascii(text: str) -> bool:
    return str(text).isascii()


def _short_path(path: Path) -> str:
    """Windows 8.3 name of an existing file, "" when there is none."""
    if os.name != "nt":
        return str(path)
    size = 32768
    buffer = ctypes.create_unicode_buffer(size)
    try:
        length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, size)
    except (AttributeError, OSError):
        return ""
    return buffer.value if 0 < length < size else ""


class Catalog:
    def __init__(self, app: Any):
        self.app = app
        self.offline = True
        self._refreshing = threading.Lock()
        saved = app.store.read_json(CACHE) or {}
        saved = saved if isinstance(saved, dict) and saved.get("v") == 1 else {}
        self.ts: int = int(saved.get("ts") or 0)
        self._catalog: dict[str, Any] | None = saved.get("catalog") if isinstance(saved.get("catalog"), dict) else None
        self._combos: dict[str, list[str]] = saved.get("combos") if isinstance(saved.get("combos"), dict) else {}
        self._loras: list[dict[str, Any]] = saved.get("loras") if isinstance(saved.get("loras"), list) else []
        self._details = bool(saved.get("details"))
        self._files: dict[str, str] = {}               # LoRA name -> path, from ComfyUI's asset list; never sent out
        self._loras_at = 0.0

    # -- reading

    def refresh(self) -> None:
        """Asks ComfyUI again and publishes `catalog`. Raises ApiError comfy_* and keeps the old data."""
        with self._refreshing:
            comfy = self.app.comfy
            try:
                data = comfy.plugin("GET", "/tela/studio/catalog", timeout=60).get("catalog")
                if not isinstance(data, dict) or not isinstance(data.get("modes"), dict):
                    raise ApiError(502, "comfy_error", "FeiHou Easy H3 外掛的目錄格式不對")
                combos = self._read_combos(comfy.get("/object_info/FeiHouEasyH3TelaModels", 30))
                self._read_loras()
            except ApiError:
                if not self.offline:
                    self.offline = True
                    self._publish()
                raise
            self._catalog, self._combos = data, combos
            self.ts, self.offline = int(time.time() * 1000), False
            self._save()
        self._publish()

    def _publish(self) -> None:
        self.app.bus.publish("catalog", {"ts": self.ts}, "catalog")

    def _save(self) -> None:
        try:
            self.app.store.write_json(CACHE, {"v": 1, "ts": self.ts, "catalog": self._catalog, "combos": self._combos,
                                              "loras": self._loras, "details": self._details})
        except (OSError, ApiError, ValueError) as error:
            self.app.log.warn(f"catalog: cache not saved: {error.__class__.__name__}")

    @staticmethod
    def _read_combos(info: Any) -> dict[str, list[str]]:
        node = info.get("FeiHouEasyH3TelaModels") if isinstance(info, dict) else None
        required = ((node or {}).get("input") or {}).get("required") or {}
        if "checkpoint" not in required:
            raise ApiError(502, "comfy_error", "ComfyUI 裡找不到「FeiHou Easy H3 Tela 模型」節點，請更新外掛")
        out: dict[str, list[str]] = {}
        for key in ("checkpoint", "text_encoder", "vae_encode", "spark"):
            spec = required.get(key) or []
            values = spec[0] if spec and isinstance(spec[0], list) else None
            if values is None and len(spec) > 1 and isinstance(spec[1], dict):
                values = spec[1].get("options")
            out[key] = [str(v) for v in values or []]
        return out

    def _read_loras(self) -> None:
        comfy = self.app.comfy
        names = comfy.get("/models/loras", 30)
        if not isinstance(names, list):
            raise ApiError(502, "comfy_error", "看不懂 ComfyUI 的 LoRA 清單")
        details: dict[str, dict[str, Any]] = {}
        files: dict[str, str] = {}
        known = False
        try:
            after = ""
            for _ in range(40):
                query = {"tags_all": "model_type:loras", "limit": "500", **({"after": after} if after else {})}
                page = comfy.get("/api/assets?" + urlencode(query), 30)
                known = True
                for row in page.get("assets") or []:
                    meta = row.get("metadata") or {}
                    key = str(row.get("loader_path") or "").replace("\\", "/").casefold()
                    words = meta.get("trained_words")
                    details[key] = {"size": int(row.get("size") or 0), "base": str(meta.get("base_model") or "")[:80],
                                    "words": [str(w).strip()[:200] for w in words if str(w).strip()][:100]
                                    if isinstance(words, list) else []}
                    files[key] = str(meta.get("file_path") or "")
                after = str(page.get("next_cursor") or "")
                if not page.get("has_more") or not after:
                    break
        except (ApiError, AttributeError, TypeError, ValueError):
            known = known and bool(details)            # ComfyUI without --enable-assets: names only
        self._files = files
        rows = []
        for name in names:
            name = str(name)
            more = details.get(name.replace("\\", "/").casefold()) or {}
            rows.append({"name": name, "size": more.get("size", 0), "words": more.get("words", []), "base": more.get("base", ""),
                         "ascii": self.readable("lora", name) != "no"})
        self._loras, self._details, self._loras_at = rows, known, time.monotonic()

    # -- answers

    def get(self) -> dict[str, Any] | None:
        """The plugin's catalog object, from the cache while ComfyUI is offline; None if it was never read."""
        return self._catalog

    def combos(self, key: str) -> list[str]:
        return self._combos.get(key) or []

    def default_checkpoint(self, mode: str) -> str:
        """The installed main model for a draft that names none, "" when nothing fits. Never a Remake one."""
        rows = [(re.split(r"[\\/]", name)[-1].lower(), name) for name in self.combos("checkpoint")]
        rows = [row for row in rows if "remake" not in row[0]]
        rows.sort(key=lambda row: "fl2va" in row[0] and "ref2va" in row[0])      # a mix of both families comes last
        return next((name for rule in _MODELS.get(mode, ()) for base, name in rows
                     if re.search(rule, base) and self.readable("checkpoint", name) == "ok"), "")

    def fill_model(self, draft: dict[str, Any]) -> dict[str, Any]:
        """Gives a normalized draft without a main model the default one, in place. A choice is never replaced."""
        if not draft["models"]["checkpoint"]:
            draft["models"]["checkpoint"] = self.default_checkpoint(draft["form"]["mode"])
        return draft

    def models(self) -> dict[str, Any]:
        checkpoints = [{"name": n, "group": "h3" if _H3.search(n) else "other", "ascii": self.readable("checkpoint", n) != "no"}
                       for n in self.combos("checkpoint")]
        checkpoints.sort(key=lambda c: (c["group"] != "h3", "pruned" not in c["name"].lower(), c["name"].casefold()))
        return {"checkpoints": checkpoints, "text_encoders": list(self.combos("text_encoder")),
                "vae_encode": list(self.combos("vae_encode")), "spark": list(self.combos("spark"))}

    def loras(self, fresh: bool = False) -> list[dict[str, Any]]:
        """[{name, size, words, base, ascii}]; re-read when older than a minute or when asked to."""
        if self.app.comfy is not None and (fresh or (self.app.comfy.online and time.monotonic() - self._loras_at > LORA_CACHE_S)):
            before = [r["name"] for r in self._loras]
            try:
                self._read_loras()
                if [r["name"] for r in self._loras] != before:
                    self._save()
            except ApiError:
                if fresh:
                    raise
        return [dict(row) for row in self._loras]

    def has_details(self) -> bool:
        return self._details

    def answer(self) -> dict[str, Any]:
        """GET /api/catalog."""
        return {"offline": self.offline or not self.app.comfy.online, "ts": self.ts, "catalog": self._catalog,
                "models": self.models(), "defaults": {ws: self.fill_model(forms.default_draft(ws)) for ws in forms.WORKSPACES},
                "ranges": forms.RANGES, "multistep": list(forms.MULTISTEP)}

    # -- files tela can open

    def locate(self, kind: str, name: str) -> Path | None:
        """The file of a model name, looked up beside ComfyUI's output folder. None = not found there."""
        if kind == "lora":
            known = self._files.get(name.replace("\\", "/").casefold())
            if known and os.path.isfile(known):
                return Path(known)
        media = self.app.cfg.media_root
        parts = [p for p in re.split(r"[\\/]", name) if p]
        if media is None or not parts or ".." in parts or ":" in name:
            return None
        for folder in MODEL_FOLDERS[kind]:
            path = Path(media).parent / "models" / folder / Path(*parts)
            if path.is_file():
                return path
        return None

    def readable(self, kind: str, name: str) -> str:
        """Can tela open this file (T20)? "ok", "no", or "unknown" when a non-ASCII name could not be located."""
        path = self.locate(kind, name)
        if path is None:
            return "ok" if is_ascii(name) else "unknown"
        return "ok" if is_ascii(str(path)) or is_ascii(_short_path(path) or "\u0100") else "no"


def create(app: Any) -> Catalog:
    return Catalog(app)
