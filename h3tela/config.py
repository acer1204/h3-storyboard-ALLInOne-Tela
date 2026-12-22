"""config.json: values, their source and the resolved paths. ARCHITECTURE.md section 4.2."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from . import REPO
from .errors import ApiError
from .security import is_loopback, split_host
from .store import atomic_write, retry

DEFAULTS: dict[str, Any] = {
    "comfy_url": "http://127.0.0.1:9997",
    "llm_url": "",
    "llm_api_key": "",
    "llm_model": "",
    "llm_ctx": 0,
    "llm_shares_gpu": "auto",
    "media_root": "",
    "input_root": "",
    "skills_dir": "",
    "pack_roots": [],
    "ffmpeg": "",
    "bind": "127.0.0.1",
    "port": 9995,
    "allowed_hosts": [],
    "local_actions": "auto",
    "data_dir": "data",
    "max_frames": 243,
    "mem_warn_gb": 20,
    "gpu_free_mb": 4000,
    "max_upload_mb": 4096,
    "min_free_gb": 10,
}
SECRET = ("llm_url", "llm_api_key")
RESTART = ("bind", "port", "data_dir")
ENV_PREFIX = "H3TELA_"
_RANGES: dict[str, tuple[float, float]] = {
    "llm_ctx": (0, 100_000_000), "port": (0, 65535), "max_frames": (22, 3000), "gpu_free_mb": (0, 1_000_000),
    "max_upload_mb": (1, 1_048_576), "mem_warn_gb": (0, 4096), "min_free_gb": (0, 100_000),
}
_IGNORED = ".log"       # copies of config.json hold the API key; *.log is git-ignored
_FLOATS = ("mem_warn_gb", "min_free_gb")


def _bad(key: str, text: str) -> ApiError:
    return ApiError(400, "bad_field", f"設定 {key} 不正確：{text}", {"field": key})


def _text(key: str, value: Any, limit: int = 1000) -> str:
    if not isinstance(value, str):
        raise _bad(key, "必須是文字")
    value = value.strip()
    if len(value) > limit or any(ord(c) < 32 for c in value):
        raise _bad(key, "太長或含有控制字元")
    return value


def _url(key: str, value: Any) -> str:
    """scheme://host[:port][/path], without credentials."""
    text = _text(key, value).rstrip("/")
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
        _ = parts.port
    except ValueError:
        raise _bad(key, "網址格式錯誤") from None
    if parts.scheme not in ("http", "https") or not host or parts.query or parts.fragment or re.search(r"\s", text):
        raise _bad(key, "必須是 http:// 或 https:// 開頭的網址")
    if parts.username is not None or parts.password is not None:
        raise _bad(key, "網址不可包含帳號密碼")
    return text


def _list(key: str, value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > 100 or not all(isinstance(v, str) for v in value):
        raise _bad(key, "必須是文字清單")
    return [v.strip() for v in value if v.strip()]


def check(key: str, value: Any) -> Any:
    """The value in its normal form, or ApiError 400."""
    if key == "comfy_url":
        text = _url(key, value)
        if urlsplit(text).path:
            raise _bad(key, "網址後面不可再有路徑")
        return text
    if key == "llm_url":
        if _text(key, value) == "":
            return ""
        text = _url(key, value)
        return re.sub(r"/v1$", "", text).rstrip("/")
    if key == "llm_shares_gpu":
        if value not in ("auto", "yes", "no") or not isinstance(value, str):
            raise _bad(key, "只能是 auto、yes 或 no")
        return value
    if key == "local_actions":
        if isinstance(value, bool) or value == "auto":
            return value
        raise _bad(key, "只能是 \"auto\"、true 或 false")
    if key == "pack_roots":
        roots = _list(key, value)
        for root in roots:
            if not os.path.isabs(root) or any(ord(c) < 32 for c in root):
                raise _bad(key, "每一項都要是完整的資料夾路徑")
        return roots
    if key == "allowed_hosts":
        names = []
        for item in _list(key, value):
            parsed = split_host(item)
            if parsed is None:
                raise _bad(key, f"「{item[:80]}」不是主機名稱（只寫名稱，不要 http://）")
            if parsed[0] not in names:
                names.append(parsed[0])
        return names
    if key == "bind":
        text = _text(key, value, 100)
        if text == "localhost":
            return "127.0.0.1"
        try:
            ipaddress.ip_address(text)
        except ValueError:
            raise _bad(key, "必須是 IP 位址，例如 127.0.0.1 或 0.0.0.0") from None
        return text
    if key in _RANGES:
        low, high = _RANGES[key]
        kinds = (int, float) if key in _FLOATS else (int,)
        if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
            raise _bad(key, f"必須是 {low:g} 到 {high:g} 的{'數字' if key in _FLOATS else '整數'}")
        return value
    if key == "data_dir" and _text(key, value) == "":
        raise _bad(key, "不可空白")
    return _text(key, value)


def _from_env(key: str, text: str) -> Any:
    """Environment values are strings; numbers, lists and booleans are read as JSON."""
    default = DEFAULTS[key]
    if key in ("pack_roots", "allowed_hosts"):
        if text.lstrip().startswith("["):
            return json.loads(text)
        return [part for part in text.split(";" if key == "pack_roots" else ",") if part.strip()]
    if key == "local_actions":
        return {"true": True, "false": False}.get(text.strip().lower(), text.strip())
    if isinstance(default, int):
        return float(text) if key in _FLOATS else int(text)
    return text


def _find_exe(folder: Path, name: str) -> Path | None:
    for sub in (folder, folder / "bin"):
        path = sub / (name + (".exe" if os.name == "nt" else ""))
        if path.is_file():
            return path
    return None


class Config:
    """One attribute per key. media_root, input_root, skills_dir and ffmpeg are Path or None."""

    comfy_url: str
    llm_url: str
    llm_api_key: str
    llm_model: str
    llm_ctx: int
    llm_shares_gpu: str
    pack_roots: list[Path]
    bind: str
    port: int
    allowed_hosts: list[str]
    local_actions: Any
    data_dir: Path
    max_frames: int
    mem_warn_gb: float
    gpu_free_mb: int
    max_upload_mb: int
    min_free_gb: float

    def __init__(self, path: Path):
        self.path = Path(path)
        self.warnings: list[str] = []
        self.sources: dict[str, str] = {key: "default" for key in DEFAULTS}
        self._fixed: dict[str, Any] = {}        # from CLI and environment
        self._file: dict[str, Any] = {}         # raw content of the file, unknown keys included
        self._raw: dict[str, Any] = {}          # effective values in file form
        self._lock = threading.RLock()
        self._listeners: list[Callable[[set[str]], None]] = []

    # -- loading

    @classmethod
    def load(cls, path: Path, overrides: dict[str, Any]) -> "Config":
        """Order: overrides (CLI) > environment > file > default. Bad overrides raise, the rest warns."""
        cfg = cls(path)
        cfg._file = cfg._read() or {}
        for key in sorted(set(cfg._file) - set(DEFAULTS)):
            cfg.warnings.append(f"config.json：不認識的設定 {key[:60]}，已忽略")
        for key in DEFAULTS:
            env = os.environ.get(ENV_PREFIX + key.upper(), "")
            if overrides.get(key) is not None:
                cfg._fixed[key] = check(key, overrides[key])
                cfg.sources[key] = "cli"
            elif env:
                try:
                    cfg._fixed[key] = check(key, _from_env(key, env))
                    cfg.sources[key] = "env"
                except (ApiError, ValueError) as error:
                    detail = error.message if isinstance(error, ApiError) else f"設定 {key} 不正確"
                    cfg.warnings.append(f"環境變數 {ENV_PREFIX}{key.upper()}：{detail}，已忽略")
        cfg._resolve(collect=True)
        return cfg

    def _read(self) -> dict[str, Any] | None:
        """The content of the file, None when it is missing or unusable."""
        try:
            raw = retry(self.path.read_bytes)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            self.warnings.append("config.json 讀不到，使用預設值")
            return None
        try:
            data = json.loads(raw.decode("utf-8-sig"))      # Notepad may add a BOM
            if isinstance(data, dict):
                return data
        except (ValueError, RecursionError):
            pass
        copy = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time() * 1000)}{_IGNORED}")
        try:
            copy.write_bytes(raw)
        except OSError:
            pass
        self.warnings.append("config.json 不是正確的 JSON，使用預設值；原內容已另存為 " + copy.name)
        return None

    def _resolve(self, collect: bool = False) -> None:
        raw: dict[str, Any] = {}
        for key, default in DEFAULTS.items():
            value = default
            if key in self._fixed:
                value = self._fixed[key]
            elif self._file.get(key) is not None:
                try:
                    value = check(key, self._file[key])
                    self.sources[key] = "file"
                except ApiError as error:
                    self.sources[key] = "default"
                    if collect:
                        self.warnings.append(f"config.json：{error.message}，改用預設值")
            else:
                self.sources[key] = "default"
            raw[key] = list(value) if isinstance(value, list) else value
        self._raw = raw
        for key, value in raw.items():
            if key in ("media_root", "input_root", "skills_dir", "ffmpeg", "data_dir", "pack_roots", "comfy_url"):
                continue
            setattr(self, key, value)
        # `localhost` costs two seconds per connection on Windows when only IPv4 listens
        self.comfy_url = re.sub(r"^(https?://)localhost(?=:|$)", r"\g<1>127.0.0.1", raw["comfy_url"], flags=re.I)
        self.comfy_loopback = is_loopback(urlsplit(self.comfy_url).hostname or "")
        self.pack_roots = [Path(os.path.abspath(p)) for p in raw["pack_roots"]]
        self.data_dir = self._abs(raw["data_dir"])
        if collect:
            for key in ("media_root", "input_root", "skills_dir", "ffmpeg"):
                if raw[key] and getattr(self, key) is None:
                    self.warnings.append(f"設定 {key} 指向的位置不存在")

    @staticmethod
    def _abs(text: str) -> Path:
        path = Path(os.path.expandvars(text)).expanduser()
        return Path(os.path.abspath(path if path.is_absolute() else REPO / path))

    # -- places that may appear later, so they are looked up each time

    def _folder(self, key: str) -> Path | None:
        path = self._abs(self._raw[key])
        return path if path.is_dir() else None

    @property
    def media_root(self) -> Path | None:
        if self._raw["media_root"]:
            return self._folder("media_root")
        for base in (REPO.parent.parent, REPO.parent):
            path = base / "ComfyUI" / "output"
            if path.is_dir():
                return path
        return None

    @property
    def input_root(self) -> Path | None:
        if self._raw["input_root"]:
            return self._folder("input_root")
        media = self.media_root
        path = media.parent / "input" if media is not None else None
        return path if path is not None and path.is_dir() else None

    @property
    def skills_dir(self) -> Path | None:
        if self._raw["skills_dir"]:
            return self._folder("skills_dir")
        path = REPO / "skills" / "feihou"
        return path if path.is_dir() else None

    @property
    def ffmpeg(self) -> Path | None:
        """The ffmpeg program from the setting (file or folder) or from PATH."""
        if self._raw["ffmpeg"]:
            path = self._abs(self._raw["ffmpeg"])
            return path if path.is_file() else _find_exe(path, "ffmpeg")
        # not shutil.which: on Windows it also takes a program from the current folder
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            folder = folder.strip('"')
            if folder and os.path.isabs(folder):
                path = Path(folder) / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
                if path.is_file():
                    return path
        return None

    # -- use

    def local_ok(self) -> bool:
        """local_actions resolved: with public names every tunnel visitor would look local."""
        if self.local_actions == "auto":
            return not self.allowed_hosts
        return bool(self.local_actions)

    def values(self) -> dict[str, Any]:
        """All values in file form without the LLM address and key."""
        with self._lock:
            return {k: (list(v) if isinstance(v, list) else v) for k, v in self._raw.items() if k not in SECRET}

    def secrets(self) -> list[str]:
        """Words the log must hide."""
        host = urlsplit(self.llm_url).hostname or "" if self.llm_url else ""
        return [w for w in (self.llm_api_key, self.llm_url, host) if w and not is_loopback(w)]

    def on_change(self, fn: Callable[[set[str]], None]) -> None:
        self._listeners.append(fn)

    def update(self, changes: dict[str, Any]) -> list[str]:
        """Checks and saves; None = back to the default. Returns the keys that need a restart."""
        clean: dict[str, Any] = {}
        for key, value in changes.items():
            if key not in DEFAULTS:
                raise ApiError(400, "bad_field", f"沒有這個設定：{str(key)[:60]}", {"field": str(key)[:60]})
            if key in self._fixed:
                source = "命令列參數" if self.sources[key] == "cli" else "環境變數"
                raise _bad(key, f"已由{source}指定，不能在這裡修改")
            clean[key] = None if value is None else check(key, value)
            if key == "comfy_url" and value is not None and not is_loopback(urlsplit(clean[key]).hostname or ""):
                raise ApiError(400, "comfy_remote", "只支援同一台電腦上的 ComfyUI（127.0.0.1 或 localhost）",
                               {"field": key})
            if key in ("media_root", "input_root", "skills_dir") and clean[key] and not self._abs(clean[key]).is_dir():
                raise _bad(key, "找不到這個資料夾")
            if key == "ffmpeg" and clean[key]:
                path = self._abs(clean[key])
                if not path.is_file() and _find_exe(path, "ffmpeg") is None:
                    raise _bad(key, "這裡找不到 ffmpeg")
            if key == "pack_roots":
                for root in clean[key] or []:
                    if not os.path.isdir(root):
                        raise _bad(key, "找不到其中一個資料夾")
        with self._lock:
            before = dict(self._raw)
            now = self._read()                  # the owner may have edited the file since the start
            data = dict(self._file if now is None else now)
            for key, value in clean.items():
                if value is None:
                    data.pop(key, None)
                else:
                    data[key] = value
            text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            atomic_write(self.path, text.encode("utf-8", "backslashreplace"), ".tmp" + _IGNORED)
            self._file = data
            self._resolve()
            changed = {key for key in DEFAULTS if self._raw[key] != before[key]}
        for fn in list(self._listeners) if changed else []:
            fn(changed)
        return [key for key in RESTART if key in changed]
