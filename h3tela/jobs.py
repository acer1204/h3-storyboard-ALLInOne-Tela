"""The render queue and the documents behind queue and history. ARCHITECTURE.md sections 4.6, 7.3 and 8.4.

`Jobs` owns the files `jobs/<id>.json` and the index; `chain.Runner` moves one job at a time forward.
Rows and extras in the index are replaced, never changed in place, so they may be read without copying.
"""
from __future__ import annotations

import collections
import contextlib
import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import statistics
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from . import VERSION, chain
from .chain import now_ms
from .errors import ApiError, bad_request, not_found
from .live import Live
from .security import inside
from .store import ensure_space

ENDED = ("done", "reused", "error", "canceled")
ACTIVE = ("preparing", "submitting", "running", "joining")
SHOWN_ENDED = 100
CACHED_DOCS = 32
INDEX_FORMAT = 2                                # another number: the rows are made again from the documents
INDEX_EVERY_S = 3.0
ORPHAN_MS = 10 * 60_000             # a prompt with our id found later than this was started by the user himself
MAX_SEED = 2 ** 32 - 1
SEARCH_TEXT = 8000
UUID4 = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
IDEM = re.compile(r"^[A-Za-z0-9-]{1,64}$")
CODE = re.compile(r"^[a-z0-9_]{1,40}$")


class Jobs:
    def __init__(self, app: Any):
        self.app = app
        self._lock = threading.RLock()
        self._file_lock = threading.Lock()              # one writer of index.json
        self._news = threading.Lock()                   # taken before _lock: the event sent last shows the newest state
        self._save_lock = threading.Lock()              # a second click must not copy the same result again
        self._leaving: set[str] = set()                 # jobs on their way into the trash
        self._rows: dict[str, dict] = {}                # JobRow without progress
        self._extra: dict[str, dict] = {}               # what search, groups and checks need besides the row
        self._docs: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self._order: list[str] = []
        self._progress: dict[str, dict] = {}
        self._due: dict[str, float] = {}                # job -> time of the last progress event
        self._dirty_progress: set[str] = set()
        self._estimate: dict[str, float] = {}           # job -> seconds the current run will take
        self._profile: dict | None = None
        self._index_dirty = False
        self._index_time = 0.0
        self.join_cancel: set[str] = set()              # ended jobs whose own join must stop
        self.live = Live(app, self._preview_ready)
        self.runner = chain.Runner(app, self)
        from .history import History

        self.history = History(app, self)
        self._load()

    # -- life

    def start(self) -> None:
        self.live.start()
        self.runner.start()
        if self.app.trash is not None:
            self.app.trash.on_restore("history", self.history.restored)

    def stop(self) -> None:
        self.runner.stop()
        self.live.stop()
        try:
            self.flush(force=True)
        except (OSError, ApiError):
            self.app.log.exception("jobs: writing the index failed")

    # -- loading and the index

    def _load(self) -> None:
        store = self.app.store
        index = store.read_json("jobs/index.json")
        index = index if isinstance(index, dict) else {}
        rows, extra = (index.get("rows"), index.get("extra")) if index.get("format") == INDEX_FORMAT else (None, None)
        rows = rows if isinstance(rows, dict) else {}
        extra = extra if isinstance(extra, dict) else {}
        ids = [i for i in store.ids("jobs") if UUID4.match(i)]
        for job_id in ids:
            row, more = rows.get(job_id), extra.get(job_id)
            if isinstance(row, dict) and isinstance(more, dict) and more.get("mt") == self._stamp(job_id) \
                    and row.get("state") in ENDED:
                self._rows[job_id], self._extra[job_id] = row, more
                continue
            try:
                doc = store.read_json(f"jobs/{job_id}.json")
                if not isinstance(doc, dict) or doc.get("id") != job_id:
                    continue
                self._register(doc)
                if doc["state"] not in ENDED:
                    self._docs[job_id] = doc
            except Exception:                           # one bad file must not hide the others
                self._rows.pop(job_id, None)
                self._extra.pop(job_id, None)
                self.app.log.exception(f"jobs: {job_id[:8]} cannot be read")
            self._index_dirty = True
        order = index.get("order")
        kept = [i for i in order if i in self._rows and self._rows[i]["state"] not in ENDED] \
            if isinstance(order, list) else []
        rest = [i for i, r in self._rows.items() if r["state"] not in ENDED and i not in kept]
        self._order = list(dict.fromkeys(kept)) + sorted(rest, key=lambda i: (self._rows[i]["created"], i))
        latest = max((r for r in self._rows.values() if r["started"]), key=lambda r: r["started"], default=None)
        if latest is not None:
            try:
                self._profile = (store.read_json(f"jobs/{latest['id']}.json") or {}).get("sent", {}).get("profile") or None
            except (OSError, AttributeError):
                self._profile = None

    def _stamp(self, job_id: str) -> list[int]:
        try:
            stat = os.stat(self.app.store.root / "jobs" / f"{job_id}.json")
        except OSError:
            return [0, 0]
        return [stat.st_mtime_ns, stat.st_size]

    def flush(self, force: bool = False) -> None:
        """Writes index.json when something changed. A lost write only costs reading some files at the next start."""
        with self._file_lock:
            with self._lock:
                due = force or time.monotonic() - self._index_time >= INDEX_EVERY_S
                if not self._index_dirty or not due:
                    return
                self._index_dirty = False
                self._index_time = time.monotonic()
                data = {"format": INDEX_FORMAT, "order": list(self._order), "rows": dict(self._rows),
                        "extra": dict(self._extra)}
            try:
                self.app.store.write_json("jobs/index.json", data)
            except BaseException:
                self._index_dirty = True
                raise

    # -- documents

    def _doc(self, job_id: str) -> dict:
        """The document itself; only with the lock held."""
        doc = self._docs.get(job_id)
        if doc is None:
            if not isinstance(job_id, str) or job_id not in self._rows:
                raise not_found("找不到這個任務")
            doc = self.app.store.read_json(f"jobs/{job_id}.json")
            if not isinstance(doc, dict):
                raise not_found("這個任務的紀錄檔已損壞或不在了")
            _renew(doc)
            self._docs[job_id] = doc
        self._docs.move_to_end(job_id)
        if len(self._docs) > CACHED_DOCS:
            for old in [i for i in self._docs if i != job_id and self._rows.get(i, {}).get("state") in ENDED]:
                if len(self._docs) <= CACHED_DOCS:
                    break
                del self._docs[old]
        return doc

    def snapshot(self, job_id: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._doc(job_id))

    @contextlib.contextmanager
    def edit(self, job_id: str, *, front: bool = False) -> Iterator[dict]:
        """Change a document: written to disk before anybody sees it, then published. An exception drops the change."""
        with self._lock:
            self._stays(job_id)
            doc = self._doc(job_id)
            before = list(self._order)
            try:
                yield doc
                doc["rev"] += 1
                doc["next"] = chain.next_block(doc)
                doc["final"] = _final(doc)
                self.app.store.write_json(f"jobs/{job_id}.json", doc)
            except BaseException:
                self._docs.pop(job_id, None)            # memory follows the disk
                raise
            self._register(doc)
            self._sort_in(job_id, doc["state"], front)
            moved = self._order != before
        self._announce(job_id)
        if moved:
            self._order_changed()

    def _announce(self, job_id: str) -> None:
        """Publishes the row as it is now. Two threads may change a job one right after the other."""
        with self._news:
            with self._lock:
                row = self._row(job_id) if job_id in self._rows else None
            if row is not None:
                self.app.bus.publish("job", row, job_id)

    def _sort_in(self, job_id: str, state: str, front: bool) -> None:
        if state in ENDED:
            if job_id in self._order:
                self._order.remove(job_id)
        elif front:
            if job_id in self._order:
                self._order.remove(job_id)
            busy = [i for i in self._order if self._rows[i]["state"] in ACTIVE]
            self._order.insert(self._order.index(busy[-1]) + 1 if busy else 0, job_id)
        elif job_id not in self._order:
            self._order.append(job_id)

    def _order_changed(self) -> None:
        with self._news:
            with self._lock:
                order = list(self._order)
            self.app.bus.publish("order", {"order": order}, "order")
        try:
            self.flush(force=True)
        except (OSError, ApiError):
            self.app.log.exception("jobs: writing the index failed")

    def _register(self, doc: dict) -> None:
        _renew(doc)
        self._rows[doc["id"]] = _make_row(doc)
        self._extra[doc["id"]] = {**_make_extra(doc), "mt": self._stamp(doc["id"])}
        self._index_dirty = True

    def _row(self, job_id: str) -> dict:
        """JobRow with progress; only with the lock held."""
        row = dict(self._rows[job_id])
        row["progress"] = self._progress_view(job_id) if row["state"] not in ENDED else None
        return row

    # -- interface for other services

    def get(self, job_id: str) -> dict:
        """Job + progress. `gone` of the results is looked up now."""
        with self._lock:
            job = copy.deepcopy(self._doc(job_id))
            job["progress"] = self._progress_view(job_id) if job["state"] not in ENDED else None
        for result in job["results"]:
            result["gone"] = not self._exists(result["video"])
        return job

    def _exists(self, ref: dict | None) -> bool:
        if not ref:
            return False
        if self.app.media is None:
            return True
        try:
            return self.app.media.resolve(ref).is_file()
        except (ApiError, OSError):
            return False

    def row(self, job_id: str) -> dict:
        with self._lock:
            if job_id not in self._rows:
                raise not_found("找不到這個任務")
            return self._row(job_id)

    def has(self, job_id: str) -> bool:
        return job_id in self._rows

    def rows(self) -> list[dict]:
        """All rows, in no order. Extras through `extras`."""
        with self._lock:
            return [self._row(i) for i in self._rows]

    def extras(self) -> dict[str, dict]:
        with self._lock:
            return dict(self._extra)

    def active(self) -> int:
        """Jobs that are waiting or running."""
        with self._lock:
            return len(self._order)

    def rendering(self) -> bool:
        """True while a prompt of ours may be inside ComfyUI."""
        with self._lock:
            return any(self._rows[i]["state"] in ("submitting", "running") for i in self._order)

    def uses(self, asset_id: str) -> list[str]:
        with self._lock:
            found = [i for i, e in self._extra.items() if asset_id in e["assets"]]
            return sorted(found, key=lambda i: self._rows[i]["created"], reverse=True)

    def active_uses(self, asset_id: str) -> bool:
        with self._lock:
            return any(asset_id in self._extra[i]["assets"] for i in self._order)

    def last_profile(self) -> dict | None:
        """What tela was started with for the last run that was sent."""
        with self._lock:
            return copy.deepcopy(self._profile)

    def remember_profile(self, profile: dict) -> None:
        with self._lock:
            self._profile = copy.deepcopy(profile)

    def same_hash(self, hash: str, skip: str = "") -> str:
        """Newest finished job whose graph was the same, "" = none."""
        if not hash:
            return ""
        with self._lock:
            found = [self._rows[i] for i, e in self._extra.items()
                     if e["hash"] == hash and i != skip and self._rows[i]["state"] == "done"]
        return max(found, key=lambda r: (r["ended"] or 0, r["created"]))["id"] if found else ""

    def uid_owner(self, uid: str, skip: str) -> str:
        """The job that first got the record with this uid."""
        if not uid:
            return ""
        with self._lock:
            found = [self._rows[i] for i, e in self._extra.items() if uid in e["uids"] and i != skip]
        return min(found, key=lambda r: r["created"])["id"] if found else ""

    def path_owner(self, rel: str) -> str:
        """Job id of a file in ComfyUI's output folder."""
        key = os.path.normcase(str(rel).replace("\\", "/")).replace("\\", "/")
        with self._lock:
            found = [self._rows[i] for i, e in self._extra.items() if key in e["paths"]]
        return min(found, key=lambda r: r["created"])["id"] if found else ""

    def pack_touched(self, job_id: str) -> bool:
        """Did another job run the same pack after this job's last run? They share the plugin's folder."""
        with self._lock:
            me = self._extra[job_id]
        if not me["pack"] or not me["last_run"]:
            return False
        if self.app.packs is not None and self.app.packs.user(me["pack"]) not in ("", job_id):
            return True                                 # also when that job is deleted
        with self._lock:
            return any(
                e["pack"] == me["pack"] and e["last_run"] > me["last_run"]
                for i, e in self._extra.items() if i != job_id)

    # -- submitting

    def submit(self, draft: dict, *, confirm: Any = (), idem: str = "", title: str = "", item: str = "") -> dict:
        """{id, state, seed, seed_next}. ApiError 422 preflight_failed or 409 needs_confirm with the issues."""
        return self.submit_new(draft, confirm=confirm, idem=idem, title=title, item=item)[0]

    def submit_new(self, draft: dict, *, confirm: Any = (), idem: str = "", title: str = "", item: str = "") -> tuple[dict, bool]:
        """(answer, created); created is False when this idem is known."""
        from . import forms, preflight

        app = self.app
        if idem and not (isinstance(idem, str) and IDEM.match(idem)):
            raise ApiError(400, "bad_field", "idem 只能是 1 到 64 個英數字或 -", {"field": "idem"})
        if not isinstance(confirm, (list, tuple, set)) or not all(isinstance(c, str) and CODE.match(c) for c in confirm):
            raise ApiError(400, "bad_field", "confirm 必須是代碼清單", {"field": "confirm"})
        known = self._by_idem(idem)
        if known:
            return known, False
        if app.stopping:
            raise ApiError(503, "stopping", "伺服器正在關閉")
        if not isinstance(draft, dict):
            raise ApiError(400, "bad_field", "缺少 draft", {"field": "draft"})
        draft = forms.normalize(draft)
        if draft["ws"] in ("story", "rfilm"):
            raise bad_request("長片要先寫成分鏡 md，再從分鏡頁送出")
        confirm = sorted(set(confirm))
        check = preflight.run(app, draft)
        blocking = [i for i in check["issues"] if i["level"] == "block"]
        if blocking:
            raise ApiError(422, "preflight_failed", blocking[0]["text"], {"issues": check["issues"]})
        open_ = [i for i in check["issues"] if i["level"] == "confirm" and i["code"] not in confirm]
        if open_:
            raise ApiError(409, "needs_confirm", open_[0]["text"], {"issues": check["issues"]})
        plan = chain.make_plan(app, draft)
        mode, value = draft["seed"]["mode"], min(MAX_SEED, max(0, int(draft["seed"]["value"])))
        seed = secrets.randbelow(MAX_SEED + 1) if mode == "random" else value
        after = {"inc": (seed + 1) % (MAX_SEED + 1), "dec": (seed - 1) % (MAX_SEED + 1)}.get(mode)
        stamp = draft.get("stamp") if isinstance(draft.get("stamp"), dict) else None
        job = {
            "id": str(uuid.uuid4()), "rev": 1, "idem": idem, "ws": draft["ws"], "kind": chain.kind_of(draft),
            "title": str(title or draft.get("title") or "")[:200], "state": "queued", "wait": "",
            "created": self._created(), "started": None, "ended": None, "draft": draft, "confirm": confirm,
            "seed": seed, "seed_next": after, "check": check,
            "sent": {"prompt": {}, "md_text": "", "loras": [], "triggers": "", "profile": {}, "hash": "", "pack": None},
            "runs": [], "resumed": 0, "results": [], "final": None, "next": None,
            "film": {"state": "none", "by": "", "file": None, "head": "", "bytes": 0, "task": "", "error": ""},
            "error": None, "reused_from": "", "cancel": False, "item": str(item or ""),
            "prompt": {k: str(stamp.get(k) or "") for k in ("job", "profile", "skill", "version")} if stamp else None,
            "in_queue": True, "fav": False, "rating": 0, "tags": [], "note": "",
            "app_version": VERSION, "plugin_version": self._plugin_version(), "loaded_model": False, "plan": plan}
        job["next"] = chain.next_block(job)
        with self._lock:
            known = self._by_idem(idem)                 # the same click twice, while the check was running
            if known:
                return known, False
            app.store.write_json(f"jobs/{job['id']}.json", job)
            self._docs[job["id"]] = job
            self._register(job)
            self._order.append(job["id"])
        self._announce(job["id"])
        self._order_changed()
        self.runner.wake()
        if app.comfy is not None and hasattr(app.comfy, "wake"):
            app.comfy.wake()
        return self._answer(job), True

    @staticmethod
    def _answer(job: dict) -> dict:
        return {"id": job["id"], "state": job["state"], "seed": job["seed"], "seed_next": job.get("seed_next")}

    def _by_idem(self, idem: str) -> dict | None:
        if not idem:
            return None
        with self._lock:
            found = next((i for i, e in self._extra.items() if e["idem"] == idem), None)
            return self._answer(self._doc(found)) if found else None

    def _created(self) -> int:
        """Now, but later than every job before, so that a batch keeps its order."""
        with self._lock:
            return max(now_ms(), max((r["created"] for r in self._rows.values()), default=0) + 1)

    def _plugin_version(self) -> str:
        status = self.app.comfy.status if self.app.comfy is not None else None
        return str(((status or {}).get("plugin") or {}).get("version") or "")

    def rerun(self, job_id: str, seed: str, confirm: Any, idem: str = "") -> tuple[dict, bool]:
        """The same settings again, with a new seed or exactly the old one."""
        if seed not in ("new", "same"):
            raise ApiError(400, "bad_field", "seed 只能是 new 或 same", {"field": "seed"})
        job = self.snapshot(job_id)
        draft = job["draft"]
        draft["seed"] = {"mode": "fixed" if seed == "same" else "random", "value": job["seed"]}
        answer, created = self.submit_new(draft, confirm=confirm, idem=idem, title=job["title"])
        return {**answer, "warnings": self._lora_warnings(job)}, created

    def _lora_warnings(self, job: dict) -> list[str]:
        if not job["sent"]["prompt"]:
            return []
        try:
            from . import loras

            rows, _ = loras.expand(self.app, job["draft"])
        except (ImportError, ApiError):
            return []
        now = {r["lora"]: r["strength"] for r in rows if r.get("from") != "preset"}
        if now == {r["lora"]: r["strength"] for r in job["sent"]["loras"]}:
            return []
        return ["LoRA 配方或必載設定已經改過，這次用的 LoRA 和原本的任務不同"]

    # -- queue commands

    def cancel(self, job_id: str) -> dict:
        with self._lock:
            row = self._rows.get(job_id)
            if row is None:
                raise not_found("找不到這個任務")
            state = row["state"]
            if state in ENDED:
                if row["film_state"] in ("wait", "run"):
                    self.join_cancel.add(job_id)
                return {"state": state, "cancel": False}
        with self.edit(job_id) as job:
            if job["state"] == "queued":
                _end(job, "canceled")
            elif job["state"] not in ENDED:
                job["cancel"] = True
            answer = {"state": job["state"], "cancel": job["cancel"]}
        self.runner.wake()
        return answer

    def cancel_all(self) -> list[str]:
        """Waiting jobs first, so that none of them starts in between."""
        with self._lock:
            ids = sorted(self._order, key=lambda i: self._rows[i]["state"] != "queued")
        done = []
        for job_id in ids:
            try:
                self.cancel(job_id)
                done.append(job_id)
            except ApiError as error:
                if error.status != 404:
                    raise
        return done

    def move(self, job_id: str, before: str | None) -> list[str]:
        with self._lock:
            for each in (job_id, before):
                if each is not None and each not in self._rows:
                    raise not_found("找不到這個任務")
            if self._rows[job_id]["state"] != "queued":
                raise ApiError(409, "wrong_state", "只能移動還在等待的任務")
            if before is not None and before != job_id and self._rows[before]["state"] in ENDED:
                raise ApiError(409, "wrong_state", "目標任務已經結束")
            old = list(self._order)
            if before != job_id:
                self._order.remove(job_id)
                place = self._order.index(before) if before is not None else len(self._order)
                busy = [n for n, i in enumerate(self._order) if self._rows[i]["state"] in ACTIVE]
                self._order.insert(max(place, busy[-1] + 1 if busy else 0), job_id)
            order = list(self._order)
            if order != old:
                self._index_dirty = True
        if order != old:
            self._order_changed()
            self.runner.wake()
        return order

    def resume(self, job_id: str) -> dict:
        """Goes on with a film at its first block without a result."""
        def check(job: dict) -> None:
            if job["state"] not in ("error", "canceled"):
                raise ApiError(409, "wrong_state", "只有失敗或已取消的任務可以續跑")
            if not chain.is_film(job):
                raise ApiError(409, "wrong_state", "這個任務沒有可以續跑的分鏡，請用「再來一次」")

        check(self.snapshot(job_id))
        if self.app.comfy is not None and self.app.comfy.online:
            try:
                self.runner.discover(job_id)            # blocks may have finished after we lost sight of them
            except ApiError as error:
                self.app.log.warn(f"jobs: looking for old runs failed: {error.code}")
        job = self.snapshot(job_id)
        warnings = chain.md_warnings(job, self.app.cfg.input_root)
        left, open_ = chain.next_block(job), any(r["state"] in chain.OPEN for r in job["runs"])
        if left is not None and not open_ and job["kind"] == "pack" and self.pack_touched(job_id):
            shot = job["plan"]["blocks"][left - 1]
            if (job["draft"]["pack"].get("transitions") or {}).get(shot["id"]) != "硬切" and left > 1:
                warnings.append(f"另一個任務用過這個製作包，第 {left} 鏡不接續上一鏡，改為硬切")
        with self.edit(job_id, front=True) as job:
            check(job)
            attach = open_ or chain.next_block(job) is None     # it still runs, or only the join is missing
            job.update(state="running" if attach else "queued", wait="", cancel=False, error=None, ended=None,
                       in_queue=True, resumed=job["resumed"] + 1)
            state = job["state"]
        self.runner.wake()
        return {"state": state, "warnings": [] if attach else warnings}

    def join(self, job_id: str, sound: str) -> dict:
        """Our own join of the finished blocks of an ended job."""
        if not (sound in ("keep", "source") or re.fullmatch(r"card:audio:[1-3]", str(sound))):
            raise ApiError(400, "bad_field", "sound 不正確", {"field": "sound"})
        self._stays(job_id)
        job = self.snapshot(job_id)
        if not chain.is_film(job):
            raise ApiError(409, "wrong_state", "只有逐塊生成的分鏡或製作包可以合併")
        if job["state"] not in ENDED:
            raise ApiError(409, "wrong_state", "任務結束後才能合併")
        return self.runner.start_join(job_id, sound)

    def hide(self, job_id: str) -> None:
        with self._lock:
            row = self._rows.get(job_id)
            if row is None:
                raise not_found("找不到這個任務")
            if row["state"] not in ENDED:
                raise ApiError(409, "wrong_state", "任務還在進行，請先取消")
        with self.edit(job_id) as job:
            if job["state"] not in ENDED:
                raise ApiError(409, "wrong_state", "任務還在進行，請先取消")
            job["in_queue"] = False

    def clear(self) -> list[str]:
        with self._lock:
            ids = [i for i, r in self._rows.items() if r["in_queue"] and r["state"] in ENDED]
        for job_id in ids:
            try:
                self.hide(job_id)
            except ApiError as error:
                if error.code not in ("wrong_state", "not_found"):
                    raise
        return ids

    def queue_view(self) -> dict:
        with self._lock:
            ended = sorted((r for r in self._rows.values() if r["in_queue"] and r["state"] in ENDED),
                           key=lambda r: (r["ended"] or 0, r["created"]), reverse=True)[:SHOWN_ENDED]
            rows = [self._row(i) for i in self._order] + [self._row(r["id"]) for r in ended]
            order = list(self._order)
        status = self.app.comfy.status if self.app.comfy is not None else None
        return {"rows": rows, "order": order, "foreign": int(((status or {}).get("comfy") or {}).get("foreign") or 0)}

    # -- an unsaved result

    def save(self, job_id: str, uid: str) -> dict:
        """Copies a result that exists only in our store into ComfyUI's output folder (F067)."""
        with self._save_lock:
            self._stays(job_id)
            return self._save(job_id, uid)

    def _save(self, job_id: str, uid: str) -> dict:
        job = self.snapshot(job_id)
        result = next((r for r in job["results"] if r["uid"] == uid), None)
        if result is None:
            raise not_found("找不到這個結果")
        if result["video"]["src"] == "output":
            return result["video"]
        root = self.app.cfg.media_root
        if root is None:
            raise ApiError(409, "wrong_state", "不知道 ComfyUI 的 output 資料夾在哪裡，請到設定填寫 media_root")
        source = self.app.media.resolve(result["video"])
        if not source.is_file():
            raise ApiError(404, "file_gone", "這個結果的檔案已經不在了")
        example = str(((job["check"] or {}).get("output") or {}).get("example") or "").replace("\\", "/")
        prefix = re.sub(r"(?:_\d{5}_)?\.mp4$", "", example, flags=re.I) or "EasyH3_TelaStudio/video"
        folder = inside(Path(root), prefix).parent
        name = prefix.rsplit("/", 1)[-1]
        ensure_space(self.app, folder, source.stat().st_size)
        folder.mkdir(parents=True, exist_ok=True)
        part = folder / f"{name}.{secrets.token_hex(4)}.part"
        try:
            shutil.copyfile(source, part)
            target = _next_name(folder, name)
            while True:
                try:
                    os.rename(part, target)             # on Windows this never replaces a file
                    break
                except FileExistsError:
                    target = _next_name(folder, name)
        finally:
            part.unlink(missing_ok=True)
        ref = {"src": "output", "path": target.relative_to(root).as_posix()}
        with self.edit(job_id) as doc:
            for each in doc["results"]:
                if each["uid"] == uid:
                    each["video"], each["saved"], each["gone"] = ref, True, False
                    changed = copy.deepcopy(each)
        self.app.bus.publish("result", {"id": job_id, "result": changed}, uid)
        self.app.bus.publish("media", {}, "media")
        return ref

    def link_store(self, job_id: str, ref: dict) -> dict | None:
        """The same store file below the folder of another job, so each history entry owns its files."""
        try:
            source = inside(self.app.store.root / "store", ref["path"])
            target = self.app.store.path("store", "jobs", job_id, source.name)
            if not target.exists():
                try:
                    os.link(source, target)
                except OSError:
                    shutil.copyfile(source, target)
        except (OSError, ApiError):
            return None
        return {"src": "store", "path": f"jobs/{job_id}/{source.name}"}

    # -- steps of the runner

    def active_job(self) -> str:
        with self._lock:
            return next((i for i in self._order if self._rows[i]["state"] in ACTIVE), "")

    def head(self) -> str:
        with self._lock:
            return next((i for i in self._order if self._rows[i]["state"] == "queued"), "")

    def unfinished(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._order

    def open_joins(self) -> list[str]:
        with self._lock:
            return [i for i, r in self._rows.items() if r["film_state"] in ("wait", "run") and r["state"] in ENDED]

    def cancel_wanted(self, job_id: str) -> bool:
        with self._lock:
            row = self._rows.get(job_id)
            return row is None or bool(row["cancel"])

    def orphan(self, workflow_id: str) -> str:
        """What to do with a prompt in ComfyUI that carries the id of an ended job of ours."""
        with self._lock:
            row = self._rows.get(workflow_id)
            if row is None or row["state"] not in ENDED or now_ms() - (row["ended"] or 0) > ORPHAN_MS:
                return ""
            return {"canceled": "cancel", "error": "attach"}.get(row["state"], "")

    def reattach(self, job_id: str) -> None:
        self.app.log.info(f"jobs: {job_id[:8]} still runs in ComfyUI, following it again")
        with self.edit(job_id, front=True) as job:
            if job["state"] == "error":
                job.update(state="running", error=None, ended=None, wait="", cancel=False)

    def begin(self, job_id: str) -> bool:
        """queued -> preparing; False when a cancel or a move was faster."""
        with self._lock:
            row = self._rows.get(job_id)
            if row is None or row["state"] != "queued":
                return False
        with self.edit(job_id) as job:
            if job["state"] == "queued":
                job.update(state="preparing", wait="", started=job["started"] or now_ms())
            return job["state"] == "preparing"

    def back_to_queue(self, job_id: str, wait: str) -> None:
        with self.edit(job_id) as job:
            if job["cancel"]:
                _end(job, "canceled")
            elif job["state"] not in ENDED:
                job.update(state="queued", wait=wait)
        self._forget_progress(job_id)

    def set_state(self, job_id: str, state: str) -> None:
        with self.edit(job_id) as job:
            job["state"], job["wait"] = state, ""

    def set_wait(self, job_id: str, wait: str) -> None:
        with self._lock:
            row = self._rows.get(job_id)
            if row is None or row["wait"] == wait or row["state"] in ENDED:
                return
        with self.edit(job_id) as job:
            if job["state"] not in ENDED:
                job["wait"] = wait

    def close(self, job_id: str, state: str, error: dict | None = None) -> None:
        with self.edit(job_id) as job:
            if job["state"] in ENDED:
                return
            _end(job, state, error)
        self._forget_progress(job_id)
        self.live.clear()

    # -- progress, in memory only

    def progress(self, job_id: str, *, new: bool = False, **changes: Any) -> None:
        """Notes a step; the event follows with `publish_progress`."""
        with self._lock:
            if new or job_id not in self._progress:
                self._progress[job_id] = {
                    "block": None, "state": "waiting", "label": "", "detail": "", "sub": None, "overall": 0.0, "step": 0,
                    "steps": 0, "since": now_ms(), "eta_s": None,
                    "preview": {"tick": 0, "state": "none", "kind": "", "step": 0, "steps": 0}, "white": None}
                self._estimate.pop(job_id, None)
                if changes.get("state") == "prepare":
                    guess = self._guess(job_id, changes.get("block"))
                    if guess:
                        self._estimate[job_id] = guess
            self._progress[job_id].update(changes)
            self._dirty_progress.add(job_id)

    def progress_state(self, job_id: str) -> str:
        with self._lock:
            return (self._progress.get(job_id) or {}).get("state", "")

    def preview_state(self, job_id: str, state: str, only_if: str) -> None:
        with self._lock:
            progress = self._progress.get(job_id)
            if progress and progress["preview"]["state"] == only_if and state != only_if:
                progress["preview"] = {**progress["preview"], "state": state}
                self._dirty_progress.add(job_id)

    def _preview_ready(self, job_id: str, tick: int, info: dict) -> None:
        """In thread `live`: a new picture can be fetched."""
        with self._lock:
            if job_id not in self._progress:
                return
            self._progress[job_id]["preview"] = {"tick": tick, "state": "live", **info}
            self._dirty_progress.add(job_id)
        self.publish_progress(job_id)

    def preview(self, job_id: str) -> tuple[int, bytes] | None:
        """(tick, mp4) of the running job."""
        return self.live.get(job_id) if self.unfinished(job_id) else None

    def progress_due(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._dirty_progress

    def publish_progress(self, job_id: str, force: bool = False) -> None:
        """At most two events per second and job."""
        with self._lock:
            now = time.monotonic()
            if job_id not in self._dirty_progress or job_id not in self._progress \
                    or (not force and now - self._due.get(job_id, -1.0) < 0.5):
                return
            self._dirty_progress.discard(job_id)
            self._due[job_id] = now
            view = self._progress_view(job_id)
        self.app.bus.publish("progress", {"id": job_id, "progress": view}, job_id)

    def _progress_view(self, job_id: str) -> dict | None:
        progress = self._progress.get(job_id)
        if progress is None:
            return None
        view = {**progress, "preview": dict(progress["preview"])}
        guess = self._estimate.get(job_id)
        if guess and view["state"] not in ("loading", "joining", "waiting"):
            view["eta_s"] = max(0, round(guess - (now_ms() - view["since"]) / 1000))
        return view

    def _forget_progress(self, job_id: str) -> None:
        with self._lock:
            for table in (self._progress, self._estimate, self._due):
                table.pop(job_id, None)
            self._dirty_progress.discard(job_id)

    def _guess(self, job_id: str, block: Any) -> float | None:
        """Median of the last four comparable jobs, scaled by frames and picture size (F147)."""
        job, me = self._docs.get(job_id), self._extra.get(job_id)
        if job is None or me is None:
            return None
        numbers = (job["check"] or {}).get("numbers") or {}
        frames = numbers.get("frames") or 0
        if isinstance(block, int):
            film = (job["check"] or {}).get("film") or {}
            frames = next((b.get("frames") or 0 for b in film.get("blocks") or [] if b.get("n") == block), frames)
        units = frames * (numbers.get("w") or 0) * (numbers.get("h") or 0)
        if units <= 0:
            return None
        same = [(self._rows[i]["ended"] or 0, e["cost"]) for i, e in self._extra.items() if e["cost"] and e["like"] == me["like"]]
        newest = [cost for _, cost in sorted(same, reverse=True)[:4]]
        return statistics.median(newest) * units if newest else None

    # -- for history.py

    @contextlib.contextmanager
    def leaving(self, job_id: str) -> Iterator[None]:
        """Held while an ended job goes into the trash: its files move first, so nobody may start or change it."""
        with self._lock:
            self._stays(job_id)
            row = self._rows.get(job_id)
            if row is None:
                raise not_found("找不到這個任務")
            if row["state"] not in ENDED or row["film_state"] in ("wait", "run"):
                raise ApiError(409, "wrong_state", "有任務還在進行，請先取消", {"id": job_id})
            self._leaving.add(job_id)
        try:
            yield
        finally:
            with self._lock:
                self._leaving.discard(job_id)

    def _stays(self, job_id: str) -> None:
        if job_id in self._leaving:
            raise ApiError(409, "wrong_state", "這個任務正在刪除", {"id": job_id})

    def drop(self, ids: list[str]) -> None:
        """Forgets ended jobs whose documents are in the trash now."""
        with self._lock:
            for job_id in ids:
                if job_id in self._order:
                    raise ApiError(409, "wrong_state", "任務還在進行，請先取消")
            for job_id in ids:
                self.app.store.remove(f"jobs/{job_id}.json")
                for table in (self._rows, self._extra, self._docs):
                    table.pop(job_id, None)
            self._index_dirty = True
        for job_id in ids:
            with self._news:
                self.app.bus.publish("job_gone", {"id": job_id}, job_id)

    def bring_back(self, doc: dict) -> None:
        with self._lock:
            if doc["id"] in self._rows:
                return
            if doc["state"] not in ENDED:
                _end(doc, "canceled")
            self.app.store.write_json(f"jobs/{doc['id']}.json", doc)
            self._register(doc)
        self._announce(doc["id"])


# ---------------------------------------------------------------- pure helpers

def _end(job: dict, state: str, error: dict | None = None) -> None:
    if job.pop("cached", False) and state == "done":
        state = "reused"
    job.update(state=state, wait="", cancel=False, ended=now_ms(), error=error if state == "error" else None)
    for run in job["runs"]:
        if run["state"] in chain.OPEN:
            run["state"], run["ended"] = ("error" if state == "error" else "canceled"), now_ms()


def _final(job: dict) -> dict | None:
    if job["film"]["file"]:
        return job["film"]["file"]
    if not job["results"]:
        return None
    if chain.is_film(job):
        results = chain.film_results(job)
        return results[-1]["video"] if results else job["results"][-1]["video"]
    return job["results"][-1]["video"]


def _main_card(draft: dict) -> dict | None:
    cards = draft.get("cards") or {}
    mode = (draft.get("form") or {}).get("mode")
    first = ["image:1", "video:1"] if mode in ("fl", "t2v") else ["video:1", "image:1"]
    if mode == "t2v":
        return None
    return next((cards[k] for k in [*first, *sorted(cards)] if k in cards), None)


def _renew(job: dict) -> None:
    """Documents of the first build hold "", "up" or "down" as rating."""
    if type(job.get("rating")) is not int:
        job["rating"] = 0


def _make_row(job: dict) -> dict:
    results = chain.film_results(job) if chain.is_film(job) else job["results"][-1:]
    numbers = (job["check"] or {}).get("numbers") or {}
    if results:
        frames, size = sum(r["frames"] for r in results), results[0]["size"]
        seconds = round(sum(r["seconds"] for r in results), 2)
    else:
        frames, seconds, size = numbers.get("frames") or 0, numbers.get("seconds") or 0, numbers.get("size") or ""
    card = _main_card(job["draft"])
    error = job["error"]
    return {
        **{k: job[k] for k in ("id", "rev", "ws", "kind", "title", "state", "wait", "created", "started", "ended", "seed")},
        "seconds": seconds, "frames": frames, "size": size, "blocks": len(job["plan"]["picks"]),
        "picks": list(job["plan"]["picks"]), "done_blocks": chain.done_blocks(job), "md_key": job["plan"]["md_key"],
        "next": job["next"], "final": job["final"], "thumb": job["final"] or (card["file"] if card else None),
        "error": {k: error.get(k) for k in ("code", "title", "block")} if error else None,
        "film_state": job["film"]["state"], "cancel": job["cancel"], "resumed": job["resumed"], "fav": job["fav"],
        "rating": job["rating"], "in_queue": job["in_queue"], "item": job["item"], "progress": None}


def _make_extra(job: dict) -> dict:
    draft, form = job["draft"], job["draft"]["form"]
    card = _main_card(draft)
    source = job["plan"]["md_key"] or (draft["pack"]["id"] if job["kind"] == "pack" else "")
    if not source and card:
        source = json.dumps([card["file"].get("src"), card["file"].get("path")])
    refs = [f for r in job["results"] for f in (r["video"], r["compare"], r["film"]) if f] + [job["film"]["file"] or {}]
    text = "\n".join(str(t) for t in (job["title"], job["seed"], job["note"], " ".join(job["tags"]), form.get("prompt"),
                                      (form.get("md") or {}).get("name"), (form.get("md") or {}).get("text")) if t)
    effective = (job["check"] or {}).get("effective") or {}
    numbers = (job["check"] or {}).get("numbers") or {}
    up = form.get("up") or {}
    like = [effective.get("mode"), effective.get("preset"), numbers.get("steps"), form.get("sampler"), numbers.get("windowed"),
            effective.get("face"), up.get("mode"), up.get("pixel") or up.get("file"), up.get("scale")]
    return {
        "hash": job["sent"]["hash"], "idem": job["idem"], "text": text[:SEARCH_TEXT].lower(), "tags": list(job["tags"]),
        "group": hashlib.sha256(f"{job['ws']}\n{source}".encode()).hexdigest()[:16] if source else "",
        "assets": sorted({c["file"]["path"].split(".")[0] for c in (draft.get("cards") or {}).values()
                          if (c.get("file") or {}).get("src") == "asset"}),
        "files": [[r["head"], r["bytes"]] for r in job["results"] if r["head"]]
        + ([[job["film"]["head"], job["film"]["bytes"]]] if job["film"]["head"] else []),
        "paths": sorted({os.path.normcase(f["path"]).replace("\\", "/") for f in refs if f.get("src") == "output"}),
        "uids": [r["uid"] for r in job["results"]], "pack": draft["pack"]["id"] if job["kind"] == "pack" else "",
        "last_run": max((r["created"] for r in job["runs"]), default=0), "like": json.dumps(like), "cost": _cost(job)}


def _cost(job: dict) -> float:
    """Seconds per pixel and frame, 0 = not usable as a measure."""
    if job["loaded_model"] or job["state"] not in ("done", "error", "canceled"):
        return 0.0
    runs = {r["prompt_id"]: r for r in job["runs"] if r["state"] == "done" and r["ended"]}
    seconds = units = 0.0
    for result in job["results"]:
        run = runs.get(result.get("prompt_id", ""))
        w, h = chain.size_of(result["size"])
        if run is None or result["preset"] == chain.PASSTHROUGH or not w * h * result["frames"]:
            continue
        seconds += (run["ended"] - run["created"]) / 1000
        units += w * h * result["frames"]
    return seconds / units if units else 0.0


def _next_name(folder: Path, name: str) -> Path:
    """`<name>_00001_.mp4` as ComfyUI counts."""
    pattern = re.compile(re.escape(name) + r"_(\d+)_\.\w+$", re.I)
    used = [int(m[1]) for e in os.scandir(folder) if (m := pattern.match(e.name))]
    return folder / f"{name}_{max(used, default=0) + 1:05}_.mp4"


def create(app: Any) -> Jobs:
    return Jobs(app)
