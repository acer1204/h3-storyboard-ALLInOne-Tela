"""Settings shared by all devices, with a revision per key. ARCHITECTURE.md section 4.9."""
from __future__ import annotations

import copy
import math
import re
import secrets
import threading
from typing import Any, Callable

from .errors import ApiError, bad_request, conflict
from .store import dumps

FILE = "settings.json"
WORKSPACES = ("multi", "replace", "fl", "t2v", "md", "pack", "story", "rfilm")
MODES = WORKSPACES[:4]
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# parts of a form that belong to one film, not to a set of parameters
SET_DROPS = ("prompt", "neg", "md", "looks")


def _bad(field: str, text: str) -> ApiError:
    return ApiError(400, "bad_field", f"設定內容不正確：{text}", {"field": field})


def _obj(value: Any, field: str) -> dict:
    if not isinstance(value, dict):
        raise _bad(field, "必須是物件")
    return value


def _rows(value: Any, field: str, limit: int) -> list:
    if not isinstance(value, list):
        raise _bad(field, "必須是清單")
    if len(value) > limit:
        raise _bad(field, f"最多 {limit} 項")
    return value


def _text(value: Any, field: str, limit: int, empty: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise _bad(field, "必須是文字")
    if len(value) > limit:
        raise _bad(field, f"文字最多 {limit} 字")
    if not empty and not value.strip():
        raise _bad(field, "名稱不可空白")
    return value


def _ident(value: Any, field: str, seen: set[str]) -> str:
    if value in (None, ""):
        value = secrets.token_hex(8)
    if not isinstance(value, str) or not _ID.match(value):
        raise _bad(field, "編號格式錯誤")
    if value in seen:
        raise _bad(field, "編號重複")
    seen.add(value)
    return value


def _loras(value: Any, field: str, limit: int) -> list[dict]:
    out = []
    for n, row in enumerate(_rows([] if value is None else value, field, limit)):
        row = _obj(row, f"{field}.{n}")
        name = _text(row.get("lora"), f"{field}.{n}.lora", 500)
        strength = row.get("strength", 1.0)
        if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not math.isfinite(strength):
            raise _bad(f"{field}.{n}.strength", "強度必須是數字")
        if name:
            clean = {"lora": name, "strength": round(max(-10.0, min(10.0, float(strength))), 4)}
            if isinstance(row.get("on"), bool):
                clean["on"] = row["on"]
            out.append(clean)
    return out


def _bare(rows: list[dict]) -> list[dict]:
    return [{"lora": r["lora"], "strength": r["strength"]} for r in rows]


def _templates(value: Any) -> list[dict]:
    seen: set[str] = set()
    out = []
    for n, row in enumerate(_rows(value, "templates", 200)):
        at = f"templates.{n}"
        row = _obj(row, at)
        modes = _rows(row.get("modes") or [], f"{at}.modes", 20)
        out.append({"id": _ident(row.get("id"), at, seen), "name": _text(row.get("name"), f"{at}.name", 80, False).strip(),
                    "text": _text(row.get("text"), f"{at}.text", 20000),
                    "modes": [m for m in MODES if m in modes]})
    return out


def _param_sets(value: Any) -> list[dict]:
    seen: set[str] = set()
    out = []
    for n, row in enumerate(_rows(value, "param_sets", 100)):
        at = f"param_sets.{n}"
        row = _obj(row, at)
        if row.get("ws") not in WORKSPACES:
            raise _bad(f"{at}.ws", "不認識的工作區")
        form = {k: v for k, v in _obj(row.get("form") or {}, f"{at}.form").items() if k not in SET_DROPS}
        clean = {"id": _ident(row.get("id"), at, seen), "name": _text(row.get("name"), f"{at}.name", 80, False).strip(),
                 "ws": row["ws"], "form": form, "models": dict(_obj(row.get("models") or {}, f"{at}.models")),
                 "loras": _loras(row.get("loras"), f"{at}.loras", 50),
                 "recipe": _text(row.get("recipe"), f"{at}.recipe", 64)}
        if len(dumps(clean)) > 65536:
            raise _bad(at, "一組參數太大")
        out.append(clean)
    return out


def _param_default(value: Any) -> dict:
    out = {}
    for ws, ident in _obj(value, "param_default").items():
        if ws not in WORKSPACES:
            raise _bad("param_default", "不認識的工作區")
        if ident:
            if not isinstance(ident, str) or not _ID.match(ident):
                raise _bad(f"param_default.{ws}", "編號格式錯誤")
            out[ws] = ident
    return out


def _lora_must(value: Any) -> dict:
    value = _obj(value, "lora_must")
    return {"loras": _bare(_loras(value.get("loras"), "lora_must.loras", 5)),
            "words": _text(value.get("words"), "lora_must.words", 500)}


def _lora_recipes(value: Any) -> list[dict]:
    seen: set[str] = set()
    out = []
    for n, row in enumerate(_rows(value, "lora_recipes", 20)):
        at = f"lora_recipes.{n}"
        row = _obj(row, at)
        out.append({"id": _ident(row.get("id"), at, seen), "name": _text(row.get("name"), f"{at}.name", 40, False).strip(),
                    "loras": _bare(_loras(row.get("loras"), f"{at}.loras", 10)),
                    "words": _text(row.get("words"), f"{at}.words", 500)})
    return out


def _prefs(value: Any) -> dict:
    value = _obj(value, "prefs")
    out = dict(DEFAULTS["prefs"])
    for key in out:
        if key in value:
            if not isinstance(value[key], bool):
                raise _bad(f"prefs.{key}", "必須是 true 或 false")
            out[key] = value[key]
    return out


DEFAULTS: dict[str, Any] = {
    "templates": [],
    "param_sets": [],
    "param_default": {},
    "lora_must": {"loras": [], "words": ""},
    "lora_recipes": [],
    "prefs": {"preview": True, "translate": True},
}
_CHECKS: dict[str, Callable[[Any], Any]] = {
    "templates": _templates, "param_sets": _param_sets, "param_default": _param_default,
    "lora_must": _lora_must, "lora_recipes": _lora_recipes, "prefs": _prefs,
}


class Settings:
    """`{"rev", "keys": {key: rev of its last change}, "values"}`; only changed keys are stored."""

    def __init__(self, app: Any):
        self._app = app
        self._lock = threading.RLock()
        self._rev = 0
        self._keys: dict[str, int] = {}
        self._values: dict[str, Any] = {}
        doc = app.store.read_json(FILE, {})
        if isinstance(doc, dict):
            self._load(doc)

    def _load(self, doc: dict) -> None:
        def number(value: Any) -> int:
            return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0

        self._rev = number(doc.get("rev"))
        keys = doc.get("keys") if isinstance(doc.get("keys"), dict) else {}
        values = doc.get("values") if isinstance(doc.get("values"), dict) else {}
        self._keys = {k: min(number(v), self._rev) for k, v in keys.items() if k in DEFAULTS}
        for key, value in values.items():
            if key not in DEFAULTS:
                continue
            try:
                self._values[key] = _CHECKS[key](value)
            except ApiError as error:
                self._app.log.warn(f"settings.json: {key} is invalid and was ignored ({error.message})")

    def get(self, key: str) -> Any:
        """A deep copy; the default when unset. KeyError for an unknown key."""
        with self._lock:
            return copy.deepcopy(self._values.get(key, DEFAULTS[key]))

    def doc(self) -> dict[str, Any]:
        """`{rev, values}` with every key."""
        with self._lock:
            return {"rev": self._rev, "values": {key: self.get(key) for key in DEFAULTS}}

    def patch(self, base_rev: Any, changes: Any, delete: Any) -> dict[str, Any]:
        changes = {} if changes is None else changes
        delete = [] if delete is None else delete
        if not isinstance(changes, dict) or not isinstance(delete, list) or not all(isinstance(k, str) for k in delete):
            raise bad_request("set 必須是物件，delete 必須是清單")
        if base_rev is not None and (isinstance(base_rev, bool) or not isinstance(base_rev, int)):
            raise bad_request("base_rev 必須是整數")
        rejected = [k for k in [*changes, *delete] if k not in DEFAULTS]
        clean = {k: _CHECKS[k](v) for k, v in changes.items() if k in DEFAULTS and v is not None}
        gone = {k for k in [*delete, *(k for k, v in changes.items() if v is None)] if k in DEFAULTS} - set(clean)
        touched = [*clean, *gone]
        with self._lock:
            if base_rev is not None and any(self._keys.get(k, 0) > base_rev for k in touched):
                raise conflict(self.doc(), "這項設定剛在別的裝置改過")
            if touched:
                values = {k: v for k, v in self._values.items() if k not in gone} | clean
                self._commit(values, touched)
            answer = self.doc() | {"rejected": rejected}
        if touched:
            self._app.bus.publish("settings", {"rev": answer["rev"], "keys": touched}, "settings")
        return answer

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self._commit({}, list(DEFAULTS))
            answer = self.doc()
        self._app.bus.publish("settings", {"rev": answer["rev"], "keys": list(DEFAULTS)}, "settings")
        return answer

    def _commit(self, values: dict[str, Any], touched: list[str]) -> None:
        rev = self._rev + 1
        keys = self._keys | {k: rev for k in touched}
        self._app.store.write_json(FILE, {"rev": rev, "keys": keys, "values": values})
        self._rev, self._keys, self._values = rev, keys, values


def create(app: Any) -> Settings:
    """First service: it also connects config, store, log and bus, which cannot see each other."""
    app.bus.log = app.log
    app.log.hide(app.cfg.secrets())
    for text in app.cfg.warnings:
        app.log.warn(text)
    app.cfg.on_change(lambda keys: app.log.hide(app.cfg.secrets()))
    app.cfg.data_dir = app.store.root           # create_app(data_dir=...) wins over the file

    def corrupt(rel: str) -> None:
        app.bus.publish("notice", {"level": "error", "code": "corrupt_file",
                                   "text": f"資料檔 {rel} 已損壞，改名保留後以空白內容繼續"})

    for rel in app.store.corrupt:
        corrupt(rel)
    app.store.on_corrupt = corrupt
    return Settings(app)
