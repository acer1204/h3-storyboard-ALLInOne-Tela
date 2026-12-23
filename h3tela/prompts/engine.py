"""Service `app.prompts`: prompt jobs, one language model call at a time. ARCHITECTURE.md 4.7, 7.5 and 8.8.

A pipeline is a plain function that may be called again from the start: after a restart, an answer of the user, a
rewrite or when another job went first. Finished steps, answers and units are stored and returned at once then.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
import uuid
from contextlib import nullcontext
from dataclasses import asdict
from typing import Any, Callable, ContextManager

from .. import forms
from ..errors import ApiError, Cancelled, conflict, not_found
from ..store import dumps, remove_tree
from . import budget, facts as fx, readcard, single, stamp, writer
from .llm import Client, Overflow, find_object
from .registry import Registry
from .validate import Spec, check as check_text, check_free, has_fields

__all__ = ["Ctx", "Engine", "Spec", "create", "register_pipeline"]

FOLDER = "prompt_jobs"
MAX_WAITING = 20
MAX_ITEM_WAITING = 200
MAX_STORED = 200
MAX_UNITS = 120
MAX_WISH = 4000
MAX_STORY_BYTES = 200 * 1024
LLM_TRIES = 3
KIND_NAMES = {"single": "提示詞", "read_card": "正在看圖片", "story_film": "故事影片", "replace_film": "影片換人"}
ACTIVE = ("queued", "waiting_gpu", "running")
ENDED = ("done", "error", "canceled")
_IDEM = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_ADVICE = {
    "llm_unset": "到「系統設定」填入「AI 位址」，再按「繼續」。",
    "llm_error": "確認語言模型伺服器正在執行，再按「繼續」；已完成的部分會保留。",
    "llm_timeout": "語言模型可能正在載入或太忙，稍後按「繼續」；已完成的部分會保留。",
    "profile_locked": "換另一種寫法，或把技能資料夾改回內建版本。",
    "skills_missing": "清空設定 skills_dir 可以改用內建版本。",
    "preflight_failed": "補上素材後重新撰寫。",
    "file_gone": "素材已被刪除或移動，請重新加入後再撰寫。",
    "disk_full": "清出磁碟空間後按「繼續」。",
}

_pipelines: dict[str, Callable[["Ctx"], dict]] = {}


def register_pipeline(kind: str, fn: Callable[["Ctx"], dict]) -> None:
    """fn(ctx) returns PromptJob.result."""
    _pipelines[kind] = fn


register_pipeline("single", single.run)
register_pipeline("read_card", single.read_card)


class _Pause(Exception):
    """The job waits for an answer of the user."""


class _Yield(Exception):
    """A short job goes first."""


class _Offline(Exception):
    """A replay without work came to a step that is not stored."""


def _now() -> int:
    return int(time.time() * 1000)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8", "replace")).hexdigest()


def _plain(value: Any) -> Any:
    """What a stored value looks like after a restart, so that a replay sees the same."""
    return json.loads(dumps(value))


class Ctx:
    """What a pipeline can use."""

    def __init__(self, engine: "Engine", job_id: str, offline: bool = False):
        self._engine = engine
        self.app = engine.app
        self.id = job_id
        self.offline = offline                  # only stored results, no model and no waiting
        self._gate: ContextManager[None] | None = None
        with engine._lock:
            doc = engine._docs[job_id]
            self.input: dict[str, Any] = copy.deepcopy(doc["input"])
        self.draft: dict[str, Any] = self.input["draft"]

    # -- state

    def cancelled(self) -> bool:
        return self._engine._stop.is_set() or self.app.stopping or self.id in self._engine._cancel

    def progress(self, label: str, done: int, total: int) -> None:
        if not self.offline:
            self._engine._change(self.id, lambda d: d.update(step_label=str(label)[:200], done=int(done), total=int(total)))

    def warn(self, text: str) -> None:
        def add(doc: dict) -> None:
            if text and text not in doc["warnings"]:
                doc["warnings"] = (doc["warnings"] + [str(text)[:500]])[-50:]
        if not self.offline and text not in self._engine._peek(self.id)["warnings"]:
            self._engine._change(self.id, add)

    def set_skill(self, profile: str, reason: str) -> None:
        """Shows profile, skill and version on the job."""
        registry = self._engine.registry
        skill = registry.profile(profile)["skill"]
        new = {"id": skill, "version": registry.version(skill), "profile": profile, "reason": reason}

        def put(doc: dict) -> None:
            old = doc["skill"] or {}
            doc["skill"] = {**new, "sections": old.get("sections", []) if old.get("profile") == profile else []}
        if not self.offline:
            self._engine._change(self.id, put)

    def used(self, spec: Spec, sections: list[dict], degraded: list[str], learned: dict[str, Any] | None = None) -> None:
        """Records what a request was made of."""
        registry = self._engine.registry
        skill = registry.profile(spec.profile)["skill"]

        def put(doc: dict) -> None:
            old = doc["skill"] or {"id": skill, "version": registry.version(skill), "profile": spec.profile, "reason": "", "sections": []}
            known = {s["id"]: s for s in old["sections"]}
            known.update({s["id"]: {k: s[k] for k in ("id", "sha256", "tokens")} for s in sections})
            doc["skill"] = {**old, "sections": list(known.values())}
            status = self._engine.llm.status()
            doc["llm"] = {"model": status["model"], "n_ctx": status["n_ctx"], "tier": status["tier"],
                          "degraded": list(dict.fromkeys(doc["llm"]["degraded"] + degraded))[:30],
                          "experience": learned or {"manual": False, "rules": 0}}
        self._engine.llm.status()                       # may ask the server; not while the lock is held
        self._engine._change(self.id, put)

    def _turn(self) -> None:
        """Before new work: stop, or let a short job go first."""
        if self.offline:
            raise _Offline()
        if self.cancelled():
            raise Cancelled()
        if self._engine._must_yield(self.id):
            raise _Yield()

    # -- steps and questions

    def step(self, id: str, key: Any, fn: Callable[[], Any], label: str = "") -> Any:
        """Runs fn once per (id, key); its JSON result is stored."""
        mark = _digest(key)
        stored = self._engine._peek(self.id)["steps"].get(id)
        if stored and stored["key"] == mark:
            return copy.deepcopy(stored["out"])
        self._turn()
        self._engine._change(self.id, lambda d: d.update(step=id.split(":")[0], step_label=label or d["step_label"]))
        out = _plain(fn())
        self._engine._change(self.id, lambda d: d["steps"].update({id: {"key": mark, "state": "done", "out": out, "ts": _now()}}))
        return copy.deepcopy(out)

    def ask(self, step: str, data: dict, check: Callable[[dict], list[dict]], round: int = 0) -> dict:
        """The answer of the user; pauses the job when there is none yet."""
        name = f"ask:{step}:{round}"
        stored = self._engine._peek(self.id)["steps"].get(name)
        if stored:
            answer = copy.deepcopy(stored["out"])
            if not check(copy.deepcopy(answer)):
                return answer
        if self.offline:
            raise _Offline()

        def put(doc: dict) -> None:
            doc["steps"].pop(name, None)
            doc["ask"] = {"step": step, "round": round, "data": _plain(data)}
            doc.update(step=step, step_label="等待確認")
        self._engine._checks[self.id] = (step, round, check)
        self._engine._change(self.id, put)
        raise _Pause()

    # -- language model

    def _hold(self) -> None:
        """Takes the graphics card before the first call; it stays ours until the job ends or pauses."""
        engine = self._engine
        if engine._gate is not None:
            return
        gate = self.app.gate

        def waiting(text: str) -> None:
            engine._change(self.id, lambda d: d.update(state="waiting_gpu", step_label=text))

        label = engine._peek(self.id)["step_label"]
        held: ContextManager[None] = gate.llm(self.cancelled, waiting) if gate is not None else nullcontext()
        held.__enter__()
        engine._gate = held
        if engine._peek(self.id)["state"] == "waiting_gpu":
            engine._change(self.id, lambda d: d.update(state="running", step_label=label))

    def chat(self, tag: str, messages: list[dict[str, Any]], *, temperature: float, max_tokens: int, unit: int = 0,
             schema: dict | None = None) -> dict[str, Any]:
        """One call with repeats after network errors. Raises llm.Overflow when the input is too long."""
        if self.offline:
            raise _Offline()
        client, engine = self._engine.llm, self._engine
        self._hold()
        for attempt in range(LLM_TRIES):
            try:
                answer = client.chat(messages, temperature=temperature, max_tokens=max_tokens, cancelled=self.cancelled, schema=schema)
                break
            except Overflow as error:
                size = client.status()["n_ctx"]
                client.halved = error.n_ctx if 0 < error.n_ctx < size else max(2048, size // 2)
                client.status(fresh=True)
                raise
            except ApiError as error:
                if attempt == LLM_TRIES - 1 or not error.details.get("retry", True) or error.code not in ("llm_error", "llm_timeout"):
                    raise
                self.app.log.warn(f"prompt {self.id[:8]}: call {tag} failed ({error.code}), trying again")
                self._sleep(self.app.tuning["llm_retry_s"])

        def put(doc: dict) -> None:
            doc["calls"] = (doc["calls"] + [{"step": tag, "unit": unit, "in": answer["in"], "out": answer["out"],
                                             "ms": answer["ms"], "finish": answer["finish"]}])[-500:]
            if not doc["llm"]["model"]:
                status = client.status()
                doc["llm"].update(model=status["model"], n_ctx=status["n_ctx"], tier=status["tier"])
        client.status()
        engine._change(self.id, put)
        return answer

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancelled():
                raise Cancelled()
            time.sleep(min(0.1, max(0.0, end - time.monotonic())))

    def _fit(self, system: str, parts: list, max_tokens: int) -> tuple[list, int]:
        """Smaller pictures when a request with JSON answer would not fit."""
        client = self._engine.llm
        size = client.need()["n_ctx"]
        max_tokens = min(max_tokens, max(800, size // 4))
        for edge in (0, 1024, 768, 512):
            if edge:
                parts = [p if isinstance(p, str) else (p[0], readcard.shrink(self.app, p[1], edge)) for p in parts]
            need = budget.text_tokens(system) + budget.parts_tokens(parts, client.image_factor)
            room = budget.room(size, max_tokens, repair=False)
            if need <= room:
                return parts, max_tokens
        raise ApiError(422, "llm_error", f"內容太長，AI 一次讀不完：約需 {need} tokens，可用 {room}。請把語言模型的可讀長度（context）調大，或減少文字和圖片", {"retry": False})

    def llm_json(self, tag: str, system: str, parts: list, schema: dict, *, temperature: float, max_tokens: int, unit: int = 0) -> dict:
        """A JSON object; one repeat with the message of the parser."""
        for attempt in range(2):
            sent, most = self._fit(system, parts, max_tokens)
            try:
                return self._json(tag, system, sent, schema, temperature, most, unit)
            except Overflow:
                if attempt:
                    raise ApiError(502, "llm_error", "內容太長，AI 一次讀不完。請到「系統設定」填入正確的「AI 可讀長度」", {"retry": False}) from None
        raise AssertionError

    def _json(self, tag: str, system: str, parts: list, schema: dict, temperature: float, max_tokens: int, unit: int) -> dict:
        base = [{"role": "system", "parts": [system]}, {"role": "user", "parts": parts}]
        messages = base
        text = ""
        for attempt in range(2):
            answer = self.chat(tag, messages, temperature=temperature if not attempt else 0.1, max_tokens=max_tokens, unit=unit, schema=schema)
            text = answer["text"]
            try:
                found = find_object(text)
                problem = shape_error(found, schema)
                if not problem:
                    return found
            except ValueError as error:
                problem = str(error)
            if answer["finish"] == "length":
                size = self._engine.llm.status()["n_ctx"]
                more = size - budget.text_tokens(system) - budget.parts_tokens(parts, self._engine.llm.image_factor) - 300
                max_tokens = max(max_tokens, min(max_tokens * 2, more))
                messages = base
            else:
                messages = [*base, {"role": "assistant", "parts": [text[:8000] or "（空）"]},
                            {"role": "user", "parts": [f"JSON 不正确：{problem}\n只输出一个完整、正确的 JSON 对象。"]}]
        raise ApiError(502, "llm_error", "語言模型沒有給出完整的回答，請重試", {"retry": False, "raw": text[:4000]})

    def llm_text(self, tag: str, messages: list, *, temperature: float, max_tokens: int, unit: int = 0) -> str:
        try:
            answer = self.chat(tag, messages, temperature=temperature, max_tokens=max_tokens, unit=unit)
        except Overflow:
            raise ApiError(422, "llm_error", "內容太長，AI 一次讀不完。請把語言模型的可讀長度（context）調大，或減少內容", {"retry": False}) from None
        return re.sub(r"<think>.*?</think>", "", answer["text"], flags=re.S).strip()

    def read_card(self, card: str) -> dict:
        """Call P for one picture card: `{"json", "looks"}`."""
        return readcard.read(self, card)

    # -- units

    def set_units(self, units: list[dict]) -> None:
        """The prompts of this job. Texts already written stay when number and title are the same."""
        if len(units) > MAX_UNITS:
            raise ApiError(422, "llm_error", f"最多 {MAX_UNITS} 條提示詞，現在有 {len(units)} 條。請分成幾部影片", {"retry": False})
        doc = self._engine._peek(self.id)
        old = {u["n"]: u for u in doc["units"]}
        new = []
        for u in units:
            n, title = int(u["n"]), str(u.get("title") or "")[:200]
            mine = old.get(n)
            keep = mine is not None and mine["title"] == title
            unit = copy.deepcopy(mine) if keep else {"n": n, "state": "todo", "title": title, "seconds": 0, "prompt": "", "errors": [],
                                                    "warnings": [], "zh_hant": "", "tries": 0, "edited": False,
                                                    "rev": mine["rev"] + 1 if mine else 1}
            unit["seconds"] = round(float(u.get("seconds") or 0), 3)
            chosen = doc["steps"].get(f"skip:{n}") if keep else None
            skip = chosen["out"] if chosen else bool(u.get("skip"))
            if skip != (unit["state"] == "skip"):
                unit["state"] = "skip" if skip else _state_of(unit)
            new.append(unit)
        if new == doc["units"]:
            return

        def put(d: dict) -> None:
            d["units"] = new
            titles = {u["n"]: u["title"] for u in new}
            for n, unit in old.items():
                if titles.get(n) != unit["title"]:
                    for name in ("unit", "spec", "skip", "note"):
                        d["steps"].pop(f"{name}:{n}", None)
        self._engine._change(self.id, put)              # also in an offline replay: only the list, never a text

    def write(self, spec: Spec) -> dict:
        """The unit with a checked prompt. Runs the model only when the task of the unit is new."""
        engine, n = self._engine, spec.unit
        plain = asdict(_without_images(spec))
        mark = _digest({k: v for k, v in plain.items() if k != "note"})
        doc = engine._peek(self.id)
        unit = next((u for u in doc["units"] if u["n"] == n), None)
        if unit is None:
            raise ValueError(f"unit {n} is not in set_units")
        stored = doc["steps"].get(f"unit:{n}")
        if unit["state"] == "skip":
            return copy.deepcopy(unit)
        if unit["prompt"] and stored and stored["key"] == mark and unit["state"] in ("ok", "warn", "fail"):
            return copy.deepcopy(unit)
        if unit["prompt"] and unit["edited"]:           # the user's own text is never overwritten
            if unit["state"] != "stale" and not self.offline:
                engine._change(self.id, lambda d: _unit(d, n).update(state="stale", rev=_unit(d, n)["rev"] + 1))
            return copy.deepcopy(_unit(engine._peek(self.id), n))
        if self.offline:
            raise _Offline()
        self._turn()
        note = (doc["steps"].get(f"note:{n}") or {}).get("out") or {}
        if note.get("note"):
            spec.note = "\n".join(x for x in (spec.note, note["note"]) if x)

        def begin(d: dict) -> None:
            _unit(d, n)["state"] = "writing"
            done = sum(1 for u in d["units"] if u["state"] in ("ok", "warn", "fail", "skip"))
            title = unit["title"] if len(d["units"]) > 1 else ""
            d.update(step="write", step_label="撰寫提示詞" + (f"：{title}" if title else ""), done=done, total=len(d["units"]))
        engine._change(self.id, begin)
        try:
            if callable(spec.images):
                spec.images = spec.images()
            retries = int(self.draft["ai"]["retries"])
            found = writer.run(self, spec, retries=retries, previous=note.get("previous", ""))
            hant = ""
            settings = self.app.settings
            if plain["profile"].endswith(".remake") or plain["lang"] == "en":
                if settings is None or settings.get("prefs").get("translate", True):
                    hant = writer.translate(self, found["text"], n)
        except BaseException:
            engine._change(self.id, lambda d: _unit(d, n).update(state="todo") if _unit(d, n)["state"] == "writing" else None)
            raise

        def end(d: dict) -> None:
            u = _unit(d, n)
            u.update(prompt=found["text"], errors=found["errors"], warnings=found["warnings"], zh_hant=hant, tries=found["tries"],
                     edited=False, rev=u["rev"] + 1)
            u["state"] = _state_of(u)
            d["steps"][f"unit:{n}"] = {"key": mark, "state": "done", "out": {"raw": found["raw"]} if found["errors"] else {}, "ts": _now()}
            d["steps"][f"spec:{n}"] = {"key": mark, "state": "done", "out": _plain(plain), "ts": _now()}
            d["steps"].pop(f"note:{n}", None)
            d["done"] = sum(1 for x in d["units"] if x["state"] in ("ok", "warn", "fail", "skip"))
        engine._change(self.id, end)
        return copy.deepcopy(_unit(engine._peek(self.id), n))

    def save_image(self, name: str, jpeg: bytes) -> dict:
        """A picture for the user; the content is part of the name because the page may cache it for ever."""
        clean = re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:60] or "image"
        rel = f"prompt/{self.id}/{clean}_{hashlib.sha256(jpeg).hexdigest()[:10]}.jpg"
        path = self.app.store.path("store", *rel.split("/"))
        if not path.is_file():
            from ..store import atomic_write
            atomic_write(path, jpeg)
        return {"src": "store", "path": rel}


def _without_images(spec: Spec) -> Spec:
    out = copy.copy(spec)
    out.images = []
    return out


def _unit(doc: dict, n: int) -> dict:
    return next(u for u in doc["units"] if u["n"] == n)


def _state_of(unit: dict) -> str:
    return "todo" if not unit["prompt"] else "fail" if unit["errors"] else "warn" if unit["warnings"] else "ok"


def shape_error(value: Any, schema: dict, path: str = "") -> str:
    """"" when a value has the shape of a schema; missing texts and lists are filled in, numbers in texts are read."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return f"{path or '最外层'} 要是对象"
        for name, item in schema.get("properties", {}).items():
            here = f"{path}.{name}" if path else name
            if value.get(name) is None:
                default = {"string": "", "array": [], "boolean": False, "number": 0, "integer": 0}.get(item.get("type"))
                if item.get("type") == "object":
                    default = {}
                elif item.get("enum"):
                    default = "" if "" in item["enum"] else None
                if default is None or (not path and item.get("type") == "array" and name not in value and item.get("minItems")):
                    return f"缺少字段 {here}"
                value[name] = default
            problem = _shape_child(value, name, item, here)
            if problem:
                return problem
    elif kind == "array":
        if not isinstance(value, list):
            return f"{path} 要是数组"
        for i in range(len(value)):
            problem = _shape_child(value, i, schema.get("items") or {}, f"{path}[{i}]")
            if problem:
                return problem
    return ""


def _shape_child(box: Any, name: Any, schema: dict, path: str) -> str:
    kind, value = schema.get("type"), box[name]
    if kind in ("object", "array"):
        return shape_error(value, schema, path)
    if kind == "string":
        if isinstance(value, (list, dict)):
            return f"{path} 要是文字"
        box[name] = value = value if isinstance(value, str) else str(value)
        if schema.get("enum") and value not in schema["enum"]:
            low = {str(x).lower(): x for x in schema["enum"]}
            if value.lower() in low:
                box[name] = low[value.lower()]
            elif "" in schema["enum"] or "other" in schema["enum"] or "unclear" in schema["enum"]:
                box[name] = next(x for x in ("", "other", "unclear") if x in schema["enum"])
            else:
                return f"{path} 只能是 {'、'.join(schema['enum'])}"
    elif kind in ("number", "integer"):
        try:
            number = float(value)
            if number != number or abs(number) > 1e12:
                raise ValueError
            box[name] = int(number) if kind == "integer" else number
        except (TypeError, ValueError):
            return f"{path} 要是数字"
    elif kind == "boolean" and not isinstance(value, bool):
        box[name] = str(value).lower() in ("true", "1", "yes")
    return ""


# ---------------------------------------------------------------- service

class Engine:
    def __init__(self, app: Any):
        self.app = app
        self.registry = Registry(app.cfg, app.log)
        self.llm = Client(app)
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._docs: dict[str, dict[str, Any]] = {}
        self._cancel: set[str] = set()
        self._dirty: set[str] = set()               # edited while running: the pipeline runs once more
        self._checks: dict[str, tuple[str, int, Callable[[dict], list[dict]]]] = {}
        self._current = ""
        self._gate: ContextManager[None] | None = None
        self._thread: threading.Thread | None = None
        self._last = 0
        self._load()
        app.cfg.on_change(self._config)

    def _config(self, keys: set[str]) -> None:
        if "skills_dir" in keys:
            self.registry.load()

    def _load(self) -> None:
        for id in self.app.store.ids(FOLDER):
            doc = self.app.store.read_json(f"{FOLDER}/{id}.json")
            try:
                if doc["id"] != id or doc["state"] not in (*ACTIVE, *ENDED, "needs_input"):
                    raise ValueError
                doc["input"]["draft"] = forms.normalize(doc["input"]["draft"])
                self._row(doc)
            except (ApiError, KeyError, TypeError, ValueError):
                self.app.log.error(f"prompt job {id[:40]} has a wrong form, it is ignored")
                continue
            if doc["state"] in ("running", "waiting_gpu"):
                doc["state"] = "queued"
            for unit in doc["units"]:
                if unit["state"] == "writing":
                    unit["state"] = "todo"
            self._docs[id] = doc
            self._last = max(self._last, doc["created"])

    def start(self) -> None:
        try:
            import h3tela.films                     # noqa: F401   registers the film pipelines
        except ImportError as error:
            self.app.log.warn(f"prompts: films are not available: {error}")
        self._thread = threading.Thread(target=self._work, name="prompts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._wake:
            self._wake.notify_all()
        if self._thread is not None:
            self._thread.join(10)

    # -- documents

    def _peek(self, id: str) -> dict[str, Any]:
        """The live document for reading in the worker. Other threads change it only through `_change`."""
        with self._lock:
            doc = self._docs.get(id)
            if doc is None:
                raise not_found("找不到這個撰寫工作")
            return doc

    def _change(self, id: str, fn: Callable[[dict], Any]) -> dict[str, Any]:
        with self._lock:
            doc = self._docs.get(id)
            if doc is None:
                raise not_found("找不到這個撰寫工作")
            fn(doc)
            doc["rev"] += 1
            self.app.store.write_json(f"{FOLDER}/{id}.json", doc)
            row = self._row(doc)
        self.app.bus.publish("prompt_job", row, id)
        return row

    @staticmethod
    def _row(doc: dict[str, Any]) -> dict[str, Any]:
        states = [u["state"] for u in doc["units"]]
        error = doc["error"]
        return {"id": doc["id"], "rev": doc["rev"], "kind": doc["kind"], "ws": doc["input"]["draft"]["ws"], "state": doc["state"],
                "step": doc["step"], "step_label": doc["step_label"], "done": doc["done"], "total": doc["total"],
                "created": doc["created"], "ended": doc["ended"], "title": doc.get("title", ""), "item": doc["input"]["item"],
                "ask_step": doc["ask"]["step"] if doc["ask"] else "",
                "units": {s: states.count(s) for s in ("ok", "warn", "fail")},
                "error": {k: error[k] for k in ("code", "title", "advice")} if error else None}

    def get(self, id: str) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._peek(id))

    def row(self, id: str) -> dict[str, Any]:
        with self._lock:
            return self._row(self._peek(id))

    def rows(self, state: str = "", limit: int = 100) -> list[dict[str, Any]]:
        wanted = {s for s in state.split(",") if s}
        if "active" in wanted:
            wanted |= {*ACTIVE, "needs_input"}
        with self._lock:
            docs = sorted(self._docs.values(), key=lambda d: -d["created"])
            return [self._row(d) for d in docs if not wanted or d["state"] in wanted][:max(1, min(limit, MAX_STORED * 2))]

    def active(self) -> int:
        with self._lock:
            return sum(1 for d in self._docs.values() if d["state"] in ACTIVE)

    def uses(self, asset_id: str) -> list[str]:
        """Unfinished jobs that need an asset."""
        from ..drafts import uses_asset
        with self._lock:
            return [id for id, d in self._docs.items() if d["state"] not in ENDED and uses_asset(d["input"]["draft"], asset_id)]

    # -- creating and ending

    def create(self, kind: str, draft: dict, *, card: str | None = None, idem: str = "", item: str = "", auto: bool = False) -> dict[str, Any]:
        return self.create_or_known(kind, draft, card=card, idem=idem, item=item, auto=auto)[0]

    def create_or_known(self, kind: str, draft: dict, *, card: str | None = None, idem: str = "", item: str = "",
                        auto: bool = False) -> tuple[dict[str, Any], bool]:
        """(PromptRow, True when it is new). The same `idem` gives the same job."""
        if idem and (not isinstance(idem, str) or not _IDEM.match(idem)):
            raise ApiError(400, "bad_field", "idem 只能用英文、數字和 -，最多 64 字", {"field": "idem"})
        known = self._known(idem)
        if known:
            return known, False
        draft = self._check_new(kind, draft, card)
        with self._lock:
            known = self._known(idem)
            if known:
                return known, False
            waiting = [d for d in self._docs.values() if d["state"] == "queued"]
            if len(waiting) >= MAX_ITEM_WAITING or not item and sum(1 for d in waiting if not d["input"]["item"]) >= MAX_WAITING:
                raise ApiError(429, "too_many", "等待中的撰寫工作太多，請等幾個完成後再試")
            id = str(uuid.uuid4())
            self._last = created = max(_now(), self._last + 1)          # keeps the order of jobs of the same millisecond
            title = draft["title"] or (fx.wish_of(draft) if kind == "single" else "")[:40] or KIND_NAMES.get(kind, kind)
            if kind == "read_card":
                title = f"正在看圖片 {str(card).split(':')[1]}"
            self._docs[id] = {
                "id": id, "rev": 0, "idem": idem, "kind": kind, "title": title, "state": "queued", "step": "", "step_label": "等待中",
                "done": 0, "total": 0, "created": created, "started": None, "ended": None,
                "input": {"draft": draft, "card": card if kind == "read_card" else None, "item": str(item or ""), "auto": bool(auto)},
                "skill": None, "llm": {"model": "", "n_ctx": 0, "tier": "", "degraded": [], "experience": {"manual": False, "rules": 0}}, "steps": {}, "units": [], "ask": None,
                "calls": [], "result": {}, "warnings": [], "error": None}
            try:
                row = self._change(id, lambda d: None)
            except BaseException:
                self._docs.pop(id, None)
                raise
            self._wake.notify_all()
        self._prune()
        return row, True

    def _known(self, idem: str) -> dict[str, Any] | None:
        if not idem:
            return None
        with self._lock:
            return next((self._row(d) for d in self._docs.values() if d["idem"] == idem), None)

    def _check_new(self, kind: str, draft: Any, card: str | None) -> dict[str, Any]:
        """The normalized draft, or the reason why this job cannot work."""
        if not isinstance(kind, str) or kind not in _pipelines:
            raise ApiError(400, "bad_field", "沒有這種撰寫工作", {"field": "kind"})
        draft = forms.normalize(draft)
        need = {"single": forms.GENERATE, "story_film": ("story",), "replace_film": ("rfilm",)}.get(kind)
        if need and draft["ws"] not in need:
            raise ApiError(400, "bad_field", "這個工作區不能用這種撰寫工作", {"field": "draft.ws"})
        if len(draft["ai"]["wish"]) > MAX_WISH:
            raise ApiError(400, "bad_field", f"要求最多 {MAX_WISH} 字", {"field": "ai.wish"})
        if draft["ws"] == "story" and len(draft["film_in"]["text"].encode("utf-8", "replace")) > MAX_STORY_BYTES:
            raise ApiError(400, "bad_field", "故事太長，最多 200 KB", {"field": "film_in.text"})
        if kind == "read_card":
            if not isinstance(card, str) or not card.startswith("image:") or card not in draft["cards"]:
                raise ApiError(400, "bad_field", "請選一張圖片", {"field": "card"})
            self.app.media.resolve(draft["cards"][card]["file"])
        if not self.app.cfg.llm_url:
            raise ApiError(503, "llm_unset", "還沒設定 AI（語言模型）。請到「系統設定」填入「AI 位址」")
        self.registry.refresh()
        if kind != "read_card":
            error = self.registry.folder_error()
            if error:
                raise ApiError(422, "skills_missing", error)
        if kind == "single":
            found = fx.collect(self.app, draft, cuts="known")
            self.registry.usable(fx.choose(self.registry, found)["profile"])
        return draft

    def _prune(self) -> None:
        with self._lock:
            ended = sorted((d for d in self._docs.values() if d["state"] in ENDED), key=lambda d: d["ended"] or 0)
            old = [d["id"] for d in ended[:max(0, len(self._docs) - MAX_STORED)]]
        for id in old:
            try:
                self.delete(id)
            except ApiError:
                pass

    def cancel(self, id: str) -> dict[str, Any]:
        with self._wake:
            doc = self._peek(id)
            if doc["state"] in ENDED:
                raise ApiError(409, "wrong_state", "這個撰寫工作已經結束")
            if id == self._current or doc["state"] in ("running", "waiting_gpu"):
                self._cancel.add(id)
                return self._row(doc)
            return self._change(id, lambda d: d.update(state="canceled", ended=_now(), ask=None, step_label="已取消"))

    def resume(self, id: str) -> dict[str, Any]:
        """Goes on with the first unfinished step after an error or a cancel."""
        with self._wake:
            doc = self._peek(id)
            if doc["state"] not in ("error", "canceled"):
                raise ApiError(409, "wrong_state", "只有失敗或已取消的工作可以繼續")
            self._cancel.discard(id)
            row = self._change(id, _requeue)
            self._wake.notify_all()
            return row

    def delete(self, id: str) -> None:
        with self._lock:
            doc = self._peek(id)
            if id == self._current or doc["state"] in ("running", "waiting_gpu"):
                raise ApiError(409, "wrong_state", "正在撰寫，請先取消")
            self.app.store.remove(f"{FOLDER}/{id}.json")
            del self._docs[id]
            self._checks.pop(id, None)
            self._cancel.discard(id)
            self._dirty.discard(id)
        try:
            folder = self.app.store.path("store", "prompt", id)
            if folder.exists():
                remove_tree(folder)
        except OSError:
            self.app.log.warn(f"prompt {id[:8]}: its pictures could not be deleted")
        self.app.bus.publish("prompt_gone", {"id": id}, id)

    # -- the user's part

    def answer(self, id: str, step: Any, base_rev: Any, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ApiError(400, "bad_field", "data 必須是物件", {"field": "data"})
        with self._lock:
            doc = self._peek(id)
            ask = doc["ask"]
            if doc["state"] != "needs_input" or not ask or ask["step"] != step:
                raise ApiError(409, "wrong_state", "這個工作現在不需要這個回答")
            if base_rev != doc["rev"]:
                raise conflict(self._row(doc))
            rev, name = doc["rev"], (ask["step"], ask["round"])
            check = self._checks.get(id)
            cards, draft = data.get("cards"), copy.deepcopy(doc["input"]["draft"])
        if cards is not None:
            draft = forms.normalize({**draft, "cards": cards})
        data = _plain(data)
        if check and check[:2] == name:
            findings = check[2](copy.deepcopy(data))
            if findings:
                raise ApiError(400, "bad_field", str(findings[0].get("text") or "請檢查填寫的內容"), {"field": "data", "findings": findings})
        with self._wake:
            doc = self._peek(id)
            if doc["rev"] != rev:
                raise conflict(self._row(doc))

            def put(d: dict) -> None:
                d["steps"][f"ask:{name[0]}:{name[1]}"] = {"key": "", "state": "done", "out": data, "ts": _now()}
                if cards is not None:
                    d["input"]["draft"] = draft
                d.update(ask=None, state="queued", step_label="等待中")
            self._checks.pop(id, None)
            row = self._change(id, put)
            self._wake.notify_all()
            return row

    def _unit_for(self, id: str, n: int, base_rev: Any) -> tuple[dict, dict]:
        """(document, unit) for a change of the user; call with the lock held."""
        doc = self._peek(id)
        unit = next((u for u in doc["units"] if u["n"] == n), None)
        if unit is None:
            raise not_found("找不到這一條提示詞")
        if unit["state"] == "writing":
            raise ApiError(409, "wrong_state", "這一條正在撰寫，請等它完成")
        if base_rev != unit["rev"]:
            raise conflict(copy.deepcopy(unit))
        return doc, unit

    def edit(self, id: str, n: int, prompt: Any, base_rev: Any) -> dict[str, Any]:
        """Takes a hand edit and checks it: `{"unit", "rev"}`."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ApiError(400, "bad_field", "提示詞不可空白", {"field": "prompt"})
        if len(prompt) > 60000:
            raise ApiError(400, "bad_field", "提示詞太長", {"field": "prompt"})
        with self._lock:
            doc, unit = self._unit_for(id, n, base_rev)
            stored = doc["steps"].get(f"spec:{n}")
            if stored is None:
                raise ApiError(409, "wrong_state", "這一條還沒有寫，先等它完成再修改")
            spec = Spec(**copy.deepcopy(stored["out"]))
        found = check_text(prompt, spec, by_hand=True)
        # a changed line is the user's own decision
        errors = [e for e in found["errors"] if e["code"] != "S11"]
        warnings = found["warnings"] + [e for e in found["errors"] if e["code"] == "S11"]
        with self._lock:
            self._unit_for(id, n, base_rev)

            def put(d: dict) -> None:
                u = _unit(d, n)
                u.update(prompt=found["text"], errors=errors, warnings=warnings, edited=True, zh_hant="", rev=u["rev"] + 1)
                if u["state"] != "skip":
                    u["state"] = _state_of(u)
            self._change(id, put)
            self._mark_dirty(id)
        self._refresh_result(id)
        with self._lock:
            doc = self._peek(id)
            return {"unit": copy.deepcopy(_unit(doc, n)), "rev": doc["rev"]}

    def rewrite(self, id: str, n: int, note: Any, base_rev: Any) -> dict[str, Any]:
        note = "" if note is None else note
        if not isinstance(note, str) or len(note) > 2000:
            raise ApiError(400, "bad_field", "重寫的意見最多 2000 字", {"field": "note"})
        with self._wake:
            doc, unit = self._unit_for(id, n, base_rev)
            out = {"note": note.strip(), "previous": unit["prompt"] if note.strip() else ""}
            ended = doc["state"] in ENDED

            def put(d: dict) -> None:
                u = _unit(d, n)
                u.update(state="todo", edited=False, rev=u["rev"] + 1)
                d["steps"].pop(f"skip:{n}", None)
                d["steps"].pop(f"unit:{n}", None)
                if note.strip():
                    d["steps"][f"note:{n}"] = {"key": "", "state": "done", "out": out, "ts": _now()}
                if ended:
                    _requeue(d)
            self._cancel.discard(id) if ended else None
            row = self._change(id, put)
            self._mark_dirty(id)
            self._wake.notify_all()
            return row

    def skip(self, id: str, n: int, skip: Any, base_rev: Any) -> dict[str, Any]:
        """Leaves a block out of a film or takes it in again."""
        if not isinstance(skip, bool):
            raise ApiError(400, "bad_field", "skip 必須是 true 或 false", {"field": "skip"})
        with self._wake:
            doc, _ = self._unit_for(id, n, base_rev)
            if doc["kind"] not in ("story_film", "replace_film"):
                raise ApiError(409, "wrong_state", "只有影片的分鏡可以略過")

            def put(d: dict) -> None:
                u = _unit(d, n)
                u.update(state="skip" if skip else _state_of(u), rev=u["rev"] + 1)
                d["steps"][f"skip:{n}"] = {"key": "", "state": "done", "out": skip, "ts": _now()}
            self._change(id, put)
            self._mark_dirty(id)
        self._refresh_result(id)
        return self.row(id)

    def _mark_dirty(self, id: str) -> None:
        if id == self._current:
            self._dirty.add(id)

    def _refresh_result(self, id: str) -> None:
        """Builds the result of a finished job again after an edit; asks the worker when something must be written."""
        with self._lock:
            doc = self._peek(id)
            if doc["state"] != "done":
                return
            kind = doc["kind"]
        try:
            result: dict | None = _plain(_pipelines[kind](Ctx(self, id, offline=True)))
        except (_Offline, _Pause):
            result = None
        except Exception:
            self.app.log.exception(f"prompt {id[:8]}: the result could not be built again")
            result = None
        with self._wake:
            if self._peek(id)["state"] != "done":
                return
            self._change(id, (lambda d: d.update(result=result)) if result is not None else _requeue)
            self._wake.notify_all()

    # -- worker

    def _next(self) -> str:
        """Oldest waiting job; short ones before films. Call with the lock held."""
        waiting = [d for d in self._docs.values() if d["state"] == "queued"]
        waiting.sort(key=lambda d: (d["kind"] not in ("single", "read_card"), d["created"]))
        return waiting[0]["id"] if waiting else ""

    def _must_yield(self, id: str) -> bool:
        with self._lock:
            if self._docs[id]["kind"] in ("single", "read_card"):
                return False
            return any(d["state"] == "queued" and d["kind"] in ("single", "read_card") for d in self._docs.values())

    def _work(self) -> None:
        while not self._stop.is_set():
            with self._wake:
                id = self._next()
                if id:
                    self._current = id
                elif self._gate is None:
                    self._wake.wait(1.0)
                    continue
            if not id:                              # a film that let a short job go first was cancelled meanwhile
                self._release()
                continue
            try:
                self._run(id)
            except Exception:                       # a full disk or a deleted document must not end the thread
                self.app.log.exception(f"prompt {id[:8]}: the worker goes on after an error")
                with self._lock:
                    doc = self._docs.get(id)
                    if doc is not None and doc["state"] not in (*ENDED, "needs_input"):
                        doc.update(state="error", ended=_now(), error=_error(ApiError(500, "internal", "程式內部錯誤")))
                self._stop.wait(1.0)
            finally:
                with self._lock:
                    self._current = ""
        self._release()

    def _release(self) -> None:
        held, self._gate = self._gate, None
        if held is not None:
            held.__exit__(None, None, None)

    def _run(self, id: str) -> None:
        keep_gate = False
        self.registry.refresh()
        try:
            def begin(d: dict) -> None:
                d.update(state="running", error=None, ended=None, started=d["started"] or _now())
            self._change(id, begin)
            while True:
                with self._lock:
                    self._dirty.discard(id)
                result = _plain(_pipelines[self._peek(id)["kind"]](Ctx(self, id)))
                with self._lock:
                    if id in self._dirty:
                        continue
                    if id in self._cancel:
                        raise Cancelled()
                    self._change(id, lambda d: d.update(state="done", ended=_now(), result=result, step="done", step_label="完成",
                                                       done=len(d["units"]) or d["total"], total=len(d["units"]) or d["total"]))
                    break
        except _Pause:
            self._finish(id, lambda d: d.update(state="needs_input"))
        except _Yield:
            keep_gate = True
            self._finish(id, lambda d: d.update(state="queued", step_label="讓較短的工作先做"))
        except Cancelled:
            if id in self._cancel:
                self._finish(id, lambda d: d.update(state="canceled", ended=_now(), step_label="已取消"))
            else:                                   # the server stops; the job goes on after the next start
                self._finish(id, lambda d: d.update(state="queued"))
        except ApiError as error:
            self.app.log.warn(f"prompt {id[:8]}: {error.code}")
            self._finish(id, lambda d: d.update(state="error", ended=_now(), error=_error(error)))
        except Exception:
            self.app.log.exception(f"prompt {id[:8]} failed")
            self._finish(id, lambda d: d.update(state="error", ended=_now(), error=_error(ApiError(500, "internal", "程式內部錯誤"))))
        finally:
            if not keep_gate:
                self._release()
            with self._lock:
                self._cancel.discard(id)
                self._dirty.discard(id)

    def _finish(self, id: str, fn: Callable[[dict], Any]) -> None:
        def put(d: dict) -> None:
            for unit in d["units"]:
                if unit["state"] == "writing":
                    unit["state"] = "todo"
            if id in self._cancel and d["ask"]:
                d["ask"] = None
            fn(d)
            if id in self._cancel and d["state"] in ("queued", "needs_input"):      # cancelled in the last moment
                d.update(state="canceled", ended=_now(), ask=None, step_label="已取消")
        self._change(id, put)

    # -- answers for other parts of the program

    def patch(self, id: str) -> dict[str, Any]:
        """What the result changes in a workspace. ARCHITECTURE.md 7.6."""
        doc = self.get(id)
        if doc["state"] != "done":
            raise ApiError(409, "wrong_state", "提示詞還沒有寫好")
        from . import patches
        return patches.build(self, doc)

    def check(self, draft: dict) -> dict[str, Any]:
        """Checks the prompt of a draft with its present settings: `{text, parts, stale}`."""
        from . import patches
        return patches.check(self, forms.normalize(draft))


def _requeue(doc: dict) -> None:
    doc.update(state="queued", error=None, ended=None, ask=None, step_label="等待中")


def _error(error: ApiError) -> dict[str, str]:
    advice = _ADVICE.get(error.code, "可以按「繼續」再試一次；已完成的部分會保留。")
    if error.code == "llm_error" and error.details.get("retry") is False and "raw" not in error.details:
        advice = "照上面的說明修正後按「繼續」；已完成的部分會保留。"
    return {"code": error.code, "title": error.message, "advice": advice,
            "raw": str(error.details.get("raw") or "")[:4000]}


def create(app: Any) -> Engine:
    return Engine(app)
