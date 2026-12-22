"""RefMod 製作: bakes one picture into a RefMod file with the engine's command line. ARCHITECTURE.md section 8.9."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import ff
from .errors import ApiError, Cancelled
from .security import inside, is_reparse
from .store import ensure_space, retry

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,59}$")
SIZES = ("0.5mp", "1.0mp", "1.5mp")
VAE_FILES = ("minimax_h3_video_vae_fp16.safetensors", "minimax_h3_video_vae_int8_convrot.safetensors",
             "minimax_h3_audio_vae_fp32.safetensors")
FOLDER = "refmod_models"                       # below the data folder; never inside cache/ or tmp/


def _models(app: Any) -> Path:
    """The `models` folder of the ComfyUI whose output folder is known."""
    root = app.cfg.media_root
    folder = root.parent / "models" if root is not None else None
    if folder is None or not folder.is_dir():
        raise ApiError(422, "preflight_failed", "找不到 ComfyUI 的 models 資料夾，請先到「系統設定 → 連線與伺服器」填寫 ComfyUI output 資料夾", {"issues": []})
    return folder


def _missing(code: str, text: str) -> ApiError:
    issue = {"code": code, "level": "block", "text": text, "field": "form.refmods", "block": None, "actions": [], "details": {}}
    return ApiError(422, "preflight_failed", text, {"issues": [issue]})


def find_vae(models: Path) -> Path:
    """The folder below models/vae that holds all three files; it may lie in a subfolder."""
    root = models / "vae"
    best: list[str] = list(VAE_FILES)
    todo = [(root, 0)]
    while todo:
        folder, depth = todo.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
        except OSError:
            continue
        names = {e.name.lower() for e in entries}
        missing = [n for n in VAE_FILES if n not in names]
        if not missing:
            return folder
        if len(missing) < len(best):
            best = missing
        if depth < 4:
            todo += [(Path(e.path), depth + 1) for e in entries
                     if e.is_dir(follow_symlinks=False) and not is_reparse(Path(e.path))]
    raise _missing("file_gone", "製作 RefMod 需要的 VAE 檔案不齊，models/vae 裡同一個資料夾還缺：" + "、".join(best))


def clear_junction(app: Any) -> None:
    """Removes the link of a finished or killed run. Only the link itself: its target is the owner's model folder."""
    link = app.store.root / FOLDER / "vae"
    if not is_reparse(link):
        return
    try:
        os.rmdir(link) if os.name == "nt" else os.unlink(link)
    except OSError:
        app.log.warn("refmod: the leftover link refmod_models/vae could not be removed")


def _link(app: Any, target: Path) -> Path:
    """Shows `target` as <data>/refmod_models/vae, because the engine looks only in a folder called vae."""
    clear_junction(app)
    link = app.store.path(FOLDER, "vae")
    if os.path.lexists(link):
        raise ApiError(409, "busy", f"資料夾 {FOLDER} 裡已有名為 vae 的東西，請先把它移走")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target.resolve()), str(link))
    else:
        os.symlink(target.resolve(), link, target_is_directory=True)
    return link


def _idle(app: Any) -> None:
    """409 unless nothing of ours and nothing of ComfyUI needs the graphics card."""
    if app.jobs is not None and app.jobs.active():
        raise ApiError(409, "busy", "任務清單還有工作，請等它們完成再製作 RefMod")
    if app.comfy is None:
        raise ApiError(503, "comfy_offline", "還沒有連上 ComfyUI")
    if app.comfy.queue():
        raise ApiError(409, "busy", "ComfyUI 的佇列還有工作，請等它完成再製作 RefMod")
    if app.engine is not None:
        state = app.engine.tela() or {}
        if state.get("busy") and not state.get("parked"):
            raise ApiError(409, "busy", "tela 引擎正在忙，請稍後再試")


def _ascii(path: Path) -> Path:
    if not str(path).isascii():
        raise _missing("path_not_ascii", "tela 讀不了含中文的路徑，請把「資料存放位置」改到只有英文的路徑")
    return path


def make(app: Any, ref: dict, name: str, label: str, size: str) -> dict:
    """Checks everything and queues the task; result `{"file": "refmods/<name>.safetensors", "name": name}`."""
    if not isinstance(name, str) or not NAME.fullmatch(name) or re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", name):
        raise ApiError(400, "bad_field", "檔名只能用英文字母、數字、底線和連字號，1 到 60 個字，開頭要是字母或數字", {"field": "name"})
    if size not in SIZES:
        raise ApiError(400, "bad_field", "大小只能是 0.5mp、1.0mp 或 1.5mp", {"field": "size"})
    label = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(label or ""))).strip().lstrip("-").strip()
    if len(label) > 60:
        raise ApiError(400, "bad_field", "顯示名稱最多 60 個字", {"field": "label"})
    label = label or name
    if not isinstance(ref, dict) or ref.get("src") not in ("asset", "output"):
        raise ApiError(400, "bad_field", "請選一張圖片卡", {"field": "file"})
    picture = app.media.resolve(ref)
    if ff.kind_of(picture) != "image" or picture.suffix.lower() == ".gif":
        raise ApiError(415, "media_type", "RefMod 只能用圖片製作")
    models = _models(app)
    target = models / "refmods" / f"{name}.safetensors"
    if target.exists():
        raise ApiError(409, "exists", f"已經有名為 {name} 的 RefMod，不會覆蓋，請換一個檔名")
    exe = app.engine.exe() if app.engine is not None else None
    if exe is None or not Path(exe).is_file():
        raise _missing("engine_missing", "找不到 tela 引擎的程式檔，請先到「引擎」頁確認引擎可用")
    find_vae(models)
    _ascii(app.store.root)
    _idle(app)

    def work(ctx: Any) -> dict:
        if app.gate is None:
            return _bake(app, ctx, Path(exe), picture, models, target, name, label, size)
        with app.gate.render(ctx.cancelled, lambda text: None):
            _idle(app)                                    # the wait may have been long
            return _bake(app, ctx, Path(exe), picture, models, target, name, label, size)

    # one key for all: the link and the graphics card can serve one run only
    for task in app.tasks.list():
        if task["kind"] == "refmod" and task["state"] in ("queued", "running"):
            raise ApiError(409, "busy", "正在製作另一個 RefMod，請等它完成")
    return app.tasks.run("refmod", f"RefMod {label}", work, key=name)


def _bake(app: Any, ctx: Any, exe: Path, picture: Path, models: Path, target: Path, name: str, label: str, size: str) -> dict:
    vae = find_vae(models)
    copy = app.store.tmp(picture.suffix.lower())
    out = app.store.tmp(".safetensors")
    direct = vae.name.lower() == "vae" and str(vae).isascii()
    try:
        shutil.copyfile(picture, copy)
        ctx.progress(0.1)
        folder = vae.parent if direct else _link(app, vae).parent
        _run(app, [str(exe), "refmod", "--ref", f"{copy}:{size}", "--name", label, "--concept", "character",
                   "--models", str(_ascii(folder)), "-o", str(out)], ctx.cancelled)
        ctx.progress(0.9)
        _check(out)
        _place(app, out, target)
    finally:
        if not direct:
            clear_junction(app)
        for path in (copy, out):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                app.log.warn("refmod: a temporary file could not be removed")
    if app.catalog is not None:
        try:
            app.catalog.refresh()
        except ApiError as error:                         # the file is made; the list follows with the next refresh
            app.log.warn(f"refmod: the list of models was not refreshed: {error.code}")
        except Exception:
            app.log.exception("refmod: refreshing the catalog failed")
    return {"file": f"refmods/{name}.safetensors", "name": name}


def _run(app: Any, args: list[str], cancelled: Callable[[], bool]) -> None:
    """Runs the engine without a shell; cancel and the time limit end it with its children."""
    limit = float(app.tuning["refmod_s"])
    log = app.store.tmp(".log")
    try:
        with open(log, "wb") as sink:
            try:
                proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                                        cwd=str(Path(args[0]).parent), creationflags=ff.NO_WINDOW)
            except OSError as error:
                raise ApiError(502, "engine_error", "無法啟動 tela 引擎的程式") from error
            end = time.monotonic() + limit
            wait = threading.Event()
            try:
                while proc.poll() is None:
                    if cancelled():
                        raise Cancelled()
                    if time.monotonic() > end:
                        raise ApiError(504, "engine_timeout", f"製作超過 {limit:.0f} 秒沒有完成，已停止")
                    wait.wait(0.1)
            finally:
                if proc.poll() is None:
                    _end(proc)
        text = log.read_bytes()[-4000:].decode("utf-8", "replace")
        if proc.returncode != 0:
            app.log.error(f"refmod: exit code {proc.returncode}: {text[-1500:]}")
            raise ApiError(502, "engine_error", "tela 製作 RefMod 失敗" + _reason(text))
    finally:
        try:
            retry(lambda: log.unlink(missing_ok=True))
        except OSError:
            pass


def _end(proc: subprocess.Popen) -> None:
    """Ends the process we started, with the processes it started itself."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10, creationflags=ff.NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    proc.wait(10)


def _reason(text: str) -> str:
    from .security import public

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return f"：{public(lines[-1])[:300]}" if lines else ""


def _check(path: Path) -> None:
    """A safetensors file: 8 bytes length, then a JSON header."""
    try:
        with open(path, "rb") as file:
            length = int.from_bytes(file.read(8), "little")
            if 2 <= length <= 100_000_000 and length + 8 <= path.stat().st_size and isinstance(json.loads(file.read(length)), dict):
                return
    except (OSError, ValueError):
        pass
    raise ApiError(502, "engine_error", "tela 沒有產生可用的 RefMod 檔案")


def _place(app: Any, out: Path, target: Path) -> None:
    """Moves the result to its place; an existing file is never replaced."""
    folder = target.parent
    folder.mkdir(exist_ok=True)
    ensure_space(app, folder, out.stat().st_size)
    part = inside(folder, f"{target.name}.{os.getpid()}.part")
    try:
        shutil.copyfile(out, part)
        if os.name == "nt":
            os.rename(part, target)                       # fails when the name exists
        else:
            os.link(part, target)
    except FileExistsError:
        raise ApiError(409, "exists", "同名的 RefMod 剛剛出現了，不會覆蓋，請換一個檔名") from None
    finally:
        part.unlink(missing_ok=True)
