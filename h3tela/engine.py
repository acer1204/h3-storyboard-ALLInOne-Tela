"""The tela engine behind the plugin: state, settings, graphics cards, free, stop and download."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from .errors import ApiError

LOCAL_KEYS: tuple[str, ...] = ("path", "cache_dir", "port", "extra_args")
RANGES: dict[str, dict[str, Any]] = {
    "gpu_limit": {"min": 10, "max": 95, "step": 5, "values": ["off"]},
    "vram_budget": {"min": 1, "max": 1024, "step": 0.5, "values": ["auto", "unlimited"]},
    "preload_codecs": {"min": None, "max": None, "step": None, "values": ["auto", "on", "off"]},
    "spark_reuse": {"min": None, "max": None, "step": None, "values": ["auto", "on", "off"]},
    "text_quant": {"min": None, "max": None, "step": None, "values": ["auto", "int8", "w4a8", "nvfp4a8"]},
    "port": {"min": 1024, "max": 65535, "step": 1, "values": [0]},
}
_KEYS = ("path", "gpu", "gpu_limit", "vram_budget", "preload_codecs", "spark_reuse", "text_quant", "cache_dir", "port",
         "extra_args")


def _bad(key: str, text: str) -> ApiError:
    return ApiError(400, "bad_field", text, {"field": key})


def check_setting(key: str, value: Any) -> Any:
    """The plugin replaces an odd value by its default without a word, so it is refused here."""
    if key not in _KEYS:
        raise _bad(key, f"沒有這個引擎設定：{str(key)[:40]}")
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise _bad(key, "設定值的格式不對")
    text = str(value).strip()
    if any(ord(c) < 32 for c in text) or len(text) > 2000:
        raise _bad(key, "設定值太長或含有控制字元")
    if key == "gpu":
        if text and not re.fullmatch(r"[0-9]{1,2}", text):
            raise _bad(key, "顯示卡要填編號，留空是第一張")
    elif key == "gpu_limit":
        text = text.lower().rstrip("%") or "off"
        text = "off" if text == "100" else text
        if text != "off" and not re.fullmatch(r"[1-9][0-9]", text):
            raise _bad(key, "使用率上限要是 10 到 99，或關閉")
    elif key == "vram_budget":
        text = text.lower().replace(" ", "") or "auto"
        if not re.fullmatch(r"auto|unlimited|[0-9]+(\.[0-9]+)?(gb|g|mb|m)?", text):
            raise _bad(key, "顯示卡記憶體上限要是 auto、unlimited 或像 9.5gb 的數字")
        if text[-1].isdigit():
            text += "gb"
    elif key in ("preload_codecs", "spark_reuse", "text_quant"):
        text = text.lower() or "auto"
        if text not in RANGES[key]["values"]:
            raise _bad(key, "沒有這個選項")
    elif key == "port":
        try:
            port = int(text or 0)
        except ValueError:
            raise _bad(key, "連接埠要是數字") from None
        if port and not 1024 <= port <= 65535:
            raise _bad(key, "連接埠要在 1024 到 65535 之間，0 = 自動")
        return port
    elif key == "path" and text and not Path(text.strip('"')).exists():
        raise _bad(key, "找不到這個位置")
    return text


class Engine:
    def __init__(self, app: Any):
        self.app = app
        self._raw: dict[str, Any] | None = None           # last answer of /tela/status
        self._plugin_ok = False
        self._plugin_version: tuple[str, str] = ("", "")
        self._error = ""
        self._settings: dict[str, Any] = {}
        self._settings_at = 0.0
        self._write = threading.Lock()                    # one read-change-write of the settings at a time

    # -- state

    def poll(self) -> None:
        """Asked by the monitor. Never raises."""
        try:
            self._raw = self.app.comfy.plugin("GET", "/tela/status", timeout=35)
            self._plugin_ok, self._error = True, ""
        except ApiError as error:
            if error.code == "comfy_error" and error.details.get("status") in (404, 405):
                self._plugin_ok, self._raw = False, None
                self._error = "ComfyUI 裡找不到 FeiHou Easy H3 外掛，或版本太舊"
            elif error.code == "comfy_error":            # keeps the last state, a single failure says little
                self._error = error.message
            return
        if not self._settings or time.monotonic() - self._settings_at > 60:
            try:
                self._keep_settings(self.app.comfy.plugin("GET", "/tela/settings")["settings"])
            except (ApiError, KeyError):
                pass

    def _keep_settings(self, settings: Any) -> dict[str, Any]:
        if isinstance(settings, dict):
            self._settings, self._settings_at = dict(settings), time.monotonic()
        return dict(self._settings)

    def tela(self) -> dict[str, Any]:
        """Fresh {running, busy, parked, ready, known}; the last known values when ComfyUI does not answer."""
        if self.app.comfy.online or self._raw is None:
            self.poll()
        raw = self._raw or {}
        server, runtime = raw.get("server") or {}, raw.get("runtime") or {}
        return {"running": bool(server.get("running")), "busy": bool(server.get("busy")), "parked": bool(server.get("parked")),
                "ready": bool(runtime.get("ready")), "known": bool(raw)}

    def exe(self) -> Path | None:
        """tela.exe of the last status. Never sent to clients that are not local."""
        path = str(((self._raw or {}).get("runtime") or {}).get("path") or "")
        return Path(path) if path and Path(path).is_file() else None

    def download(self) -> dict[str, Any] | None:
        """The running engine download as {state, done, text}, else None."""
        job = (self._raw or {}).get("job") or {}
        state = str(job.get("state") or "idle")
        if state != "running":
            return None
        done, total = float(job.get("done") or 0), float(job.get("total") or 0)
        return {"state": state, "done": round(min(1.0, done / total), 3) if total > 0 else 0.0, "text": str(job.get("stage") or "")}

    def plugin_info(self) -> dict[str, Any]:
        return {"ok": self._plugin_ok, "version": self._version()}

    def _version(self) -> str:
        """The plugin has no route for its version; its pyproject.toml lies next to ComfyUI's output folder."""
        media = self.app.cfg.media_root
        if media is None:
            return ""
        file = Path(media).parent / "custom_nodes" / "comfyui-feihou-easy-h3" / "pyproject.toml"
        try:
            mark = f"{file}|{file.stat().st_mtime_ns}"
            if mark != self._plugin_version[0]:
                found = re.search(r'(?m)^version\s*=\s*"([^"]{1,40})"', file.read_text("utf-8", "replace"))
                self._plugin_version = (mark, found.group(1) if found else "")
        except OSError:
            return ""
        return self._plugin_version[1]

    def summary(self, online: bool, loading: bool) -> dict[str, Any]:
        """The `tela` part of Status."""
        raw = self._raw or {}
        runtime, server = raw.get("runtime") or {}, raw.get("server") or {}
        if online and not raw and self._error and not self._plugin_ok:
            state = "missing"
        elif not online or not raw:
            state = "unknown"
        elif not runtime.get("ready"):
            state = "missing"
        elif loading and not (server.get("running") and server.get("busy")):
            state = "loading"
        elif not server.get("running"):
            state = "stopped"
        elif server.get("busy"):
            state = "busy"
        else:
            state = "parked" if server.get("parked") else "idle"
        return {"state": state, "version": str(runtime.get("version") or ""), "source": str(runtime.get("source") or ""),
                "update": bool(runtime.get("update")),
                "error": str(runtime.get("error") or "") if raw and not runtime.get("ready") else self._error if online else "",
                "job": self.download()}

    # -- settings

    def settings(self) -> dict[str, Any]:
        return self._keep_settings(self.app.comfy.plugin("GET", "/tela/settings").get("settings"))

    def settings_mark(self) -> str:
        """Short hash of the last known settings: another one means the engine loads its weights again."""
        if not self._settings:
            return ""
        return hashlib.sha256(json.dumps(self._settings, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    def change(self, changes: dict[str, Any]) -> dict[str, Any]:
        """The plugin replaces the whole object, so: read, change, send everything, return what it kept."""
        clean = {key: check_setting(key, value) for key, value in changes.items()}
        if not clean:
            raise ApiError(400, "bad_request", "沒有要修改的設定")
        with self._write:
            current = self.settings()
            current.update(clean)
            saved = self._keep_settings(self.app.comfy.plugin("POST", "/tela/settings", current).get("settings"))
            # an open ComfyUI page sends its own copy at every start; without this it would undo the change
            try:
                self.app.comfy.post("/api/settings", {f"FeiHouEasyH3.Tela.{key}": saved.get(key, clean[key]) for key in clean})
            except ApiError as error:
                self.app.log.warn(f"engine: ComfyUI did not store its copy of the settings: {error.code}")
        return saved

    def answer(self, local: bool, refresh: bool = False) -> dict[str, Any]:
        """GET /api/engine."""
        comfy = self.app.comfy
        settings, gpus = dict(self._settings), {}
        if comfy.online:
            try:
                settings = self.settings()
                gpus = comfy.plugin("GET", "/tela/gpus" + ("?refresh=1" if refresh else ""))
            except ApiError as error:
                self.app.log.warn(f"engine: {error.code}")
        if not local:
            settings = {k: v for k, v in settings.items() if k not in LOCAL_KEYS}
        job = (self._raw or {}).get("job")
        return {"status": comfy.status["tela"], "settings": settings, "gpus": gpus.get("gpus") or [],
                "auto_vram": str(gpus.get("auto_vram") or ""), "ranges": RANGES,
                "job": dict(job) if isinstance(job, dict) else {"state": "idle"}}

    # -- actions

    def free(self) -> tuple[bool, str]:
        """Hands the graphics memory back. Refused by the plugin while a video is rendered."""
        try:
            data = self.app.comfy.plugin("POST", "/tela/free", {}, 60)
        except ApiError as error:
            if error.code != "comfy_error":
                raise
            return False, error.message
        self.app.comfy.wake()
        return True, "已釋放引擎的顯示卡記憶體" if data.get("freed") else "引擎沒有在使用顯示卡記憶體"

    def stop_server(self) -> None:
        self.app.comfy.plugin("POST", "/tela/stop", {}, 60)
        self.app.comfy.wake()

    def start_download(self, build: str) -> dict[str, Any]:
        self.poll()
        if ((self._raw or {}).get("runtime") or {}).get("ready"):
            raise ApiError(409, "exists", "已經有可用的 tela 引擎，不需要下載")
        job = self.app.comfy.plugin("POST", "/tela/download", {"build": build}, 30).get("job") or {}
        self.app.comfy.wake()
        return job

    def cancel_download(self) -> dict[str, Any]:
        job = self.app.comfy.plugin("POST", "/tela/download", {"cancel": True}, 30).get("job") or {}
        self.app.comfy.wake()
        return job


def create(app: Any) -> Engine:
    return Engine(app)
