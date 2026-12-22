"""Lists, marks, deletes and restores the ended jobs. ARCHITECTURE.md sections 4.6 and 5.3."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .errors import ApiError
from .security import inside

ENDED = ("done", "reused", "error", "canceled")
LIMIT, MAX_LIMIT = 60, 200
HEAD_BYTES = 1 << 20
CLEAR_WORD = "清空歷史"


class History:
    """Reads the documents of `jobs`; has no state of its own."""

    def __init__(self, app: Any, jobs: Any):
        self.app = app
        self.jobs = jobs

    def list(self, query: dict[str, str]) -> dict:
        """Rows newest first, each with `versions` and `group`."""
        try:
            limit = min(MAX_LIMIT, max(1, int(query.get("limit") or LIMIT)))
        except ValueError:
            raise ApiError(400, "bad_field", "limit 必須是數字", {"field": "limit"}) from None
        extras = self.jobs.extras()
        every = [r for r in self.jobs.rows() if r["state"] in ENDED and r["id"] in extras]
        every.sort(key=lambda r: (r["created"], r["id"]), reverse=True)
        versions: dict[str, int] = {}
        for row in every:
            group = extras[row["id"]]["group"]
            versions[group] = versions.get(group, 0) + 1
        wanted = str(query.get("group") or "")
        words = str(query.get("q") or "").lower().split()
        rows, seen = [], set()
        for row in every:
            extra = extras[row["id"]]
            group = extra["group"]
            if wanted and group != wanted or not self._match(row, extra, query, words):
                continue
            if not wanted and group:
                if group in seen:
                    continue
                seen.add(group)
            rows.append({**row, "versions": versions[group] if group else 1, "group": group})
        rows = self._after(rows, str(query.get("before") or ""), every)
        return {"rows": rows[:limit], "more": len(rows) > limit}

    @staticmethod
    def _match(row: dict, extra: dict, query: dict[str, str], words: list[str]) -> bool:
        ws, state = query.get("ws"), query.get("state")
        if ws and row["ws"] not in ws.split(",") or state and row["state"] not in state.split(","):
            return False
        if query.get("fav") in ("1", "true") and not row["fav"]:
            return False
        stars = row["rating"]
        rating = str(query.get("rating") or "")             # "4", a range "4-5", or "none"
        if rating == "none":
            if stars:
                return False
        elif rating:
            low, _, high = rating.partition("-")
            if not (low.isdecimal() and (high or low).isdecimal()) or not int(low) <= stars <= int(high or low):
                return False
        if query.get("tag") and query["tag"] not in extra["tags"]:
            return False
        return all(w in extra["text"] or row["id"].startswith(w) for w in words)

    @staticmethod
    def _after(rows: list[dict], before: str, every: list[dict]) -> list[dict]:
        """`before` = id of the last row the page has, or its `created`."""
        if not before:
            return rows
        if before.isdecimal():
            return [r for r in rows if r["created"] < int(before)]
        last = next((r for r in every if r["id"] == before), None)
        if last is None:
            raise ApiError(400, "bad_field", "before 不正確", {"field": "before"})
        return [r for r in rows if (r["created"], r["id"]) < (last["created"], last["id"])]

    def patch(self, job_id: str, body: dict) -> dict:
        def bad(field: str, text: str) -> ApiError:
            return ApiError(400, "bad_field", text, {"field": field})

        changes: dict[str, Any] = {}
        for key, value in body.items():
            if key == "fav":
                if not isinstance(value, bool):
                    raise bad(key, "fav 必須是 true 或 false")
            elif key == "rating":
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 5:
                    raise bad(key, "評分必須是 1 到 5，0 代表沒有評分")
            elif key == "tags":
                if not isinstance(value, list) or len(value) > 20 or not all(isinstance(t, str) for t in value):
                    raise bad(key, "tags 必須是最多 20 個文字")
                value = list(dict.fromkeys(t.strip()[:40] for t in value if t.strip()))
            elif key in ("note", "title"):
                if not isinstance(value, str) or len(value) > (4000 if key == "note" else 200):
                    raise bad(key, "文字太長或格式不正確")
            else:
                raise bad(key, f"不認得的欄位 {key[:40]}")
            changes[key] = value
        if changes:
            with self.jobs.edit(job_id) as job:
                job.update(changes)
        return self.jobs.row(job_id)

    # -- delete and restore

    def delete(self, ids: Any, files: bool) -> list[str]:
        """One trash entry per job. Our own copies go along; files in ComfyUI's output only with `files`."""
        if not isinstance(ids, list) or not ids or len(ids) > 1000 or not all(isinstance(i, str) for i in ids):
            raise ApiError(400, "bad_field", "ids 必須是任務編號清單", {"field": "ids"})
        ids = list(dict.fromkeys(ids))
        for job_id in ids:
            row = self.jobs.row(job_id)
            if row["state"] not in ENDED or row["film_state"] in ("wait", "run"):
                raise ApiError(409, "wrong_state", "有任務還在進行，請先取消", {"id": job_id})
        return [self._delete(job_id, files) for job_id in ids]

    def _delete(self, job_id: str, files: bool) -> str:
        with self.jobs.leaving(job_id):
            return self._to_trash(job_id, files)

    def _to_trash(self, job_id: str, files: bool) -> str:
        job = self.jobs.snapshot(job_id)
        paths = self._own_files(job_id)
        if files:
            others = {p for i, e in self.jobs.extras().items() if i != job_id for p in e["paths"]}
            mine = self.jobs.extras().get(job_id, {}).get("paths", [])
            refs = [f for r in job["results"] for f in (r["video"], r["compare"], r["film"]) if f]
            refs += [job["film"]["file"]] if job["film"]["file"] else []
            for ref in refs:
                key = ref["path"].lower()
                if ref["src"] != "output" or key in {p.lower() for p in others} or key not in {p.lower() for p in mine}:
                    continue                            # a reused result belongs to the older job as well
                try:
                    paths.append(self.app.media.resolve(ref))
                except (ApiError, OSError):
                    pass
        title = job["title"] or job["draft"]["form"].get("prompt", "")[:60] or job_id[:8]
        if self.app.experience is not None:
            self.app.experience.remember(job)
        trash_id = self.app.trash.put("history", title, paths, {"job": job})
        self.jobs.drop([job_id])
        if any(p for p in paths if self.app.cfg.media_root and Path(self.app.cfg.media_root) in p.parents):
            self.app.bus.publish("media", {}, "media")
        return trash_id

    def _own_files(self, job_id: str) -> list[Path]:
        try:
            folder = inside(self.app.store.root, f"store/jobs/{job_id}")
            found = [p for p in folder.iterdir() if p.is_file() and not p.name.endswith(".part")]
        except (OSError, ApiError):
            return []
        film = self.jobs.snapshot(job_id)["film"]["file"]
        if film and film["src"] == "store" and not film["path"].startswith(f"jobs/{job_id}/"):
            try:
                found.append(self.app.media.resolve(film))
            except (ApiError, OSError):
                pass
        return found

    def restored(self, docs: dict) -> None:
        """Called by the trash after the files are back."""
        job = docs.get("job")
        if not isinstance(job, dict) or not isinstance(job.get("id"), str):
            raise ApiError(409, "wrong_state", "這個垃圾桶項目裡沒有任務紀錄")
        self.jobs.bring_back(job)

    def clear(self, confirm: Any) -> list[str]:
        if confirm != CLEAR_WORD:
            raise ApiError(400, "bad_field", f"請輸入「{CLEAR_WORD}」確認", {"field": "confirm"})
        out = []
        for row in self.jobs.rows():
            if row["state"] in ENDED and row["film_state"] not in ("wait", "run"):
                try:
                    out.append(self._delete(row["id"], False))
                except ApiError as error:
                    if error.code not in ("not_found", "wrong_state"):
                        raise
        return out

    # -- a dropped file

    def match(self, size: int, name: str, head: bytes) -> list[str]:
        """Jobs whose result or film is this file; same name first."""
        digest = hashlib.sha256(head[:HEAD_BYTES]).hexdigest()
        extras = self.jobs.extras()
        rows = {r["id"]: r for r in self.jobs.rows()}
        found = [i for i, e in extras.items() if [digest, size] in e["files"] and i in rows]
        plain = re.split(r"[\\/]", name)[-1].lower()
        return sorted(found, key=lambda i: (not any(p.rsplit("/", 1)[-1].lower() == plain for p in extras[i]["paths"]),
                                            rows[i]["state"] == "reused", -rows[i]["created"]))
