"""生成清單: frozen drafts between the form and the queue, and the automatic batches. Sections 4.8 and 8.6."""
from __future__ import annotations

import copy
import queue
import re
import secrets
import threading
import time
from typing import Any

from . import forms
from .drafts import apply_patch, refresh_cards, uses_asset
from .errors import ApiError, bad_request, conflict, not_found
from .prompts.stamp import moved, swapped

MAX_ITEMS = 1000
MAX_NEW = 50
MAX_IDS = 200
STATES = ("pending", "writing", "ok", "warn", "fail", "sent")
_ID = re.compile(r"^[0-9a-f]{16}$")
_JOB_DONE = ("done", "reused", "error", "canceled")
_RECHECK_S = 30.0                               # writing items are compared with their prompt job this often


def _now() -> int:
    return int(time.time() * 1000)


class Items:
    """The live items and their thread. Every item is also in `items/<id>.json`. `_busy` holds items with a write or send in progress."""

    def __init__(self, app: Any):
        self._app = app
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}
        self._busy: set[str] = set()
        self._wake: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        for ident in app.store.ids("items"):
            try:
                item = app.store.read_json(f"items/{ident}.json")
                if item is not None:
                    self._items[ident] = self._load(ident, item)
            except (ApiError, OSError, KeyError, TypeError, ValueError, AttributeError):
                app.log.error(f"item {ident} cannot be read and is not shown")
        app.bus.subscribe("prompt_job", self._on_prompt)

    @staticmethod
    def _load(ident: str, raw: dict) -> dict:
        if not _ID.match(ident) or raw["state"] not in STATES:
            raise KeyError(ident)
        draft = forms.normalize(raw["draft"], raw["ws"])
        return {"id": ident, "rev": int(raw["rev"]), "ws": raw["ws"], "title": str(raw.get("title") or ""),
                "created": int(raw["created"]), "draft": draft, "state": raw["state"],
                "findings": list(raw.get("findings") or []), "issues": list(raw.get("issues") or []),
                "prompt_job": str(raw.get("prompt_job") or ""), "jobs": list(raw.get("jobs") or []),
                "auto": str(raw.get("auto") or ""), "auto_confirm": list(raw.get("auto_confirm") or []),
                "error": str(raw.get("error") or "")}

    # -- small helpers

    def _on_prompt(self, row: dict) -> None:
        """Bus callback in the publisher's thread: only queue the id."""
        if row.get("item"):
            self._wake.put(str(row.get("id") or ""))

    def _save(self, item: dict, **changes: Any) -> dict:
        """Raises rev, writes, then replaces the live item. Call with the lock held; returns a copy."""
        new = {**item, **copy.deepcopy(changes), "rev": item["rev"] + 1}
        self._app.store.write_json(f"items/{item['id']}.json", new)
        self._items[item["id"]] = new
        return copy.deepcopy(new)

    def _publish(self, item: dict) -> None:
        self._app.bus.publish("item", {k: v for k, v in item.items() if k != "draft"}, item["id"])

    def _change(self, ident: str, **changes: Any) -> dict | None:
        """Save and publish; None when the item was deleted meanwhile."""
        with self._lock:
            item = self._items.get(ident)
            if item is None:
                return None
            new = self._save(item, **changes)
        self._publish(new)
        return new

    def _ordered(self) -> list[dict]:
        return sorted(self._items.values(), key=lambda i: (i["created"], i["id"]))

    @staticmethod
    def _ids(value: Any) -> list[str]:
        if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
            raise bad_request("ids 必須是清單，至少一項")
        if len(value) > MAX_IDS:
            raise bad_request(f"一次最多 {MAX_IDS} 項")
        return list(dict.fromkeys(value))

    @staticmethod
    def _codes(value: Any) -> list[str]:
        value = [] if value is None else value
        if not isinstance(value, list) or len(value) > 100 or not all(isinstance(v, str) and len(v) <= 64 for v in value):
            raise bad_request("confirm 必須是代碼清單")
        return list(dict.fromkeys(value))

    # -- reading

    def list(self, ws: str = "") -> list[dict]:
        if ws and ws not in forms.WORKSPACES:
            raise bad_request("沒有這個工作區")
        with self._lock:
            rows = [copy.deepcopy(i) for i in self._ordered() if not ws or i["ws"] == ws]
        for row in rows:
            refresh_cards(self._app, row["draft"])
        return rows

    def uses(self, asset_id: str) -> int:
        with self._lock:
            return sum(1 for i in self._items.values() if uses_asset(i["draft"], asset_id))

    # -- editing

    def add(self, drafts: Any) -> list[dict]:
        if not isinstance(drafts, list) or not drafts or len(drafts) > MAX_NEW:
            raise bad_request(f"drafts 必須是清單，一次 1 到 {MAX_NEW} 項")
        clean = []
        for draft in drafts:
            draft = refresh_cards(self._app, forms.normalize(draft))
            if draft["ws"] in ("story", "rfilm"):
                raise ApiError(400, "bad_field", "長片要在自己的頁面製作，不能加入清單", {"field": "ws"})
            clean.append(draft)
        made = []
        with self._lock:
            if len(self._items) + len(clean) > MAX_ITEMS:
                raise ApiError(429, "too_many", f"清單最多 {MAX_ITEMS} 項，請先清掉一些")
            newest = max((i["created"] for i in self._items.values()), default=0)
            created = max(_now(), newest + 1)
            for n, draft in enumerate(clean):
                item = {"id": secrets.token_hex(8), "rev": 0, "ws": draft["ws"], "title": draft["title"], "created": created + n,
                        "draft": draft, "state": "pending", "findings": [], "issues": [], "prompt_job": "", "jobs": [],
                        "auto": "", "auto_confirm": [], "error": ""}
                made.append(self._save(item))
        for item in made:
            self._publish(item)
        return made

    def edit(self, ident: str, base_rev: Any, draft: Any, title: Any) -> dict:
        if title is not None and not isinstance(title, str):
            raise bad_request("title 必須是文字")
        with self._lock:
            ws = self._editable(ident, base_rev)["ws"]
        clean = None if draft is None else refresh_cards(self._app, forms.normalize(draft, ws))
        with self._lock:
            item = self._editable(ident, base_rev)
            changes: dict[str, Any] = {}
            if clean is not None and clean != item["draft"]:
                # old findings describe the old text, and an automatic batch must not send something unseen
                changes = {"draft": clean, "state": "pending", "findings": [], "issues": [], "error": "", "auto": "",
                           "auto_confirm": []}
            if title is not None:
                changes["title"] = title[:120]
                changes["draft"] = {**changes.get("draft", item["draft"]), "title": title[:120]}
            batch = item["auto"]
            new = self._save(item, **changes)
        self._publish(new)
        if batch and not new["auto"]:
            self._wake.put("")
        return new

    def _editable(self, ident: str, base_rev: Any) -> dict:
        item = self._items.get(ident)
        if item is None:
            raise not_found("找不到這張清單卡片")
        if base_rev is not None and (isinstance(base_rev, bool) or not isinstance(base_rev, int)):
            raise bad_request("base_rev 必須是整數")
        if base_rev is not None and base_rev != item["rev"]:
            raise conflict(copy.deepcopy(item), "這張卡片剛在別處改過")
        if item["state"] == "writing" or ident in self._busy:
            raise ApiError(409, "wrong_state", "正在撰寫或送出，請先停止或等它完成")
        return item

    def delete(self, body: dict) -> list[str]:
        """`{ids}` or `{ws, states}`. Items that are being written or sent stay."""
        with self._lock:
            if "ids" in body:
                wanted = [i for i in self._ids(body["ids"]) if i in self._items]
            else:
                ws, states = body.get("ws"), body.get("states")
                if ws not in forms.WORKSPACES or not isinstance(states, list) or any(s not in STATES for s in states):
                    raise bad_request("需要 ids，或 ws 和 states")
                wanted = [i["id"] for i in self._ordered() if i["ws"] == ws and i["state"] in states]
            free = [i for i in wanted if self._items[i]["state"] != "writing" and i not in self._busy]
            if wanted and not free:
                raise ApiError(409, "wrong_state", "正在撰寫或送出的卡片不能刪除，請先停止")
            gone = []
            for ident in free:
                self._app.store.remove(f"items/{ident}.json")
                gone.append((ident, self._items.pop(ident)["ws"]))
        for ident, ws in gone:
            self._app.bus.publish("item_gone", {"id": ident, "ws": ws}, ident)
        if gone:
            self._wake.put("")
        return free

    # -- writing prompts

    def _claim(self, ident: str) -> dict:
        """Marks an item as busy and returns a copy, or raises why it cannot be used now."""
        with self._lock:
            item = self._items.get(ident)
            if item is None:
                raise not_found("找不到這張清單卡片")
            if ident in self._busy or item["state"] == "writing":
                raise ApiError(409, "wrong_state", "這張卡片正在撰寫或送出")
            self._busy.add(ident)
            return copy.deepcopy(item)

    def _release(self, ident: str) -> None:
        with self._lock:
            self._busy.discard(ident)

    @staticmethod
    def _failed(ident: str, error: ApiError) -> dict:
        issues = error.details.get("issues")
        return {"item": ident, "code": error.code, "error": error.message, "issues": issues if isinstance(issues, list) else []}

    def write(self, ids: Any, auto: Any = False, confirm: Any = None) -> dict:
        """One `single` prompt job per item. `auto`: check first, and send the good ones when all are written."""
        ids, confirm = self._ids(ids), self._codes(confirm)
        if self._app.prompts is None:
            raise ApiError(503, "llm_unset", "這個伺服器沒有撰寫提示詞的功能")
        batch = secrets.token_hex(8) if auto is True else ""
        jobs, failed, claimed = [], [], []
        try:
            for ident in ids:
                try:
                    item = self._claim(ident)
                    claimed.append(ident)
                    if batch:
                        self._check_before(item, confirm)
                    # all items of a batch become `writing` before the first job starts, so it cannot end early
                    self._change(ident, state="writing", prompt_job="", findings=[], issues=[], error="",
                                 auto=batch, auto_confirm=confirm if batch else [])
                except ApiError as error:
                    if ident in claimed:
                        self._release(ident)
                        claimed.remove(ident)
                    failed.append(self._failed(ident, error))
            for ident in claimed:
                try:
                    jobs.append({"item": ident, "prompt_job": self._start_prompt(ident)})
                except ApiError as error:
                    self._give_up(ident, error.message)
                    failed.append(self._failed(ident, error))
        finally:
            for ident in claimed:
                self._release(ident)
        self._wake.put("")
        return {"jobs": jobs, "failed": failed}

    def _give_up(self, ident: str, text: str) -> None:
        """The prompt job could not be created; an item that was stopped meanwhile stays as it is."""
        with self._lock:
            item = self._items.get(ident)
            if item is None or item["state"] != "writing":
                return
        self._change(ident, state="fail", error=text, auto="", auto_confirm=[])

    def _check_before(self, item: dict, confirm: list[str]) -> None:
        """Refuses an item whose settings would be refused later, before any LLM work."""
        from . import preflight

        issues = preflight.run(self._app, item["draft"], prompt=False)["issues"]
        block = [i for i in issues if i["level"] == "block"]
        ask = [i for i in issues if i["level"] == "confirm" and i["code"] not in confirm]
        if not block and not ask:
            return
        text = (block or ask)[0]["text"]
        self._change(item["id"], issues=issues, error=text)
        if block:
            raise ApiError(422, "preflight_failed", text, {"issues": issues})
        raise ApiError(409, "needs_confirm", text, {"issues": issues})

    def _start_prompt(self, ident: str) -> str:
        """Creates the prompt job. The rev of the `writing` item is the idem key, so a crash cannot double it."""
        with self._lock:
            item = self._items.get(ident)
            if item is None:
                raise not_found("找不到這張清單卡片")
            if item["state"] != "writing":
                raise ApiError(409, "wrong_state", "已停止撰寫")
            item = copy.deepcopy(item)
        draft = item["draft"]
        prompt = draft["form"]["prompt"]
        # as 請 AI 撰寫 in the form does: without a wish the prompt is the wish, unless it describes other material
        if not draft["ai"]["wish"].strip() and prompt.strip() and not swapped(draft) and not moved(draft):
            draft = {**draft, "ai": {**draft["ai"], "wish": prompt[:4000]}}
        row = self._app.prompts.create("single", draft, idem=f"item-{ident}-{item['rev']}", item=ident,
                                       auto=bool(item["auto"]))
        with self._lock:
            now = self._items.get(ident)
            new = self._save(now, prompt_job=row["id"]) if now is not None and now["rev"] == item["rev"] else None
        if new is None:                         # stopped while the job was being created
            self._app.prompts.cancel(row["id"])
            raise ApiError(409, "wrong_state", "已停止撰寫")
        self._publish(new)
        self._wake.put(row["id"])               # it may already be finished
        return row["id"]

    def stop_writing(self, ws: Any) -> list[str]:
        """Cancels the prompt jobs of a workspace and dissolves its automatic batches."""
        if ws not in forms.WORKSPACES:
            raise bad_request("沒有這個工作區")
        with self._lock:
            rows = [copy.deepcopy(i) for i in self._ordered() if i["ws"] == ws and (i["state"] == "writing" or i["auto"])]
        stopped = []
        for item in rows:
            if item["state"] == "writing" and not item["prompt_job"]:
                self._change(item["id"], state="pending", auto="", auto_confirm=[])
                stopped.append(item["id"])
                continue
            if item["auto"]:
                self._change(item["id"], auto="", auto_confirm=[])
            if item["state"] != "writing":
                continue
            stopped.append(item["id"])
            if self._app.prompts is not None:
                try:
                    self._app.prompts.cancel(item["prompt_job"])
                except ApiError:
                    pass                        # finished or deleted meanwhile; the thread looks at it
                self._wake.put(item["prompt_job"])
        return stopped

    # -- sending

    def send(self, ids: Any, confirm: Any = None) -> dict:
        ids, confirm = self._ids(ids), self._codes(confirm)
        sent, failed = [], []
        for ident in ids:
            try:
                sent.append({"item": ident, "job": self._send_one(ident, confirm)})
            except ApiError as error:
                failed.append(self._failed(ident, error))
            except Exception:                   # the answer must still name the jobs that were sent
                self._app.log.exception("items: send failed")
                failed.append(self._failed(ident, ApiError(500, "internal", "送出時發生內部錯誤，詳細內容在記錄檔")))
        self._wake.put("")
        return {"sent": sent, "failed": failed}

    def _send_one(self, ident: str, confirm: list[str], batch: str = "") -> str:
        """Submits one item. The rev before the send is the idem key: a repeated send gives the same job."""
        if self._app.jobs is None:
            raise ApiError(503, "comfy_offline", "這個伺服器沒有任務佇列")
        item = self._claim(ident)
        try:
            if batch and item["auto"] != batch:
                raise ApiError(409, "wrong_state", "已不屬於這個自動批次")
            if item["state"] == "sent" and item["jobs"] and self._job_active(item["jobs"][-1]):
                raise ApiError(409, "wrong_state", "這張卡片已經送出，任務還沒結束")
            try:
                row = self._app.jobs.submit(item["draft"], confirm=confirm, idem=f"item-{ident}-{item['rev']}",
                                            title=item["title"], item=ident)
            except ApiError as error:
                if batch and self._offline(error):
                    raise                       # nothing is wrong with the item, the batch goes on later
                issues = error.details.get("issues")
                self._change(ident, issues=issues if isinstance(issues, list) else [], error=error.message,
                             auto="", auto_confirm=[])
                raise
            changes: dict[str, Any] = {}
            if item["draft"]["seed"]["mode"] in ("inc", "dec") and isinstance(row.get("seed_next"), int):
                changes["draft"] = {**item["draft"], "seed": {**item["draft"]["seed"], "value": row["seed_next"]}}
            self._change(ident, state="sent", jobs=[*(j for j in item["jobs"] if j != row["id"]), row["id"]], issues=[],
                         error="", auto="", auto_confirm=[], **changes)
            return row["id"]
        finally:
            self._release(ident)

    @staticmethod
    def _offline(error: ApiError) -> bool:
        issues = error.details.get("issues")
        return error.code == "comfy_offline" or any(i.get("code") == "comfy_offline" for i in issues or [])

    def _job_active(self, job_id: str) -> bool:
        try:
            return self._app.jobs.row(job_id)["state"] not in _JOB_DONE
        except ApiError:
            return False

    # -- thread

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="items", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.put("")
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        next_check = 0.0                        # at once: events may have been lost while the server was down
        while not self._stop.is_set():
            wait = max(0.05, float(self._app.tuning["monitor_idle_s"]))
            try:
                job = self._wake.get(timeout=wait)
            except queue.Empty:
                job = ""
            if self._stop.is_set():
                return
            try:
                if job:
                    self._finish(job)
                if time.monotonic() >= next_check:
                    next_check = time.monotonic() + max(wait, min(_RECHECK_S, wait * 6))
                    self._reconcile()
                self._batches()
            except Exception:
                self._app.log.exception("items: the thread goes on after an error")

    def _reconcile(self) -> None:
        with self._lock:
            writing = [(i["id"], i["prompt_job"]) for i in self._ordered()
                       if i["state"] == "writing" and i["id"] not in self._busy]
        for ident, job in writing:
            if self._stop.is_set():
                return
            if job:
                self._finish(job)
            elif self._app.prompts is not None:     # killed between saving `writing` and creating the job
                try:
                    self._start_prompt(ident)
                except ApiError as error:
                    self._give_up(ident, error.message)

    def _finish(self, job_id: str) -> None:
        """Takes the result of a prompt job into its item, if the job has ended."""
        with self._lock:
            item = next((copy.deepcopy(i) for i in self._items.values()
                         if i["prompt_job"] == job_id and i["state"] == "writing"), None)
        if item is None or self._app.prompts is None:
            return
        ident = item["id"]
        try:
            job = self._app.prompts.get(job_id)
        except ApiError as error:
            if error.status == 404:
                self._change(ident, state="fail", error="撰寫工作已經不存在，請重新撰寫", auto="", auto_confirm=[])
            return
        if job["state"] == "canceled":
            self._change(ident, state="pending", error="", auto="", auto_confirm=[])
        elif job["state"] == "error":
            error = job.get("error") or {}
            text = "：".join(t for t in (error.get("title"), error.get("advice")) if t) or "撰寫失敗"
            self._change(ident, state="fail", error=text, auto="", auto_confirm=[])
        elif job["state"] == "done":
            try:
                draft, _ = apply_patch(item["draft"], self._app.prompts.patch(job_id))
                draft = refresh_cards(self._app, forms.normalize(draft, item["ws"]))
            except ApiError as error:
                self._change(ident, state="fail", error=error.message, auto="", auto_confirm=[])
                return
            units = [u for u in job.get("units") or [] if u.get("state") != "skip"]
            errors = [f for u in units for f in u.get("errors") or []]
            warnings = [f for u in units for f in u.get("warnings") or []]
            bad = bool(errors) or any(u.get("state") == "fail" for u in units)
            state = "fail" if bad else "warn" if warnings else "ok"
            keep = {} if not bad else {"auto": "", "auto_confirm": []}
            self._change(ident, draft=draft, state=state, findings=errors + warnings, issues=[],
                         error="完整提示詞沒有通過檢查，請看說明後修改，或請 AI 重寫" if bad else "", **keep)

    def _batches(self) -> None:
        """Submits every automatic batch whose items are all written. Waits while ComfyUI is offline."""
        with self._lock:
            rows = [(i["auto"], i["id"], i["state"], list(i["auto_confirm"])) for i in self._ordered() if i["auto"]]
        for batch in dict.fromkeys(r[0] for r in rows):
            mine = [r for r in rows if r[0] == batch]
            if any(state == "writing" for _, _, state, _ in mine):
                continue
            for _, ident, state, confirm in mine:
                if self._stop.is_set():
                    return
                if state not in ("ok", "warn"):
                    self._change(ident, auto="", auto_confirm=[])
                    continue
                if self._app.comfy is not None and not self._app.comfy.online:
                    return
                try:
                    self._send_one(ident, confirm, batch)
                except ApiError as error:
                    self._app.log.info(f"items: automatic send refused ({error.code})")
                    if self._offline(error):    # ComfyUI went away before the monitor noticed it
                        return
                except Exception:               # one broken item must not hold up the others for ever
                    self._app.log.exception("items: automatic send failed")
                    self._change(ident, error="送出時發生內部錯誤，詳細內容在記錄檔", auto="", auto_confirm=[])

    # -- export

    def export(self, ws: str, fmt: str) -> tuple[bytes, str]:
        """(content, file extension) of all items of a workspace."""
        from .store import dumps

        if fmt not in ("json", "txt"):
            raise bad_request("fmt 只能是 json 或 txt")
        rows = self.list(ws)
        if fmt == "json":
            return dumps({"app": "H3 Storyboard Tela", "schema": 1, "items": rows}), "json"
        return "\n\n".join(_as_text(n, row) for n, row in enumerate(rows, 1)).encode("utf-8-sig", "replace"), "txt"


def _as_text(number: int, item: dict) -> str:
    form = item["draft"]["form"]
    lines = [f"===== {number}. {item['title'] or '未命名'} ====="]
    lines += [f"{forms.card_name(key)}：{card['name']}" for key, card in item["draft"]["cards"].items()]
    lines += ["", form["md"]["text"] or form["prompt"] or "（沒有提示詞）"]
    if form["neg"]:
        lines += ["", f"反向提示詞：{form['neg']}"]
    return "\n".join(lines)


def create(app: Any) -> Items:
    return Items(app)
