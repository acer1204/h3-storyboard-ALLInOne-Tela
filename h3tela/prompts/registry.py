"""Named sections of the FeiHou skills. The skill files are data: read as text, never executed.

skills/skillmap.json (ours) says where a section begins, which sections a call needs and which phrases are
replaced in memory. PROMPTING.md sections 3 and 4.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any

from .. import REPO
from ..errors import ApiError
from .budget import text_tokens

MAP_FILE = REPO / "skills" / "skillmap.json"
MAX_BYTES = 1 << 20
_TEXT = (".md", ".txt", ".yaml")
_DENY_DIRS = {"minimax-h3-official-skills", "h3-prompt-writing", "scripts", "templates"}
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEAD = re.compile(r"^(#{1,6}) ")


class SectionError(Exception):
    """A section that cannot be used; the text says why (Traditional Chinese)."""


def _lines(raw: bytes) -> list[str]:
    text = raw.decode("utf-8-sig", "replace")
    return re.split(r"\r\n|\r|\n", text)


def _fenced(lines: list[str]) -> list[bool]:
    """True for lines inside a code fence (the fence lines themselves count as inside)."""
    out, inside = [], False
    for line in lines:
        if _FENCE.match(line):
            out.append(True)
            inside = not inside
        else:
            out.append(inside)
    return out


def cut(lines: list[str], start: str, to: str = "") -> tuple[int, int]:
    """Line range [a, b) of a section. The start must match exactly one line."""
    fenced = _fenced(lines)
    head = _HEAD.match(start)
    hits = [i for i, line in enumerate(lines) if line.startswith(start) and not (head and fenced[i])]
    if not hits and not head:                       # an item of an indented list
        hits = [i for i, line in enumerate(lines) if line.lstrip().startswith(start)]
    if len(hits) != 1:
        raise SectionError("找不到段落" if not hits else "段落開頭出現不只一次")
    a = hits[0]
    if to:
        for b in range(a + 1, len(lines)):
            if lines[b].lstrip().startswith(to.lstrip()):
                return a, b
        raise SectionError("找不到段落的結尾")
    if head:
        level = len(head.group(1))
        for b in range(a + 1, len(lines)):
            other = _HEAD.match(lines[b])
            if other and not fenced[b] and len(other.group(1)) <= level:
                return a, b
        return a, len(lines)
    if start.startswith("【"):
        stop = lambda line: line.startswith("【") or bool(_FENCE.match(line))   # noqa: E731
    elif start.startswith("<a id="):
        stop = lambda line: line.startswith("<a id=")                            # noqa: E731
    else:
        stop = lambda line: not line.strip()                                     # noqa: E731
    for b in range(a + 1, len(lines)):
        if stop(lines[b]):
            return a, b
    return a, len(lines)


def _chinese_only(text: str) -> str:
    """The heading and the paragraph beginning with 中文 of an action example."""
    keep = [p for p in text.split("\n") if p.startswith(("## ", "中文"))]
    return "\n".join(keep)


class Registry:
    """Loads the map and all sections; everything a prompt job needs is in memory afterwards."""

    def __init__(self, cfg: Any, log: Any):
        self.cfg = cfg
        self.log = log
        self._lock = threading.RLock()
        self._stamp: tuple = ()
        self.map: dict[str, Any] = {}
        self._defs: dict[str, dict] = {}
        self._sections: dict[tuple[str, str], dict[str, Any]] = {}
        self._problems: dict[tuple[str, str], str] = {}
        self._skills: dict[str, dict[str, Any]] = {}
        self._dir: Path | None = None
        self.load()

    # -- loading

    def _values(self, item: dict) -> list[str]:
        value = str(item.get("values", ""))
        if value.startswith("use case"):
            return [f"{n:02d}" for n in range(1, 21)]
        return value.split()

    def load(self) -> None:
        """Reads everything again. A broken file or folder only locks the profiles that need it."""
        try:
            data = json.loads(MAP_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self.log.error(f"skillmap.json cannot be read: {type(error).__name__}")
            data = {}
        folder = self.cfg.skills_dir
        files: dict[str, list[str] | str] = {}
        sections: dict[tuple[str, str], dict] = {}
        problems: dict[tuple[str, str], str] = {}
        seen: dict[str, int] = {}
        for item in data.get("sections", []):
            rel = item["file"]
            if rel not in files:
                files[rel] = self._read(folder, rel, seen)
            content = files[rel]
            for value in self._values(item) if "values" in item else [""]:
                key = (item["id"], value)
                if isinstance(content, str):
                    problems[key] = content
                    continue
                try:
                    a, b = cut(content, item["from"].replace("{id}", value).replace("{nn}", value), item.get("to", ""))
                except SectionError as error:
                    problems[key] = str(error)
                    continue
                exact = "\n".join(content[a:b]).strip()
                text = "\n".join(line.rstrip() for line in content[a:b]).strip()
                if item["id"] == "dr.example":
                    text = _chinese_only(text)
                    if "\n" not in text:
                        problems[key] = "找不到中文範例"
                        continue
                digest = hashlib.sha256(exact.encode("utf-8")).hexdigest()
                check = item.get("check") or {}
                same = check.get("sha256", digest) == digest
                sections[key] = {"id": item["id"], "value": value, "file": rel, "first": a + 1, "last": b,
                                 "sha256": digest, "text": text, "changed": not same,
                                 "tokens": check.get("tokens") if same and check.get("tokens") else text_tokens(text)}
        skills = {s["id"]: self._skill(folder, s, data) for s in data.get("skills", [])}
        with self._lock:
            self.map, self._dir = data, folder
            self._defs = {s["id"]: s for s in data.get("sections", [])}
            self._sections, self._problems, self._skills = sections, problems, skills
            self._stamp = (str(folder), tuple(sorted(seen.items())), self._map_time())
        self._warn_patches()

    @staticmethod
    def _map_time() -> int:
        try:
            return MAP_FILE.stat().st_mtime_ns
        except OSError:
            return 0

    def refresh(self) -> None:
        """Loads again when the folder or a used file changed; called before each prompt job."""
        with self._lock:
            folder, seen, map_time = self._stamp or ("", (), 0)
        now = str(self.cfg.skills_dir)
        changed = now != folder or self._map_time() != map_time
        if not changed and self.cfg.skills_dir is not None:
            for rel, mtime in seen:
                try:
                    current = (self.cfg.skills_dir / rel).stat().st_mtime_ns
                except OSError:
                    current = 0
                if current != mtime:
                    changed = True
                    break
        if changed:
            self.load()

    @staticmethod
    def _read(folder: Path | None, rel: str, seen: dict[str, int]) -> list[str] | str:
        """Lines of a file, or the reason why it cannot be used."""
        if folder is None:
            return "找不到技能資料夾"
        path = folder / rel
        seen[rel] = 0
        try:
            real, root = path.resolve(strict=True), folder.resolve(strict=True)
            parts = {p.lower() for p in real.parts[len(root.parts):-1]}
            if not real.is_relative_to(root) or parts & _DENY_DIRS or real.suffix.lower() not in _TEXT:
                return "檔案不在允許的範圍"
            stat = real.stat()
            seen[rel] = stat.st_mtime_ns
            if stat.st_size > MAX_BYTES:
                return "檔案太大"
            return _lines(real.read_bytes())
        except OSError:
            return "找不到檔案"

    def _skill(self, folder: Path | None, info: dict, data: dict) -> dict[str, Any]:
        out = {"id": info["id"], "title": info["title"], "author": info["author"], "terms": info["terms"],
               "version": "", "found": False}
        lines = self._read(folder, info["id"] + "/SKILL.md", {})
        if isinstance(lines, str):
            return out
        out["found"] = True
        try:
            version = (folder / info["id"] / "VERSION").read_text(encoding="utf-8-sig").strip()[:40]  # type: ignore[operator]
        except (OSError, UnicodeDecodeError):
            version = ""
        front = "\n".join(lines[:60])
        match = re.search(r"^\s+version:\s*[\"']?([\w.\-]{1,30})", front, re.M)
        dated = re.search(r"版本\s*(\d{4}-\d{2}-\d{2})", front)
        digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:8]
        out["version"] = version or (match.group(1) if match else "") or f"{dated.group(1) + ' ' if dated else ''}{digest}"
        return out

    def _warn_patches(self) -> None:
        for patch in self.map.get("patches", []):
            found = self._sections.get((patch["section"], ""))
            if found and patch["find"] not in found["text"]:
                self.log.warn(f"skills: phrase to replace not found in {patch['section']}")

    # -- questions

    def _why(self, id: str, value: str = "") -> str:
        """"" = usable, else the reason."""
        key = (id, value)
        if key in self._sections:
            return ""
        reason = self._problems.get(key, "沒有這個段落")
        item = self._defs.get(id)
        skill = self._skills.get(item["file"].split("/")[0], {}) if item else {}
        if not skill.get("found"):
            return f"技能「{skill.get('title') or id}」不存在或讀不到"
        name = f"{id}（{value}）" if value else id
        return f"技能「{skill['title']}」版本 {skill['version']} 的內容已改變：{reason} {name}"

    def folder_error(self) -> str:
        if not self.map:
            return "程式的 skills/skillmap.json 讀不到，請重新下載本專案"
        if self._dir is None:
            return "設定的技能資料夾不存在。請修正設定 skills_dir，或清空它改用內建版本"
        if not any(s["found"] for s in self._skills.values()):
            return "技能資料夾裡沒有小肥猴的技能。請修正設定 skills_dir，或清空它改用內建版本"
        return ""

    def profile(self, id: str) -> dict[str, Any]:
        """The profile with its real status; ApiError when it does not exist."""
        for profile in self.map.get("profiles", []):
            if profile["id"] == id:
                out = dict(profile)
                if out["status"] == "ok":
                    call = self.map["calls"].get(out["call"], {})
                    reasons = [r for r in (self._why(s) for s in call.get("required", [])) if r]
                    if reasons:
                        out["status"], out["reason"] = "locked", reasons[0]
                return out
        raise ApiError(400, "bad_field", "沒有這種寫法", {"field": "ai.profile"})

    def usable(self, id: str) -> dict[str, Any]:
        """The profile, or ApiError skills_missing / profile_locked."""
        error = self.folder_error()
        if error:
            raise ApiError(422, "skills_missing", error)
        profile = self.profile(id)
        if profile["status"] != "ok":
            raise ApiError(422, "profile_locked", f"寫法「{profile['name']}」不能使用：{profile['reason']}", {"profile": id})
        return profile

    def version(self, skill: str) -> str:
        return self._skills.get(skill, {}).get("version", "")

    def info(self, id: str, value: str = "") -> dict[str, Any]:
        """{id, file, sha256, tokens} of a usable section."""
        section = self._sections[(id, value)]
        return {"id": f"{id}:{value}" if value else id, "file": section["file"],
                "sha256": section["sha256"], "tokens": section["tokens"]}

    def has(self, id: str, value: str = "") -> bool:
        return (id, value) in self._sections

    def text(self, id: str, value: str = "", *, lang: str = "zh", profile: str = "") -> str:
        """The section with our patches."""
        reason = self.folder_error() or self._why(id, value)
        if reason:
            raise ApiError(422, "profile_locked", reason, {"section": id})
        text = self._sections[(id, value)]["text"]
        for patch in self.map.get("patches", []):
            if patch["section"] != id or (patch["lang"] and lang == "en"):
                continue
            if patch.get("profile") and profile and patch["profile"] != profile:
                continue
            text = text.replace(patch["find"], patch["to"])
        return text.strip()

    def rules(self, wanted: list[tuple[str, str]], *, lang: str = "zh", profile: str = "") -> str:
        """Sections for a system message, each under its heading."""
        out = []
        for id, value in wanted:
            file = self._sections[(id, value)]["file"] if self.has(id, value) else ""
            head = file.split("/")[-1] or id
            out.append(f"=== RULES：{head} / {id}{'=' + value if value else ''} ===\n"
                       + self.text(id, value, lang=lang, profile=profile))
        return "\n\n".join(out)

    def select(self, profile: str, *, lean: bool = False, values: dict[str, str] | None = None,
               flags: tuple[str, ...] = (), extra: list[str] | None = None) -> tuple[list[tuple[str, str]], list[str]]:
        """Sections of a writer call in order, and the optional ones that are missing.

        flags: names of the optional lists of the call (whole, handheld, video, lines, action).
        """
        call = self.map["calls"][self.profile(profile)["call"]]
        ids: list[tuple[str, str]] = [(s, "") for s in call["lean" if lean else "full"]]
        required = set(call["required"])
        for flag in flags:
            ids += [(s, "") for s in call.get(flag, [])]
        ids += [(k, v) for k, v in (values or {}).items() if v]
        ids += [(s, "") for s in extra or []]
        out: list[tuple[str, str]] = []
        lost: list[str] = []
        for key in ids:
            if key in out:
                continue
            if self.has(*key):
                out.append(key)
            elif key[0] in required:
                self.text(*key)                 # raises with the reason
            else:
                lost.append(self._why(*key))
        return out, lost

    def overview(self) -> dict[str, Any]:
        """Answer of GET /api/skills."""
        error = self.folder_error()
        skills = []
        for info in self._skills.values():
            prefix = info["id"] + "/"
            problems, changed = [], False
            for id, item in self._defs.items():
                if not item["file"].startswith(prefix):
                    continue
                for value in self._values(item) if "values" in item else [""]:
                    section = self._sections.get((id, value))
                    if section is None:
                        problems.append(f"{id}{':' + value if value else ''}：{self._problems.get((id, value), '')}")
                    elif section["changed"]:
                        changed = True
            status = "missing" if not info["found"] else "broken" if problems else "changed" if changed else "ok"
            if status == "missing":
                problems = ["找不到這個技能的 SKILL.md"]
            elif changed:
                problems.append("內容和本版驗證過的不同，仍可使用")
            skills.append({k: info[k] for k in ("id", "title", "author", "terms", "version")}
                          | {"status": status, "problems": problems[:20]})
        profiles = []
        for item in self.map.get("profiles", []):
            profile = self.profile(item["id"])
            call = self.map["calls"].get(profile["call"], {})
            tokens = sum(self._sections[(s, "")]["tokens"] for s in call.get("full", []) if self.has(s))
            profiles.append({"id": profile["id"], "name": profile["name"], "skill": profile["skill"],
                             "modes": profile["modes"], "status": profile["status"], "reason": profile["reason"],
                             "tokens": tokens})
        unused: list[str] = []
        if self._dir is not None:
            try:
                unused = sorted(p.name for p in self._dir.iterdir() if p.is_dir() and p.name not in self._skills)[:50]
            except OSError:
                pass
        custom = self.cfg.skills_dir != REPO / "skills" / "feihou"
        return {"dir": "custom" if custom else "bundled", "ok": not error, "message": error,
                "skills": skills, "profiles": profiles, "unused": unused}

    def choices(self) -> dict[str, list[dict[str, str]]]:
        return {name: [{"id": c["id"], "name": c["name"], "hint": c["hint"]} for c in rows if not c.get("later")]
                for name, rows in self.map.get("choices", {}).items()}

    def example(self, style: str) -> str:
        """The id of an action example for a style, "" when there is none."""
        for id in self.map.get("examples", {}).get(style, []):
            if self.has("dr.example", id):
                return id
        return ""


def section(app: Any, id: str, value: str = "") -> str:
    """Patched text of a section; ApiError profile_locked when it is missing."""
    return app.prompts.registry.text(id, value)


def choices(app: Any) -> dict[str, list[dict[str, str]]]:
    """Answer of GET /api/films/choices."""
    return app.prompts.registry.choices()
