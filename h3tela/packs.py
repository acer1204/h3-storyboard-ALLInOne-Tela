"""Production packs: our list, reading the shot list out of the HTML, and preparing a run (architecture 8.7).

A pack is a ZIP in data/packs/ or a folder below `pack_roots`. Its HTML and its scripts are never trusted: the
server only parses JSON data blocks; anything else is rendered in a sandboxed frame of the browser and the shots
that come back are checked field by field. The plugin checks the shots once more before every run.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import posixpath
import re
import secrets
import stat
import threading
import time
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterable

from . import ff
from .errors import ApiError, not_found
from .security import inside, is_reparse
from .store import ensure_space, remove_tree, retry

ROUTE = "/api/feihou_easy_h3/production_pack/"
HEADERS = {"X-FeiHou-Pack": "1"}
MAX_FILES = 5000
MAX_BYTES = 4 * 1024 ** 3
MAX_HTML = 16 * 1024 ** 2
MAX_SHOTS = 1000
MAX_PROMPT = 100_000
SECONDS = (0.2, 30.0)
ZERO_RANGE = "00:00:000–00:00:000"
RATIOS = ("16:9", "9:16", "1:1", "2:3", "3:2", "4:3", "3:4", "21:9")
FRAME_PAIRS = ("0+0", "0+5", "5+0", "5+5", "22+0", "22+5", "22+22", "39+0", "39+5", "39+22", "39+39")
THUMB_WIDTHS = (160, 320, 640)
# what the plugin reads in a pack; m4v is not among it
KINDS = {"image": {"png", "jpg", "jpeg", "webp", "bmp"}, "video": {"mp4", "mov", "webm", "mkv", "avi"},
         "audio": {"mp3", "wav", "flac", "ogg", "m4a", "aac"}}
HTML_EXT = {"html", "htm"}
_JOIN = {"接续": {"continue", "continuation", "continuous", "seamless", "接续", "续接", "连续", "无缝", "接續"},
         "硬切": {"cut", "hard_cut", "hardcut", "hard cut", "硬切", "切", "切镜", "剪切"}}
_DATA_IDS = ("dh-project-data", "mv-project-data", "feihou-shotlist")
_ID = re.compile(r"[0-9a-f]{16}")
_DASH = re.compile(r"\s*[-–—~～至]\s*")


def create(app: Any) -> "Packs":
    return Packs(app)


def invalid(text: str, errors: list[dict[str, Any]] | None = None) -> ApiError:
    issue = {"code": "pack_invalid", "level": "block", "text": text, "field": "pack.id", "block": None, "actions": [],
             "details": {}}
    return ApiError(422, "preflight_failed", text, {"issues": [issue], "errors": errors or []})


def ext_of(name: str) -> str:
    return posixpath.splitext(name)[1].lower().lstrip(".")


def kind_of(name: str) -> str:
    ext = ext_of(name)
    return next((kind for kind, known in KINDS.items() if ext in known), "")


def _key(name: str) -> str:
    return name.replace("\\", "/").strip().casefold()


# ------------------------------------------------------------------ files of a pack

class Source:
    """Read access to the files of a ZIP or a folder. `files`: path inside the pack -> size."""

    def __init__(self, path: Path, kind: str):
        self.path, self.kind = Path(path), kind
        self.files: dict[str, int] = {}
        self._members: dict[str, zipfile.ZipInfo] = {}
        if kind == "zip":
            self._read_zip()
        else:
            self._read_folder()

    def _read_zip(self) -> None:
        try:
            with zipfile.ZipFile(self.path) as archive:
                entries = archive.infolist()
        except FileNotFoundError:
            raise ApiError(404, "file_gone", "製作包的檔案不見了") from None
        except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, NotImplementedError):
            raise invalid("這不是可以讀取的 ZIP 檔，可能下載不完整") from None
        if len(entries) > MAX_FILES:
            raise invalid(f"製作包裡的檔案太多（{len(entries)}），上限 {MAX_FILES}")
        if sum(entry.file_size for entry in entries) > MAX_BYTES:
            raise invalid("製作包解開後超過 4 GB")
        seen: set[str] = set()
        for entry in entries:
            name = entry.filename.replace("\\", "/")
            if name.startswith("/") or ":" in name or ".." in name.split("/") or any(ord(c) < 32 for c in name):
                raise invalid("ZIP 裡有不安全的路徑，為了安全不匯入")
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise invalid("ZIP 裡有連結檔，為了安全不匯入")
            if entry.flag_bits & 1:
                raise invalid("ZIP 有加密，請重新打包成沒有密碼的 ZIP")
            if entry.is_dir():
                continue
            clean = posixpath.normpath(name)
            if clean.casefold() in seen:
                raise invalid("ZIP 裡有重複的檔名")
            seen.add(clean.casefold())
            if kind_of(clean) or ext_of(clean) in HTML_EXT:
                self.files[clean] = entry.file_size
                self._members[clean] = entry

    def _read_folder(self) -> None:
        if not self.path.is_dir():
            raise ApiError(404, "file_gone", "找不到製作包的資料夾")
        stack = [("", self.path)]
        while stack:
            prefix, folder = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                raise invalid("讀不到製作包的資料夾") from None
            for entry in entries:
                if entry.name.startswith(".") or is_reparse(Path(entry.path)):
                    continue
                name = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    stack.append((name + "/", Path(entry.path)))
                elif kind_of(name) or ext_of(name) in HTML_EXT:
                    self.files[name] = entry.stat(follow_symlinks=False).st_size
                    if len(self.files) > MAX_FILES:
                        raise invalid(f"資料夾裡的檔案太多，上限 {MAX_FILES}")

    def open(self, name: str) -> BinaryIO:
        """A binary stream of a file of the pack; the caller closes it."""
        if name not in self.files:
            raise not_found("製作包裡沒有這個檔案")
        try:
            if self.kind == "folder":
                return open(inside(self.path, name), "rb")
            archive = zipfile.ZipFile(self.path)
            try:
                stream = archive.open(self._members[name])
            except BaseException:
                archive.close()
                raise
            return _Member(archive, stream)                        # type: ignore[return-value]
        except FileNotFoundError:
            raise ApiError(404, "file_gone", "製作包的檔案不見了") from None
        except (zipfile.BadZipFile, NotImplementedError, OSError, RuntimeError):
            raise invalid("製作包裡的檔案讀不出來") from None

    def text(self, name: str) -> str:
        """HTML of the pack as the plugin reads it: UTF-8 with optional BOM, LF line ends."""
        if self.files.get(name, 0) > MAX_HTML:
            raise invalid("製作包的網頁超過 16 MB")
        with self.open(name) as stream:
            data = stream.read(MAX_HTML + 1)
        if len(data) > MAX_HTML:
            raise invalid("製作包的網頁超過 16 MB")
        try:
            return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            raise invalid("製作包的網頁不是 UTF-8 編碼") from None

    def shotlist(self) -> str:
        """Path of the page with the shot list: the declared one, else the one with the right name."""
        pages = sorted(name for name in self.files if ext_of(name) in HTML_EXT)
        roles, by_name = {}, []
        for name in pages:
            with self.open(name) as stream:
                roles[name] = page_role(stream.read(65536).decode("utf-8", "ignore"))
        found = [name for name in pages if roles[name] == "shotlist"]
        if not found:
            by_name = [name for name in pages if not roles[name]
                       and any(word in posixpath.basename(name).casefold() for word in ("分镜列表", "shotlist"))]
            found = by_name
        if not found:
            found = [name for name in pages if not roles[name]]
            found = found if len(found) == 1 else []
        if len(found) > 1:
            # both MV pages carry the same data; take the one that has shots
            found = [name for name in found if read_page(self.text(name))[0]][:1] or found
        if len(found) != 1:
            if not pages:
                raise invalid("這不是小肥猴製作包：裡面沒有 HTML 網頁")
            raise invalid("製作包裡找不到唯一的分鏡列表網頁（檔名要含「分镜列表」或 shotlist）")
        return found[0]


class _Member:
    """A stream inside a ZIP that also closes the archive."""

    def __init__(self, archive: zipfile.ZipFile, stream: Any):
        self._archive, self._stream = archive, stream

    def read(self, n: int = -1) -> bytes:
        try:
            return self._stream.read(n)
        except (zipfile.BadZipFile, EOFError, OSError, ValueError, RuntimeError) as error:
            raise invalid("ZIP 裡的檔案已損壞") from error
        except Exception as error:                                 # zlib.error, lzma.LZMAError
            raise invalid("ZIP 裡的檔案已損壞") from error

    def close(self) -> None:
        self._stream.close()
        self._archive.close()

    def __enter__(self) -> "_Member":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


def page_role(head: str) -> str:
    """Value of `<meta name="feihou-pack-page" content="…">`, "" when absent."""
    for tag in re.findall(r"<meta\b[^>]{0,2000}>", head, re.IGNORECASE):
        if re.search(r"""\bname\s*=\s*["']feihou-pack-page["']""", tag, re.IGNORECASE):
            value = re.search(r"""\bcontent\s*=\s*["']\s*([A-Za-z_-]+)""", tag, re.IGNORECASE)
            return value.group(1).lower() if value else ""
    return ""


# ------------------------------------------------------------------ data blocks of the page

class _DataBlocks(HTMLParser):
    """Text of the JSON script elements that carry the shots."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: dict[str, str] = {}
        self._now = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = {name: value or "" for name, value in attrs}
        name = given.get("id", "")
        self._now = name if (tag == "script" and name in _DATA_IDS and name not in self.found
                             and given.get("type", "").strip().lower() == "application/json") else ""
        if self._now:
            self.found[name] = ""

    def handle_endtag(self, tag: str) -> None:
        self._now = ""

    def handle_data(self, data: str) -> None:
        if self._now:
            self.found[self._now] += data


def _either(*values: Any) -> Any:
    """The first value that is not empty text, zero, false or missing. Empty lists count as given."""
    for value in values:
        if isinstance(value, (list, dict)) or value:
            return value
    return values[-1] if values else None


def _given(*values: Any) -> Any:
    return next((value for value in values if value is not None), None)


def read_page(html: str) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, str]]:
    """(raw shots, project values, picture id -> file as written) from the data blocks; empty when there are none."""
    parser = _DataBlocks()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError):
        pass
    for name in _DATA_IDS:
        if not parser.found.get(name, "").strip():
            continue
        try:
            data = json.loads(parser.found[name])
        except (ValueError, RecursionError):
            continue                                                  # filled by a script of the page: needs the browser
        if not isinstance(data, dict) or not isinstance(data.get("shots"), list) or not data["shots"]:
            continue
        shots = [shot for shot in data["shots"] if isinstance(shot, dict)]
        assets: dict[str, str] = {}
        if name != "feihou-shotlist":
            shots = [_project_shot(shot, data) for shot in shots]
        if name == "dh-project-data":                                 # the plugin reads the map only from this block
            for asset in data.get("assets") if isinstance(data.get("assets"), list) else []:
                if isinstance(asset, dict) and asset.get("id") and isinstance(asset.get("file"), str):
                    assets[str(asset["id"]).strip().casefold()] = asset["file"].strip()
        return shots, data, assets
    return [], {}, {}


def _project_shot(shot: dict[str, Any], project: dict[str, Any]) -> dict[str, Any]:
    """A shot with the values it takes from its project."""
    known = [entry for entry in project.get("audio_references") or [] if isinstance(entry, dict)] \
        if isinstance(project.get("audio_references"), list) else []
    out = dict(shot)
    out["package_mode"] = project.get("package_mode") or ""
    out["refs"] = _either(shot.get("references"), shot.get("refs"), [])
    out["video_refs"] = _either(shot.get("video_refs"), shot.get("video_references"), [])
    if isinstance(shot.get("audio_references"), list):
        entries = []
        for entry in shot["audio_references"]:
            ident = entry if isinstance(entry, str) else entry.get("id") if isinstance(entry, dict) else None
            asset = next((row for row in known if ident is not None and row.get("id") == ident), None)
            if isinstance(entry, str):
                entries.append(dict(asset) if asset else {"file": entry})
            elif isinstance(entry, dict):
                entries.append({**(asset or {}), **entry})
        out["audio_references"] = entries
    out["voice_reference"] = _either(shot.get("voice_reference"), known[0].get("file") if known else "", "")
    out["audio_file"] = _either(shot.get("audio_file"), project.get("master_audio"), "")
    out["aspect_ratio"] = _either(shot.get("aspect_ratio"), project.get("aspect_ratio"), "")
    for key in ("fps", "transition", "continuation_frames"):
        out[key] = _given(shot.get(key), project.get(key))
    return out


# ------------------------------------------------------------------ one shot

def read_time(value: Any) -> float:
    """Seconds of `mm:ss:mmm`, `mm:ss.s` or `ss.s`, in steps of 0.1 as the plugin rounds them. ValueError."""
    text = str(value).strip().replace("：", ":")
    if not re.fullmatch(r"\d+(?:[.:]\d+){0,2}", text):
        raise ValueError(text)
    parts = text.split(":")
    if len(parts) == 3:
        seconds = int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 1000
    elif len(parts) == 2:
        seconds = int(parts[0]) * 60 + float(parts[1])
    else:
        seconds = float(text)
    return math.floor(seconds * 10 + 0.50000001) / 10


def _text(value: Any, limit: int) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    return str(value).strip()[:limit]


def join_word(value: Any) -> str | None:
    """接续, 硬切, "" when nothing is written, None for an unknown word."""
    text = _text(value, 100).casefold()
    if not text:
        return ""
    return next((word for word, names in _JOIN.items() if text in names), None)


def _frames(value: Any) -> str | None:
    if value in (None, ""):
        return ""
    if isinstance(value, dict):
        value = f"{value.get('first', value.get('1st', ''))}+{value.get('second', value.get('2nd', ''))}"
    elif isinstance(value, (list, tuple)):
        value = "+".join(str(part) for part in value)
    text = str(value).replace(" ", "").replace("＋", "+")
    text = f"{text}+{text}" if text in ("0", "5", "22", "39") else text
    return text if text in FRAME_PAIRS else None


def _names(value: Any) -> list[str]:
    return [_text(entry, 500) for entry in value] if isinstance(value, list) else []


def clean_shot(raw: dict[str, Any], number: int) -> tuple[dict[str, Any], list[str]]:
    """(shot with known fields of the right type, problems in Traditional Chinese)."""
    problems: list[str] = []
    shot: dict[str, Any] = {"id": _text(raw.get("id"), 200), "title": _text(raw.get("title"), 300)}
    if not shot["id"]:
        shot["id"] = f"#{number}"
        problems.append("沒有鏡頭編號（id）")
    shot["title"] = shot["title"] or shot["id"]
    digital = _text(raw.get("package_mode"), 60) == "digital_human"
    if digital:
        shot["package_mode"] = "digital_human"
    for key in ("prompt_zh", "prompt_en"):
        prompt = raw.get(key) if isinstance(raw.get(key), str) else ""
        shot[key] = prompt.strip()
        if len(shot[key]) > MAX_PROMPT:
            shot[key] = shot[key][:MAX_PROMPT]
            problems.append(f"提示詞超過 {MAX_PROMPT} 字")
    if not shot["prompt_zh"] and not shot["prompt_en"]:
        problems.append("沒有提示詞")

    declared: float | None = None
    if raw.get("seconds") not in (None, ""):
        try:
            declared = float(raw["seconds"])
            if not math.isfinite(declared):
                raise ValueError
        except (TypeError, ValueError):
            declared = None
            problems.append("秒數不是數字")
    span = _text(raw.get("range"), 100)
    seconds = declared
    parts = _DASH.split(span)
    if digital:
        shot["range"] = ZERO_RANGE
        if declared is None:
            problems.append("數位人鏡頭要有秒數")
        elif span and span != ZERO_RANGE:
            problems.append("數位人鏡頭的時間範圍要是 00:00:000–00:00:000")
    elif len(parts) == 2:
        shot["range"] = span
        try:
            seconds = round(read_time(parts[1]) - read_time(parts[0]), 1)
            if declared is not None and abs(declared - seconds) > 0.11:
                problems.append(f"秒數 {declared:g} 和時間範圍的 {seconds:g} 不一致")
        except ValueError:
            problems.append(f"看不懂時間範圍「{span[:40]}」")
    elif declared is None:
        problems.append("沒有時間範圍，也沒有秒數")
    if declared is not None:
        shot["seconds"] = declared
    length = round(seconds or 0.0, 3)
    if seconds is not None and not SECONDS[0] <= round(length, 1) <= SECONDS[1]:
        problems.append(f"長度 {length:g} 秒，要在 {SECONDS[0]}–{SECONDS[1]:.0f} 秒之間")

    for key, most, name in (("refs", 9, "張參考圖"), ("video_refs", 3, "段參考影片")):
        shot[key] = _names(raw.get(key))
        if raw.get(key) is not None and not isinstance(raw.get(key), list):
            problems.append(f"{key} 的格式不正確")
        if len(shot[key]) > most:
            problems.append(f"有 {len(shot[key])} {name}，最多 {most}")
            shot[key] = shot[key][:most]
    if raw.get("audio_references") is not None:
        entries = raw["audio_references"] if isinstance(raw["audio_references"], list) else None
        if entries is None:
            problems.append("audio_references 的格式不正確")
        shot["audio_references"] = []
        for entry in (entries or [])[:50]:
            row = {"file": entry} if isinstance(entry, str) else entry if isinstance(entry, dict) else {}
            clean = {"file": _text(row.get("file"), 500)}
            if not clean["file"]:
                problems.append("有一個參考聲音沒有檔名")
                continue
            if _text(row.get("range"), 100):
                clean["range"] = _text(row.get("range"), 100)
                ends = _DASH.split(clean["range"])
                try:
                    start, end = (read_time(part) for part in ends)
                    if end and end <= start:
                        raise ValueError
                except ValueError:
                    problems.append(f"參考聲音的時間範圍「{clean['range'][:40]}」不正確")
            shot["audio_references"].append(clean)
    for key in ("voice_reference", "audio_file"):
        value = _text(raw.get(key), 500)
        if value:
            shot[key] = value
    ratio = _text(raw.get("aspect_ratio"), 20)
    if ratio:
        if ratio not in RATIOS:
            problems.append(f"不支援的比例 {ratio}")
        else:
            shot["aspect_ratio"] = ratio
    if raw.get("fps") not in (None, ""):
        try:
            fps = float(raw["fps"])
            if not 1 <= fps <= 120:
                raise ValueError
            shot["fps"] = fps
        except (TypeError, ValueError):
            problems.append("fps 不正確")
    join = join_word(raw.get("transition"))
    if join is None:
        problems.append(f"看不懂銜接方式「{_text(raw.get('transition'), 40)}」（接续 或 硬切）")
    shot["transition"] = join or ""
    pair = _frames(raw.get("continuation_frames"))
    if pair is None:
        problems.append("接續幀數不正確")
    elif pair:
        shot["continuation_frames"] = pair
    shot["_length"] = length
    return shot, problems


class _Media:
    """Finds the files of a shot by the rules of the plugin."""

    def __init__(self, files: dict[str, int], page: str, assets: dict[str, str]):
        self.names = {kind: [name for name in sorted(files) if kind_of(name) == kind] for kind in KINDS}
        self.stems: dict[str, list[str]] = {}
        for name in self.names["image"]:
            self.stems.setdefault(posixpath.splitext(posixpath.basename(name))[0].casefold(), []).append(name)
        exact = {name.casefold(): name for name in self.names["image"]}
        self.assets: dict[str, str] = {}
        for ident, written in assets.items():
            if re.match(r"[a-z][a-z0-9+.-]*:", written, re.IGNORECASE):
                continue
            path = posixpath.normpath(posixpath.join(posixpath.dirname(page), written.replace("\\", "/")))
            if path.casefold() in exact:
                self.assets[ident] = exact[path.casefold()]

    def _audio(self, wanted: str) -> str | None:
        name = _key(wanted)
        found = [f for f in self.names["audio"] if f.casefold() == name] \
            or [f for f in self.names["audio"] if posixpath.basename(f).casefold() == posixpath.basename(name)]
        return found[0] if len(found) == 1 else None

    def of(self, shot: dict[str, Any]) -> tuple[list[dict[str, str]], list[str]]:
        media: list[dict[str, str]] = []
        problems: list[str] = []
        for ref in shot["refs"]:
            found = self.stems.get(ref.casefold(), []) or [f for f in [self.assets.get(ref.casefold())] if f]
            if len(found) == 1:
                media.append({"kind": "image", "file": found[0]})
            else:
                problems.append(f"參考圖「{ref}」有 {len(found)} 個同名檔案" if found else f"找不到參考圖「{ref}」")
        for ref in shot["video_refs"]:
            found = [f for f in self.names["video"]
                     if ref.casefold() in (f.casefold(), posixpath.splitext(posixpath.basename(f))[0].casefold())]
            if len(found) == 1:
                media.append({"kind": "video", "file": found[0]})
            else:
                problems.append(f"參考影片「{ref}」有 {len(found)} 個同名檔案" if found else f"找不到參考影片「{ref}」")
        wanted: list[str] = []
        if shot.get("audio_references") is not None:
            wanted = [entry["file"] for entry in shot["audio_references"]]
        elif shot.get("package_mode") == "digital_human":
            wanted = [shot["voice_reference"]] if shot.get("voice_reference") else []
        elif shot.get("audio_file"):
            wanted = [shot["audio_file"]]
        elif len(self.names["audio"]) == 1:
            wanted = self.names["audio"][:]
        elif len(self.names["audio"]) > 1:
            problems.append("包裡有好幾個聲音檔，但沒有指定用哪一個")
        for ref in wanted:
            file = self._audio(ref)
            if file:
                media.append({"kind": "audio", "file": file})
            else:
                problems.append(f"找不到聲音檔「{ref}」，或有好幾個同名檔案")
        kinds = [entry["kind"] for entry in media]
        if "audio" in kinds and "image" not in kinds and "video" not in kinds and not problems:
            problems.append("有參考聲音就至少要有一張參考圖或一段參考影片")
        for tag, kind in (("Picture|Image", "image"), ("Video", "video"), ("Audio", "audio")):
            used = [int(n) for key in ("prompt_zh", "prompt_en")
                    for n in re.findall(rf"<(?:{tag})\s+(\d+)>", shot[key], re.IGNORECASE)]
            top = kinds.count(kind)
            bad = sorted({n for n in used if not 1 <= n <= top})
            if bad and not problems:
                problems.append(f"提示詞用了 <{tag.split('|')[0]} {bad[0]}>，但這鏡只有 {top} 個")
        return media, problems


def build_shots(raw: Any, media: _Media) -> dict[str, Any]:
    """`{shots, errors, _lost}` from the page's or the browser's raw shots.

    `_lost` = the errors about values that `clean_shot` could not keep. The plugin does not get to see those."""
    if not isinstance(raw, list) or not raw:
        raise invalid("製作包裡沒有讀到任何分鏡")
    if len(raw) > MAX_SHOTS:
        raise invalid(f"分鏡太多（{len(raw)}），上限 {MAX_SHOTS}")
    shots, errors, lost = [], [], []
    seen: set[str] = set()
    for number, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ApiError(400, "bad_field", f"第 {number} 鏡的資料不正確", {"field": "shots"})
        shot, problems = clean_shot(entry, number)
        if shot["id"] in seen:
            problems.append("鏡頭編號重複")
        seen.add(shot["id"])
        shot["media"], missing = media.of(shot)
        length = shot.pop("_length")
        # the length for the page; the plugin gets `seconds` only when the pack wrote it (see _outgoing)
        shot["declared"] = "seconds" in shot
        shot["seconds"] = length
        errors += [{"id": shot["id"], "text": text} for text in problems + missing]
        lost += [{"id": shot["id"], "text": text} for text in problems]
        shots.append(shot)
    return {"shots": shots, "errors": errors, "_lost": lost}


def _outgoing(shot: dict[str, Any]) -> dict[str, Any]:
    """The fields `prepare` reads."""
    out = {key: value for key, value in shot.items() if key not in ("media", "declared")}
    if not shot.get("declared"):
        out.pop("seconds", None)
    if not out.get("transition"):
        out.pop("transition", None)
    return out


# ------------------------------------------------------------------ service

class Packs:
    def __init__(self, app: Any):
        self.app = app
        self._lock: threading.RLock = app.store.lock("packs")

    # -- records

    def _doc(self, pack_id: str) -> dict[str, Any]:
        if not _ID.fullmatch(str(pack_id or "")):
            raise not_found("找不到這個製作包")
        doc = self.app.store.read_json(f"packs/{pack_id}.json")
        if not isinstance(doc, dict):
            raise not_found("找不到這個製作包")
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        self.app.store.write_json(f"packs/{doc['id']}.json", doc)

    def _changed(self, pack_id: str, gone: bool = False) -> None:
        self.app.bus.publish("pack", {"id": pack_id, "gone": gone}, key=pack_id)

    @staticmethod
    def _view(doc: dict[str, Any]) -> dict[str, Any]:
        """The Pack of 4.12 without our internal keys."""
        out = {key: copy.deepcopy(value) for key, value in doc.items() if not key.startswith("_")}
        for shot in out["shots"]:
            shot.pop("declared", None)
        return out

    def get(self, pack_id: str) -> dict[str, Any]:
        return self._view(self._doc(pack_id))

    def source(self, pack_id: str) -> str:
        """Path for the loader node. ApiError when the files are gone."""
        doc = self._doc(pack_id)
        path = self._path(doc)
        if not path.exists():
            raise ApiError(404, "file_gone", f"製作包「{doc['name']}」的檔案不見了")
        return str(path)

    def list(self) -> list[dict[str, Any]]:
        out = []
        for pack_id in self.app.store.ids("packs"):
            try:
                doc = self._view(self._doc(pack_id))
            except ApiError:
                continue
            doc["count"] = len(doc.pop("shots"))
            out.append(doc)
        return sorted(out, key=lambda doc: -doc["created"])

    def _path(self, doc: dict[str, Any]) -> Path:
        if doc["kind"] == "zip":                                      # data/ may have been moved to another place
            return self.app.store.path("packs", f"{doc['id']}.zip")
        return self._allowed_folder(doc["source"])

    def _open(self, doc: dict[str, Any]) -> Source:
        return Source(self._path(doc), doc["kind"])

    def user(self, pack_id: str) -> str:
        """Id of the job that ran this pack last, "" = none that we know of. It may be deleted from the history."""
        try:
            return self._doc(pack_id).get("_user") or ""
        except ApiError:
            return ""

    def used_by(self, pack_id: str, job_id: str) -> None:
        with self._lock:
            doc = self._doc(pack_id)
            if doc.get("_user") != job_id:
                doc["_user"] = job_id
                self._save(doc)

    # -- import

    def _allowed_folder(self, given: str) -> Path:
        text = str(given or "").strip().strip('"')
        roots = [Path(str(root)) for root in self.app.cfg.pack_roots]
        if not roots:
            raise ApiError(400, "bad_path", "還沒有設定可以讀製作包的資料夾：請在 config.json 的 pack_roots 加入，"
                                            "或改用 ZIP 上傳")
        try:
            path = Path(text)
            real = path.resolve()
            ok = path.is_absolute() and any(real.is_relative_to(root.resolve()) for root in roots if root.is_absolute())
        except (OSError, ValueError, RuntimeError):
            ok = False
        if not ok:
            raise ApiError(400, "bad_path", "這個資料夾不在允許的製作包資料夾（pack_roots）之下")
        return real

    def add_folder(self, given: str) -> dict[str, Any]:
        path = self._allowed_folder(given)
        if not path.is_dir():
            raise ApiError(400, "bad_path", "找不到這個資料夾；ZIP 請用上傳")
        return self._import(secrets.token_hex(8), path.name, "folder", path)

    def add_zip(self, name: str, size: int, read: Callable[[int], bytes]) -> dict[str, Any]:
        """Stores an uploaded ZIP. `read(n)` gives the next bytes of the body."""
        app = self.app
        limit = int(app.cfg.max_upload_mb) * 1024 ** 2
        if size > min(limit, MAX_BYTES):
            raise ApiError(413, "too_large", f"檔案太大，上限 {min(limit, MAX_BYTES) // 1024 ** 2} MB")
        ensure_space(app, app.store.root, size)
        pack_id = secrets.token_hex(8)
        part = app.store.tmp(".zip.part")
        try:
            done = 0
            with open(part, "xb") as file:
                while done < size:
                    chunk = read(min(1024 * 1024, size - done))
                    if not chunk:
                        raise ApiError(400, "bad_request", "上傳中斷，檔案不完整")
                    if not done and not chunk.startswith((b"PK\x03\x04", b"PK\x05\x06")):
                        raise ApiError(415, "media_type", "製作包要是 ZIP 檔")
                    file.write(chunk)
                    done += len(chunk)
            if not done:
                raise ApiError(415, "media_type", "製作包要是 ZIP 檔")
            Source(part, "zip")                                       # refuses a bad archive before it is kept
            target = app.store.path("packs", f"{pack_id}.zip")
            retry(lambda: os.replace(part, target))
        finally:
            part.unlink(missing_ok=True)
        try:
            title = posixpath.splitext(posixpath.basename(str(name or "").replace("\\", "/")))[0]
            return self._import(pack_id, title, "zip", target)
        except BaseException:
            retry(lambda: target.unlink(missing_ok=True))
            raise

    def _import(self, pack_id: str, name: str, kind: str, path: Path) -> dict[str, Any]:
        files = Source(path, kind)
        page = files.shotlist()
        clean = "".join(c for c in str(name) if unicodedata.category(c)[0] != "C").strip()[:120]
        doc: dict[str, Any] = {
            "id": pack_id, "name": clean or "製作包", "created": int(time.time() * 1000), "kind": kind, "source": str(path),
            "package_id": "", "aspect_ratio": "", "fps": 24, "needs_browser": False, "shots": [], "errors": [],
            "prepared": None, "_page": page, "_html": ""}
        self._read_shots(doc, files)
        with self._lock:
            self._save(doc)
        self._changed(pack_id)
        return self._view(doc)

    def _read_shots(self, doc: dict[str, Any], files: Source) -> None:
        """Fills the shots from the data blocks of the page, or marks the pack as `needs_browser`."""
        html = files.text(doc["_page"])
        doc["_html"] = hashlib.sha256(html.encode("utf-8", "surrogatepass")).hexdigest()
        raw, project, assets = read_page(html)
        doc["package_id"], doc["prepared"] = "", None
        if not raw:
            doc.update(needs_browser=True, shots=[], errors=[], _lost=[])
            return
        doc.update(build_shots(raw, _Media(files.files, doc["_page"], assets)))
        doc["needs_browser"] = False
        self._film_values(doc, project.get("aspect_ratio"))

    @staticmethod
    def _film_values(doc: dict[str, Any], ratio: Any) -> None:
        """One ratio and frame rate for the pack: the written one, else the first of the shots."""
        text = _text(ratio, 20)
        doc["aspect_ratio"] = text if text in RATIOS else next(
            (shot["aspect_ratio"] for shot in doc["shots"] if shot.get("aspect_ratio")), "")
        fps = next((shot["fps"] for shot in doc["shots"] if shot.get("fps")), 24)
        doc["fps"] = int(fps) if float(fps).is_integer() else fps

    def set_shots(self, pack_id: str, shots: Any, ratio: Any) -> dict[str, Any]:
        """Shots that the sandboxed frame has read from the rendered page."""
        doc = self._doc(pack_id)
        if not doc["needs_browser"]:
            raise ApiError(409, "wrong_state", "這個製作包的分鏡已經讀好了")
        files = self._open(doc)
        assets = read_page(files.text(doc["_page"]))[2]
        found = build_shots(shots, _Media(files.files, doc["_page"], assets))
        with self._lock:
            doc = self._doc(pack_id)
            doc.update(found, prepared=None, needs_browser=False)
            self._film_values(doc, ratio)
            self._save(doc)
        self._changed(pack_id)
        return self._view(doc)

    def delete(self, pack_id: str) -> None:
        doc = self._doc(pack_id)
        if self._in_use(pack_id):
            raise ApiError(409, "busy", "有任務正在使用這個製作包，請等它結束或先取消")
        with self._lock:
            if doc["kind"] == "zip":
                target = self.app.store.path("packs", f"{pack_id}.zip")
                try:
                    retry(lambda: target.unlink(missing_ok=True))
                except PermissionError:
                    raise ApiError(409, "busy", "製作包的檔案正在使用中，請稍後再刪") from None
            self.app.store.remove(f"packs/{pack_id}.json")
        try:
            folder = self.app.store.path("cache", "packs", pack_id)
            if folder.exists():
                remove_tree(folder)
        except OSError:
            self.app.log.warn("pack cache could not be removed")
        self._changed(pack_id, gone=True)

    def _in_use(self, pack_id: str) -> bool:
        """True while an unfinished job renders this pack."""
        jobs = self.app.jobs
        if jobs is None:
            return False
        for job_id in (self.app.store.read_json("jobs/index.json") or {}).get("order", []):
            try:
                job = jobs.get(job_id)
            except ApiError:
                continue
            if job.get("kind") == "pack" and job["draft"]["pack"]["id"] == pack_id \
                    and job.get("state") not in ("done", "reused", "error", "canceled"):
                return True
        return False

    # -- files for the page

    def page(self, pack_id: str) -> str:
        """HTML for the sandboxed frame, with our collector at its end."""
        doc = self._doc(pack_id)
        html = self._open(doc).text(doc["_page"])
        # a policy, a redirect or another base address in the page would stop the collector
        html = re.sub(r"<meta\b[^>]*\bhttp-equiv\b[^>]*>|<base\b[^>]*>", "", html, flags=re.IGNORECASE)
        return f"{html}\n<script>{COLLECTOR}</script>\n"

    def media(self, pack_id: str, file: str, width: int = 0) -> Path:
        """A copy of one file of a shot (or its small picture) in the cache."""
        doc = self._doc(pack_id)
        entry = next((m for shot in doc["shots"] for m in shot["media"] if m["file"] == file), None)
        if entry is None:
            raise not_found("製作包裡沒有這個檔案")
        if width and (width not in THUMB_WIDTHS or entry["kind"] == "audio"):
            raise not_found("這個檔案沒有縮圖")
        files = self._open(doc)
        size = files.files.get(file)
        if size is None:
            raise ApiError(404, "file_gone", "製作包的檔案不見了")
        name = hashlib.sha256(f"{file}|{size}".encode("utf-8", "surrogatepass")).hexdigest()[:24]
        if doc["kind"] == "folder":
            full = inside(files.path, file)
            if not width:
                return full
            name = hashlib.sha256(f"{file}|{size}|{full.stat().st_mtime_ns}".encode("utf-8", "surrogatepass")).hexdigest()[:24]
        else:
            full = self.app.store.path("cache", "packs", pack_id, f"{name}.{ext_of(file)}")
            if not full.is_file():
                ensure_space(self.app, full.parent, size)
                self._extract(files, file, full)
        if not width:
            return full
        small = self.app.store.path("cache", "packs", pack_id, f"{name}_{width}.jpg")
        if not small.is_file():
            self._thumb(full, entry["kind"], width, small)
        return small

    def _extract(self, files: Source, file: str, target: Path) -> None:
        part = self.app.store.tmp(".part")
        try:
            left = files.files[file]
            with files.open(file) as stream, open(part, "xb") as out:
                while chunk := stream.read(1024 * 1024):
                    left -= len(chunk)
                    if left < 0:
                        raise invalid("ZIP 裡的檔案大小和目錄不符")
                    out.write(chunk)
            self._place(part, target)
        finally:
            part.unlink(missing_ok=True)

    def _place(self, part: Path, target: Path) -> None:
        """Moves a finished file into the cache; another request may have been faster."""
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            retry(lambda: os.replace(part, target))
        except PermissionError:
            if not target.is_file():
                raise

    def _thumb(self, source: Path, kind: str, width: int, target: Path) -> None:
        from . import video

        chain = f"scale=w='min({width},iw)':h=-2:flags=lanczos"
        if kind == "image":
            args, stdin = ff.source(source)
            data = ff.run(self.app, [*args, *video.flat(source, video.jpeg_chain(chain)), "-frames:v", "1", "-f", "image2pipe",
                                     "-c:v", "mjpeg", "-q:v", "4", "pipe:1"], stdin=stdin, timeout=30)
        else:
            data = video.frame(self.app, source, 0.0, width)
        part = self.app.store.tmp(".part")
        try:
            part.write_bytes(data)
            self._place(part, target)
        finally:
            part.unlink(missing_ok=True)

    # -- run

    def _post(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        if self.app.comfy is None:
            raise ApiError(503, "comfy_offline", "ComfyUI 沒有連線")
        answer = self.app.comfy.post(ROUTE + action, body, timeout=120, headers=dict(HEADERS))
        if not isinstance(answer, dict) or answer.get("error"):
            raise ApiError(502, "comfy_error", _text((answer or {}).get("error"), 1000) if isinstance(answer, dict)
                           else "ComfyUI 的回答不正確")
        return answer

    def _edited(self, doc: dict[str, Any]) -> bool:
        """True when the page of a pack folder is not the one its shots were read from."""
        html = self._open(doc).text(doc["_page"])
        return hashlib.sha256(html.encode("utf-8", "surrogatepass")).hexdigest() != doc["_html"]

    def _inspect(self, doc: dict[str, Any]) -> dict[str, Any]:
        """Lets the plugin read the pack; reads the shots again if the page has changed since the import."""
        files = self._open(doc)
        html = files.text(doc["_page"])
        if hashlib.sha256(html.encode("utf-8", "surrogatepass")).hexdigest() != doc["_html"]:
            if doc["shots"] and not read_page(html)[0]:
                self._read_shots(doc, files)
                self._store_read(doc)
                raise invalid("製作包的網頁改過了，請重新開啟製作包讀取分鏡")
            self._read_shots(doc, files)
        try:
            answer = self._post("inspect", {"source": str(files.path), "shotlist_file": doc["_page"]})
        except ApiError as error:
            if error.code == "comfy_error":
                raise invalid(f"外掛讀不到這個製作包：{error.message}") from None
            raise
        doc["package_id"] = _text(answer.get("package_id"), 64)
        self._store_read(doc)
        return doc

    def _store_read(self, doc: dict[str, Any]) -> None:
        with self._lock:
            self._doc(doc["id"])                                      # deleted meanwhile: do not bring it back
            self._save(doc)
        self._changed(doc["id"])

    def prepare(self, pack_id: str, lang: str, transitions: dict[str, str], *, words: str = "",
                picks: list[int] | None = None, cut: Iterable[int] = ()) -> dict[str, Any]:
        """Pack with a fresh snapshot in `prepared`. ApiError 422 with `details.errors` when a shot is not usable."""
        if lang not in ("zh", "en"):
            raise ApiError(400, "bad_field", "提示詞語言只能是 zh 或 en", {"field": "pack.lang"})
        doc = self._doc(pack_id)
        if doc["needs_browser"] or not doc["shots"]:
            raise invalid("這個製作包還沒讀出分鏡：請先在製作包頁面開啟它")
        forced = set(int(n) for n in cut)
        fresh = not doc["package_id"] or doc["kind"] == "folder" and self._edited(doc)
        if fresh:
            doc = self._inspect(doc)
        while True:
            shots, key = self._run_shots(doc, lang, transitions or {}, words, picks, forced)
            try:
                answer = self._post("prepare", {"package_id": doc["package_id"], "shots": shots, "diagnose": True,
                                                "prompt_language": lang})
                errors = self._errors(answer.get("errors"), doc["shots"])
                if not errors and not answer.get("package_id"):
                    errors = [{"id": "", "text": "外掛沒有接受這個製作包"}]
            except ApiError as error:
                if error.code != "comfy_error":
                    raise
                answer, errors = {}, [{"id": "", "text": error.message}]
            if not errors or fresh:
                break
            doc, fresh = self._inspect(doc), True                     # its cache may have been cleaned: once more
        lost = doc.get("_lost") or []
        errors = lost + [e for e in errors if e["id"] not in {known["id"] for known in lost}]
        with self._lock:
            now = self._doc(pack_id)
            now.update(package_id=doc["package_id"], errors=errors, prepared=None if errors else {
                "key": key, "package_id": str(answer["package_id"]), "total": int(answer.get("total") or len(shots))})
            self._save(now)
        self._changed(pack_id)
        if errors:
            first = errors[0]
            more = f"（共 {len(errors)} 個問題）" if len(errors) > 1 else ""
            raise invalid(f"製作包不能用：{first['id'] + '：' if first['id'] else ''}{first['text']}{more}", errors)
        return self._view(now)

    def _run_shots(self, doc: dict[str, Any], lang: str, transitions: dict[str, str], words: str,
                   picks: list[int] | None, forced: set[int]) -> tuple[list[dict[str, Any]], str]:
        """Shots as they go to the plugin, and a key over everything that decides them."""
        insert: Callable[[str, str], str] = lambda prompt, _: prompt
        if words.strip():
            from .loras import insert_words
            insert = insert_words
        chosen = set(picks) if picks is not None else set(range(1, len(doc["shots"]) + 1))
        shots = []
        for number, shot in enumerate(doc["shots"], 1):
            out = _outgoing(shot)
            if transitions.get(shot["id"]) in _JOIN:
                out["transition"] = transitions[shot["id"]]
            # Studio would start from an old tail_NNN.png of another run of this pack
            if number == 1 or number in forced or number in chosen and number - 1 not in chosen:
                out["transition"] = "硬切"
            for key in ("prompt_zh", "prompt_en"):
                if out[key]:
                    out[key] = insert(out[key], words)
            shots.append(out)
        raw = json.dumps([doc["id"], doc["_html"], lang, sorted(chosen), shots], ensure_ascii=False, sort_keys=True)
        return shots, hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()

    @staticmethod
    def _errors(raw: Any, shots: list[dict[str, Any]]) -> list[dict[str, str]]:
        """`Shot 3: S03: …` of the plugin as {id, text}."""
        out = []
        for line in raw if isinstance(raw, list) else []:
            text = _text(line, 500)
            found = re.match(r"Shot (\d+):\s*(.*)", text, re.DOTALL)
            number = int(found.group(1)) if found else 0
            ident = shots[number - 1]["id"] if 1 <= number <= len(shots) else ""
            text = found.group(2).removeprefix(f"{ident}:").strip() if found else text
            out.append({"id": ident, "text": text})
        return out


# Runs in the sandboxed frame after the scripts of the page. Reads the rendered cards and hands them to the parent.
COLLECTOR = r"""
(function () {
  "use strict";
  var send = function (data) { window.parent.postMessage(data, "*"); };
  var words = function (root, selector) {
    var el = root.querySelector(selector);
    return el ? el.textContent.trim() : "";
  };
  var each = function (root, selector, fn) { return Array.prototype.map.call(root.querySelectorAll(selector), fn); };
  var card = function (unit) {
    var title = words(unit, ".unit-head h2"), meta = words(unit, ".meta"), data = unit.dataset;
    var name = /H3-\d+/i.exec(title), length = /([\d.]+)\s*(?:s|秒)/i.exec(words(unit, ".duration-pill"));
    var ratio = /\b(?:16:9|9:16|1:1|2:3|3:2|4:3|3:4|21:9)\b/.exec(meta), fps = /([\d.]+)\s*(?:fps|帧\/秒)/i.exec(meta);
    var file = function (el) { return el.dataset.file || el.textContent.trim(); };
    var shot = {
      id: name ? name[0] : title, title: title, range: words(unit, ".time-pill"),
      refs: each(unit, ".ref-chip", function (el) {
        return el.dataset.mediaType === "video" || el.dataset.mediaType === "audio" ? "" : el.textContent.trim();
      }).filter(Boolean),
      video_refs: each(unit, "[data-media-type=video]", file),
      audio_file: data.audioFile || "", aspect_ratio: ratio ? ratio[0] : "",
      transition: data.transition || words(unit, ".transition-pill"),
      continuation_frames: data.continuationFrames || ""
    };
    var sounds = each(unit, "[data-media-type=audio]", function (el) {
      return { file: file(el), range: el.dataset.range || "00:00:000–00:00:000" };
    });
    if (sounds.length) shot.audio_references = sounds;
    if (length) shot.seconds = Number(length[1]);
    if (fps) shot.fps = Number(fps[1]);
    each(unit, ".prompt-pane", function (pane) {
      var head = words(pane, ".prompt-head"), body = words(pane, "pre");
      if (/English|英文/i.test(head)) shot.prompt_en = body;
      else if (/中文|Chinese/i.test(head)) shot.prompt_zh = body;
    });
    return shot;
  };
  var collect = function () {
    try {
      var shots = each(document, "article.unit", card);
      var ratio = shots.map(function (s) { return s.aspect_ratio; }).filter(Boolean)[0] || "";
      send({ type: "h3tela-pack", shots: shots, aspect_ratio: ratio });
    } catch (error) {
      send({ type: "h3tela-pack", shots: [], aspect_ratio: "", error: String(error) });
    }
  };
  var later = function () { setTimeout(collect, 600); };
  if (document.readyState === "complete") later(); else window.addEventListener("load", later);
})();
"""
