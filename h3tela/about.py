"""Version, credits and the release check. Sections 4.2, 5.3 (about) and decision 6 (vA.BB.CC)."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import NAME, VERSION

AUTHOR = "acer1204"
REPO_NAME = "acer1204/h3-storyboard-ALLInOne-Tela"
REPO_URL = f"https://github.com/{REPO_NAME}"
RELEASES_URL = f"https://api.github.com/repos/{REPO_NAME}/releases/latest"
SKILL_AUTHOR = "三層樓的小肥猴（FeiHou）"
SKILL_TERMS = "免費，僅限非商業使用；不屬於本專案的 MIT 授權"
CACHE_S = 600.0
RETRY_S = 60.0
FRESH_S = 20.0                                  # `fresh` cannot be used to flood GitHub
TIMEOUT_S = 8.0
_VERSION = re.compile(r"^\s*v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})\s*$", re.I)


def parse_version(text: Any) -> tuple[int, int, int] | None:
    """v1.00.10 -> (1, 0, 10); None for anything else."""
    match = _VERSION.match(text) if isinstance(text, str) else None
    return tuple(int(n) for n in match.groups()) if match else None     # type: ignore[return-value]


def newer(latest: str, current: str) -> bool:
    """Compares the parts as numbers, never as text."""
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


def _fetch() -> dict | None:
    """The newest release; None when nothing is published yet (404)."""
    request = urllib.request.Request(RELEASES_URL, headers={
        "User-Agent": "H3StoryboardTela", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer:
            data = json.loads(answer.read(1 << 20).decode("utf-8"))
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        raise
    if not isinstance(data, dict):
        raise ValueError("unexpected answer")
    return data


class About:
    def __init__(self, app: Any):
        self._app = app
        self._lock = threading.Lock()
        self._asking = threading.Lock()
        self._answer: dict | None = None
        self._time = 0.0
        self._ok = False

    def info(self, local: bool) -> dict:
        status = getattr(self._app.comfy, "status", None) or {}
        return {"name": NAME, "version": VERSION, "author": AUTHOR, "repo_url": REPO_URL, "license": "MIT",
                "plugin_version": str((status.get("plugin") or {}).get("version") or ""),
                "tela_version": str((status.get("tela") or {}).get("version") or ""),
                "skills": self._skills(), "local": local}

    def _skills(self) -> list[dict]:
        root: Path | None = self._app.cfg.skills_dir
        if root is None:
            return []
        rows = []
        try:
            folders = sorted(p for p in root.iterdir() if (p / "SKILL.md").is_file())
        except OSError:
            return []
        for folder in folders:
            rows.append({"id": folder.name, "title": folder.name, "version": _skill_version(folder),
                         "author": SKILL_AUTHOR, "terms": SKILL_TERMS})
        return rows

    def update(self, fresh: bool = False) -> dict:
        """The release check, cached 10 minutes. It never raises: no network is an ordinary answer."""
        with self._asking:                      # several pages share one request
            with self._lock:
                age = time.monotonic() - self._time
                keep = FRESH_S if fresh else CACHE_S if self._ok else RETRY_S
                if self._answer is not None and age < keep:
                    return dict(self._answer)
            answer, ok = self._ask()
            with self._lock:
                self._answer, self._ok, self._time = answer, ok, time.monotonic()
            return dict(answer)

    def _ask(self) -> tuple[dict, bool]:
        answer = {"current": VERSION, "latest": "", "newer": False, "url": REPO_URL + "/releases", "published": "", "note": ""}
        try:
            data = _fetch()
        except (OSError, ValueError, RecursionError):
            answer["note"] = "目前連不到 GitHub，請稍後再試"
            return answer, False
        if data is None:
            answer["note"] = "還沒有發佈過新版本"
            return answer, True
        latest = str(data.get("tag_name") or "")[:40]
        if parse_version(latest) is None:
            answer["note"] = "GitHub 上的版本號格式不符，請自行查看"
            return answer, True
        url = str(data.get("html_url") or "")
        if url.startswith(REPO_URL + "/"):
            answer["url"] = url[:300]
        answer.update(latest=latest, newer=newer(latest, VERSION), published=str(data.get("published_at") or "")[:40])
        answer["note"] = "有新版本" if answer["newer"] else "已是最新版本"
        return answer, True


def _skill_version(folder: Path) -> str:
    """File VERSION, else `version:` in the head of SKILL.md, else empty."""
    try:
        return (folder / "VERSION").read_text(encoding="utf-8").strip()[:40]
    except (OSError, ValueError):
        pass
    try:
        with open(folder / "SKILL.md", encoding="utf-8", errors="replace") as file:
            head = file.read(8000)
    except OSError:
        return ""
    parts = head.split("---", 2)
    match = re.search(r"^\s*version:\s*[\"']?([\w.\-]+)", parts[1], re.M) if len(parts) > 2 else None
    return match.group(1)[:40] if match else ""
