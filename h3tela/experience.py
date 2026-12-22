"""模型經驗: what the owner writes by hand, and short rules condensed from the ratings in the history.

The two parts are stored apart. The automatic part is always rebuilt from the ratings, so a changed or withdrawn
rating changes it; the hand-written part is never touched by it. ARCHITECTURE.md section 8.10.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
import threading
import time
from contextlib import nullcontext
from typing import Any

from .errors import ApiError, Cancelled, bad_request, conflict, not_found
from .prompts import budget
from .prompts.hans import to_hans
from .prompts.llm import Overflow, find_object

FILE, NOTES = "experience.json", "experience_notes.json"
MAX_MANUAL, MAX_RULE, MAX_RULES, MAX_OTHER, MAX_BANNED = 4000, 160, 12, 6, 100
MAX_FEEDBACK = 60                       # newest ratings that are read
KEEP = 500                              # ratings that are stored
EXCERPT, SHORT = 900, 200                # characters of a prompt; the short form when the context is small
ANSWER = 4000                            # tokens
SCOPES = ("all", "multi", "replace", "fl", "t2v", "film")
# which rules a workspace gets besides "all"
USES = {"multi": ("multi",), "replace": ("replace",), "fl": ("fl",), "t2v": ("t2v",), "md": ("film",), "pack": ("film",),
        "story": ("film",), "rfilm": ("film", "replace")}
SCOPE_OF = {"md": "film", "pack": "film", "story": "film", "rfilm": "replace"}
_FORMAT = re.compile(r"<\s*/?\s*(?:Picture|Video|Audio|Subject|d)\b[^>]*>|\[Shot|subject_definitions|retention_analysis|"
                     r"detailed_description|overall_soundscape|non_diegetic_music|integrated_multimodal", re.I)

_TASK = """你是视频提示词系统的经验整理员。用户给生成好的影片打 1-5 分并写补充说明，你把这些评价浓缩成写提示词时可以照做的规则。

规则的写法：
- 每条一句话，不超过 60 个字，说清楚写提示词时要怎么写，例如「手拿东西时写清楚哪只手、握在哪里、手指怎么接触」。
- 只写通用的做法，不写某一支影片特有的人名、剧情和地点。
- 意思相同的评价合成一条；互相矛盾时以较新的为准（编号越大越新）。
- 4-5 分：说明里称赞的写法要保留成规则。1-2 分：把说明里的问题改写成避免它的正面做法。3 分：只看说明。
- 没有说明的评价不要猜原因，不能单独产生规则。
- 说明里没有提到的事不要自己补充。
- 不写格式、标签、段落名称和时间码，这些有别的规则。
- scope 是规则适用的模式：all 全部，multi 多图参考，replace 人物替换，fl 首尾帧，t2v 文生视频，film 长片分镜。只有一种模式才会遇到的问题写该模式，其余写 all。
- from 写这条规则来自哪些评价的编号。
- 「现有规则」里仍然成立的，文字尽量不变；评价已经不支持的删掉。
- 「用户自己写的」已经会照做，不要重复。「用户删掉的」不要再写，换个说法也不行。
- 最多 12 条，重要的在前。没有可以写的就给空数组。

other：说明里提到、但改提示词解决不了的问题（画面闪烁、模糊、噪点、生成速度），每项一句话并写出提示词以外的建议，例如「画面模糊：提高解析度或步数」。只要写清楚提示词就可能改善，就写进 rules，不写进 other。没有就给空数组。

each：先逐条看每一个有说明的评价，n 是编号，to 写它归到哪里：rule（写成或并入一条规则）、other、skip（用户自己写的或删掉的已经包括它）。每个有说明的评价都要出现一次；称赞也要归到 rule。然后 rules 和 other 照 each 写。

用简体中文。只输出一个 JSON 对象。"""

_S = {"type": "string"}
_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["each", "rules", "other"], "properties": {
    "each": {"type": "array", "maxItems": MAX_FEEDBACK, "items": {
        "type": "object", "additionalProperties": False, "required": ["n", "to"],
        "properties": {"n": {"type": "integer"}, "to": {"type": "string", "enum": ["rule", "other", "skip"]}}}},
    "rules": {"type": "array", "maxItems": MAX_RULES, "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "scope", "from"],
        "properties": {"text": _S, "scope": {"type": "string", "enum": list(SCOPES)},
                       "from": {"type": "array", "items": {"type": "integer"}, "maxItems": 60}}}},
    "other": {"type": "array", "items": _S, "maxItems": MAX_OTHER}}}


def _same(a: str) -> str:
    return re.sub(r"\W+", "", to_hans(a)).lower()


def _line(text: Any, most: int) -> str:
    return " ".join(str(text or "").split())[:most].strip()


class Experience:
    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.RLock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._force = False
        self._tried: str | None = None                  # digest of the last run, also of one that broke
        self._state = "idle"
        self._thread: threading.Thread | None = None
        self._doc = self._clean(app.store.read_json(FILE, {}))
        self._notes = self._clean_notes(app.store.read_json(NOTES, {}))

    @staticmethod
    def _clean_notes(raw: Any) -> dict[str, dict[str, Any]]:
        rows = raw.get("rows") if isinstance(raw, dict) else None
        out = {}
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("id", "scope", "note", "prompt")) \
                    and all(type(row.get(k)) is int for k in ("rev", "created", "rating")) and 1 <= row["rating"] <= 5:
                out[row["id"]] = row
        return out

    @staticmethod
    def _clean(raw: Any) -> dict[str, Any]:
        raw = raw if isinstance(raw, dict) else {}

        def texts(name: str, most: int, count: int) -> list[str]:
            rows = raw.get(name)
            return [_line(x, most) for x in rows if isinstance(x, str) and x.strip()][-count:] if isinstance(rows, list) else []

        def number(name: str) -> int:
            value = raw.get(name)
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
        rules = []
        for row in raw.get("rules") if isinstance(raw.get("rules"), list) else []:
            if isinstance(row, dict) and isinstance(row.get("text"), str) and row["text"].strip():
                jobs = row.get("jobs") if isinstance(row.get("jobs"), list) else []
                rules.append({"id": str(row.get("id") or secrets.token_hex(6))[:40], "text": _line(row["text"], MAX_RULE),
                              "scope": row.get("scope") if row.get("scope") in SCOPES else "all",
                              "jobs": [j for j in jobs if isinstance(j, str)][:60]})
        manual = raw.get("manual")
        return {"schema": 1, "rev": number("rev"), "use": raw.get("use") is not False, "auto": raw.get("auto") is not False,
                "manual": manual[:MAX_MANUAL] if isinstance(manual, str) else "", "manual_rev": number("manual_rev"),
                "rules": rules[:MAX_RULES], "other": texts("other", MAX_RULE, MAX_OTHER), "banned": texts("banned", MAX_RULE, MAX_BANNED),
                "digest": str(raw.get("digest") or ""), "count": number("count"), "updated": number("updated"),
                "error": str(raw.get("error") or "")[:500]}

    # -- service

    def start(self) -> None:
        self.app.bus.subscribe("job", self.poke)
        self.app.bus.subscribe("job_gone", self.poke)
        self._thread = threading.Thread(target=self._run, name="experience", daemon=True)
        self._thread.start()
        self.poke()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(5)

    def poke(self, _event: Any = None) -> None:
        """Something about a job changed; whether a rating did is found out later, in the own thread."""
        self._wake.set()

    # -- for the page

    def view(self) -> dict[str, Any]:
        with self._lock:
            doc = copy.deepcopy(self._doc)
            state = self._state
        jobs = self.app.jobs
        for rule in doc["rules"]:                       # a link only to entries that still exist
            rule["jobs"] = [j for j in rule["jobs"] if jobs is not None and jobs.has(j)]
        return {**{k: doc[k] for k in ("rev", "use", "auto", "manual", "manual_rev", "rules", "other", "count", "updated", "error")},
                "state": state, "llm": bool(self.app.cfg.llm_url), "limits": {"manual": MAX_MANUAL, "rules": MAX_RULES}}

    def patch(self, body: dict[str, Any]) -> dict[str, Any]:
        for key in body:
            if key not in ("use", "auto", "manual", "manual_rev"):
                raise bad_request(f"不認得的欄位 {str(key)[:40]}", field=str(key)[:40])
        for key in ("use", "auto"):
            if key in body and not isinstance(body[key], bool):
                raise bad_request(f"{key} 必須是 true 或 false", field=key)
        manual = body.get("manual")
        if "manual" in body and (not isinstance(manual, str) or len(manual) > MAX_MANUAL):
            raise bad_request(f"自己寫的經驗最多 {MAX_MANUAL} 字", field="manual")
        with self._lock:
            if "manual" in body and manual != self._doc["manual"]:
                if body.get("manual_rev") != self._doc["manual_rev"]:
                    raise conflict(self.view(), "別的裝置已經改過自己寫的經驗")
            new = {k: body[k] for k in ("use", "auto", "manual") if k in body}
            if "manual" in new and new["manual"] != self._doc["manual"]:
                new["manual_rev"] = self._doc["manual_rev"] + 1
            self._save(**new)
        if "auto" in new:
            self.poke()
        return self.view()

    def rule(self, ident: str, action: Any, shown: Any = "") -> dict[str, Any]:
        """`delete`: gone for good. `mine`: moves to the hand-written part. Neither comes back by itself.

        shown = the rule in the script the page shows; used for the hand-written part when it says the same.
        """
        if action not in ("delete", "mine"):
            raise bad_request("action 只能是 delete 或 mine", field="action")
        with self._lock:
            row = next((r for r in self._doc["rules"] if r["id"] == ident), None)
            if row is None:
                raise not_found("這條經驗已經更新或刪除")
            new: dict[str, Any] = {"rules": [r for r in self._doc["rules"] if r["id"] != ident]}
            if action == "mine":
                words = shown if isinstance(shown, str) and _same(shown) == _same(row["text"]) else row["text"]
                text = (self._doc["manual"].rstrip() + "\n" + _line(words, MAX_RULE)).strip()
                if len(text) > MAX_MANUAL:
                    raise bad_request(f"自己寫的經驗最多 {MAX_MANUAL} 字", field="manual")
                new.update(manual=text, manual_rev=self._doc["manual_rev"] + 1)
            new["banned"] = [*self._doc["banned"], row["text"]][-MAX_BANNED:]
            self._save(**new)
        return self.view()

    def update(self) -> dict[str, Any]:
        """整理 now, also when nothing changed."""
        with self._lock:
            if self._state == "idle":
                self._state = "waiting"
            self._force = True
        self._tell()
        self._wake.set()
        return self.view()

    def _save(self, **changes: Any) -> None:
        with self._lock:
            if all(self._doc.get(k) == v for k, v in changes.items()):
                return
            doc = {**self._doc, **changes, "rev": self._doc["rev"] + 1}
            self.app.store.write_json(FILE, doc)
            self._doc = doc
        self._tell()

    def _tell(self) -> None:
        view = self.view()
        self.app.bus.publish("experience", {k: view[k] for k in ("rev", "state", "updated", "error")}, key="experience")

    # -- for the prompt writer

    def block(self, ws: str, rules: bool = True) -> tuple[str, dict[str, Any]]:
        """(section for a system message or "", {"manual": bool, "rules": number})."""
        with self._lock:
            doc = self._doc
            if not doc["use"]:
                return "", {"manual": False, "rules": 0}
            manual = to_hans(doc["manual"].strip())
            wanted = ("all", *USES.get(ws, ()))
            mine = [r["text"] for r in doc["rules"] if r["scope"] in wanted] if rules else []
        if not manual and not mine:
            return "", {"manual": False, "rules": 0}
        out = ["=== 使用经验 ===\n下面是用户长期的要求和过去评价整理的经验，写内容时照做。它们不改变输出格式、段落、标签、时间和锁定的台词；"
               "和这一次的用户要求冲突时，以这一次的要求为准。"]
        if manual:
            out.append("用户自己写的（比整理的经验优先）:\n" + manual)
        if mine:
            out.append("从过去的评价整理的:\n" + "\n".join(f"- {x}" for x in mine))
        return "\n\n".join(out), {"manual": bool(manual), "rules": len(mine)}

    # -- condensing

    def _keep(self, notes: dict[str, dict[str, Any]]) -> None:
        """Call with the lock held."""
        rows = sorted(notes.values(), key=lambda r: (r["created"], r["id"]))[-KEEP:]
        self._notes = {r["id"]: r for r in rows}
        self.app.store.write_json(NOTES, {"schema": 1, "rows": rows})

    @staticmethod
    def _note(job: dict[str, Any]) -> dict[str, Any]:
        form = job["draft"]["form"]
        text = str((job.get("sent") or {}).get("md_text") or "") or str(form.get("prompt") or "") or str((form.get("md") or {}).get("text") or "")
        return {"id": job["id"], "rev": job["rev"], "created": job["created"],
                "scope": SCOPE_OF.get(job["draft"]["ws"], job["draft"]["ws"]), "rating": job["rating"],
                "note": str(job["note"] or "").strip()[:2000], "prompt": text.strip()[:EXCERPT]}

    def remember(self, job: dict[str, Any]) -> None:
        """A history entry is about to be deleted: the own thread may not have read its rating yet."""
        with self._lock:
            known = self._notes.get(job["id"])
            if not job["rating"] or known and known["rev"] == job["rev"]:
                return
            try:
                self._keep({**self._notes, job["id"]: self._note(job)})
            except (OSError, ApiError):
                self.app.log.exception("experience: the rating of a deleted entry was not kept")

    def _feedback(self) -> list[dict[str, Any]]:
        """The newest ratings, those with a note last and oldest first, so that plain ratings never push out a note.

        A copy stays when the history entry is deleted; taking the rating back removes it.
        """
        jobs = self.app.jobs
        if jobs is None:
            return []
        with self._lock:
            notes = self._notes
        full = min(r["created"] for r in notes.values()) if len(notes) >= KEEP else -1
        fresh, gone = {}, set()
        for row in jobs.rows():
            known = notes.get(row["id"])
            if not row["rating"]:
                if known:
                    gone.add(row["id"])
                continue
            if known["rev"] == row["rev"] if known else row["created"] <= full:
                continue
            try:
                job = jobs.snapshot(row["id"])
            except ApiError:
                continue                                # deleted a moment ago
            if job["rating"]:
                fresh[job["id"]] = self._note(job)
        with self._lock:
            if fresh or gone:
                self._keep({k: v for k, v in {**self._notes, **fresh}.items() if k not in gone})
            rows = list(self._notes.values())
        return sorted(rows, key=lambda r: (bool(r["note"]), r["created"], r["id"]))[-MAX_FEEDBACK:]

    @staticmethod
    def _digest(rows: list[dict[str, Any]]) -> str:
        """Of the ratings with a note: the others cannot change a rule."""
        said = [[r["id"], r["rating"], r["note"]] for r in rows if r["note"]]
        return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode("utf-8", "surrogatepass")).hexdigest() if said else ""

    def _news(self, digest: str) -> bool:
        """Must the automatic update run? Without a language model it waits until there is one."""
        with self._lock:
            return self._doc["auto"] and digest not in (self._doc["digest"], self._tried) and bool(self.app.cfg.llm_url or not digest)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self._turn()
            except Cancelled:
                return
            except Exception:                           # the thread must survive a bad answer or file
                self.app.log.exception("experience failed")
                self._set("idle")

    def _set(self, state: str) -> None:
        with self._lock:
            if self._state == state:
                return
            self._state = state
        self._tell()

    def _cancelled(self) -> bool:
        return self._stop.is_set() or self.app.stopping

    def _turn(self) -> None:
        rows = self._feedback()                         # also when `auto` is off: the entries may be deleted later
        if not self._force:
            digest = self._digest(rows)
            if not self._news(digest):                  # most events of a job have nothing to do with ratings
                if digest == self._doc["digest"]:
                    self._save(count=len(rows))
                self._set("idle")
                return
            self._set("waiting")
            end = time.monotonic() + self.app.tuning["experience_s"]
            while not self._force:                      # several ratings in a row become one call
                left = end - time.monotonic()
                if left <= 0:
                    break
                if self._stop.wait(min(left, 0.5)):
                    return
                if self._wake.is_set():                 # only another rating starts the time again, no other event
                    self._wake.clear()
                    now = self._digest(self._feedback())
                    if not self._force and not self._news(now):
                        self._set("idle")
                        return
                    if now != digest:
                        digest, end = now, time.monotonic() + self.app.tuning["experience_s"]
        with self._lock:
            self._force = False
        rows = self._feedback()
        self._tried = digest = self._digest(rows)       # a run that breaks is not repeated by every event of a job
        with_note = [r for r in rows if r["note"]]
        if not with_note:                               # nothing to learn from: no call
            self._save(rules=[], other=[], digest=digest, count=len(rows), updated=int(time.time() * 1000), error="")
            self._set("idle")
            return
        self._set("running")
        try:
            rules, other = self._condense(rows)
        except ApiError as error:
            # the digest is kept: the next rating or the button tries again, not every event of a job
            self._save(digest=digest, error=error.message, count=len(rows))
        else:
            with self._lock:
                gone = {_same(x) for x in self._doc["banned"]}
                rules = [r for r in rules if _same(r["text"]) not in gone]          # deleted while the model was writing
                self._save(rules=rules, other=other, digest=digest, count=len(rows), updated=int(time.time() * 1000), error="")
        self._set("idle")

    def _condense(self, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        client = self.app.prompts.llm
        gate = self.app.gate
        client.need()
        most = EXCERPT
        while True:
            with self._lock:
                old, banned, manual = copy.deepcopy(self._doc["rules"]), list(self._doc["banned"]), self._doc["manual"]
            parts = ["现有规则:\n" + ("\n".join(f"- [{r['scope']}] {r['text']}" for r in old) or "（没有）")]
            if manual.strip():
                parts.append("用户自己写的:\n" + to_hans(manual.strip()))
            if banned:
                parts.append("用户删掉的:\n" + "\n".join(f"- {x}" for x in banned))
            parts.append("评价:\n" + "\n\n".join(
                f"[{n}] 模式 {r['scope']}，{r['rating']} 分\n说明: {to_hans(r['note']) or '（没有）'}\n提示词节录: {r['prompt'][:most] or '（没有）'}"
                for n, r in enumerate(rows, 1)))
            parts.append("现在输出 JSON。")
            size = client.need()["n_ctx"]
            smaller = (rows, SHORT) if most > SHORT else (rows[len(rows) // 2:], most)      # shorter prompts, then the newer half
            if (len(rows) > 1 or most > SHORT) \
                    and budget.text_tokens(_TASK) + budget.parts_tokens(parts, client.image_factor) > budget.room(size, ANSWER, repair=False):
                rows, most = smaller
                continue
            messages = [{"role": "system", "parts": [_TASK]}, {"role": "user", "parts": ["\n\n".join(parts)]}]
            hold = gate.llm(self._cancelled, lambda text: self._set("waiting")) if gate is not None else nullcontext()
            problem = ""
            with hold:
                self._set("running")                    # until here a render may have kept the card
                for attempt in range(2):
                    try:
                        answer = client.chat(messages, temperature=0.2, max_tokens=ANSWER, cancelled=self._cancelled, schema=_SCHEMA)
                    except Overflow:
                        problem = "overflow"
                        break
                    try:
                        found = find_object(answer["text"])
                    except ValueError:
                        found = {}
                    if isinstance(found.get("rules"), list):
                        return self._accept(found, rows, old, banned, manual)
            if problem and (len(rows) > 1 or most > SHORT):
                rows, most = smaller
                continue
            raise ApiError(502, "llm_error", "語言模型沒有給出可用的整理結果，請再按一次更新")

    @staticmethod
    def _accept(found: dict[str, Any], rows: list[dict[str, Any]], old: list[dict[str, Any]], banned: list[str],
                manual: str) -> tuple[list[dict[str, Any]], list[str]]:
        """Only rules that come from a rating with a note, without markup, new to the user's own text and never deleted."""
        seen = {_same(x) for x in banned} | {_same(x) for x in manual.splitlines() if x.strip()}
        ids = {_same(r["text"]): r["id"] for r in old}
        rules = []
        for row in found["rules"]:
            if not isinstance(row, dict):
                continue
            text = to_hans(_line(row.get("text"), MAX_RULE).lstrip("-•· "))
            came = row.get("from") if isinstance(row.get("from"), list) else []
            jobs = [rows[n - 1]["id"] for n in dict.fromkeys(n for n in came if type(n) is int and 1 <= n <= len(rows)) if rows[n - 1]["note"]]
            key = _same(text)
            if not key or key in seen or not jobs or _FORMAT.search(text):
                continue
            seen.add(key)
            rules.append({"id": ids.get(key) or secrets.token_hex(6), "text": text, "jobs": jobs,
                          "scope": row["scope"] if row.get("scope") in SCOPES else "all"})
        other = found.get("other") if isinstance(found.get("other"), list) else []
        return rules[:MAX_RULES], [x for x in (_line(t, MAX_RULE) for t in other if isinstance(t, str)) if x][:MAX_OTHER]


def create(app: Any) -> Experience:
    return Experience(app)
