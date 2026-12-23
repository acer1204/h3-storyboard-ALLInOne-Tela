"""One job, several ComfyUI prompts: which block runs next, how records become results, how films are cut.

Pure helpers first, then `Runner`: the thread `jobs` that drives one job at a time. Every step is written to
the job file before the next one starts, so a restart continues from the stored state. ARCHITECTURE.md 8.3, 8.4.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .errors import ApiError, Cancelled
from .explain import explain
from .store import ensure_space, retry

STUDIO = "FeiHouEasyH3TelaStudio"
IN_ORDER = "顺序生成"                       # values of the plugin, never translated
BY_HAND = "手动设置"
PASSTHROUGH = "原片直出"
FPS = 24
OPEN = ("saved", "sent", "running")         # states of runs[] that still need an answer
COMFY_AWAY = ("comfy_offline", "comfy_timeout", "comfy_error")

LABELS = {"prepare": "讀取素材", "detect": "白模：找臉", "depth": "白模：畫深度圖", "assets": "整理素材",
          "render": "生成中", "save": "儲存結果", "loading": "載入模型中", "joining": "合併影片", "waiting": "等待中"}
_WORDS = (("解码视频", "解碼影片"), ("启动 tela", "啟動 tela"), ("编码提示词和参考素材", "編碼提示詞和參考素材"),
          ("视频", "影片"), ("帧", "幀"))
_STUDIO_NAME = re.compile(r"^[\w.-]+\.(?:mp4|jpg)$")


def now_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------- what a job consists of

def kind_of(draft: dict) -> str:
    if draft.get("ws") == "pack":
        return "pack"
    return "md" if str(((draft.get("form") or {}).get("md") or {}).get("text") or "").strip() else "single"


def make_plan(app: Any, draft: dict) -> dict:
    """What later steps must know about the film, kept in the job: the pack or the md rules may change."""
    kind = kind_of(draft)
    picks = (draft.get("film") or {}).get("picks")
    if kind == "single":
        return {"whole": False, "total": 0, "picks": [], "blocks": [], "hold": 0.0, "md_key": ""}
    if kind == "pack":
        if app.packs is None:
            raise ApiError(503, "not_found", "製作包功能沒有載入")
        shots = app.packs.get(draft["pack"]["id"])["shots"]
        blocks = [{"n": n, "id": str(s.get("id") or ""), "seconds": float(s.get("seconds") or 0)}
                  for n, s in enumerate(shots, 1)]
        whole, hold, key = False, 0.0, ""
    else:
        from . import md

        text = draft["form"]["md"]["text"]
        doc = md.parse(text)
        blocks = [{"n": b["n"], "start": b["start"], "end": b["end"], "lead": int(b.get("transition") or 0),
                   "follows": bool(b.get("continue") or b.get("relay")), "passthrough": bool(b.get("passthrough"))}
                  for b in doc["blocks"]]
        whole = draft["form"]["md"].get("render") != "blocks"
        hold, key = float(doc["header"].get("hold") or 0), md.key(text)
    numbers = [b["n"] for b in blocks]
    chosen = numbers if picks is None else sorted(set(picks) & set(numbers))
    return {"whole": whole, "total": len(blocks), "picks": chosen, "blocks": blocks, "hold": hold, "md_key": key}


def is_film(job: dict) -> bool:
    """True when every block is a run of its own."""
    return job["kind"] in ("md", "pack") and not job["plan"]["whole"]


def newest(job: dict) -> dict[int, dict]:
    """Block number -> its newest result."""
    return {r["block"]: r for r in job["results"] if isinstance(r["block"], int)}


def done_blocks(job: dict) -> list[int]:
    if job["kind"] == "single":
        return []
    picks = job["plan"]["picks"]
    if job["plan"]["whole"]:
        return list(picks) if job["results"] else []
    have = newest(job)
    return [n for n in picks if n in have]


def next_block(job: dict) -> int | None:
    """First picked block without a result; None = nothing left, or not a film."""
    if not is_film(job):
        return None
    have = newest(job)
    return next((n for n in job["plan"]["picks"] if n not in have), None)


def selection(start: str, numbers: str, total: int) -> list[int]:
    """The blocks a run with these values covers, the successors of the plugin included."""
    text = str(numbers or "").strip().rstrip("!").strip()
    chosen: set[int] = set()
    for part in re.split(r"[,，;；、\s]+", text):
        found = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if found:
            low, high = int(found[1]), int(found[2] or found[1])
            chosen.update(range(max(1, low), min(total, high) + 1))
    if start != BY_HAND:
        return list(range(min(chosen, default=1), total + 1))
    return sorted(chosen) or list(range(1, total + 1))


# ---------------------------------------------------------------- the md chain and its state file

def _last_run(job: dict) -> dict | None:
    return next((r for r in reversed(job["runs"]) if r["start"]), None)


def state_usable(job: dict, input_root: Path | None, block: int) -> bool:
    """Does the plugin still know the unfinished film, so that `block` continues its old series?"""
    last = _last_run(job)
    if input_root is None or last is None or not job["sent"]["md_text"]:
        return False
    from . import md

    print_ = md.fingerprint(job["sent"]["md_text"])
    path = Path(input_root) / "feihou_h3_motion" / f"{print_[:16]}.state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        picks = [int(n) for n in state.get("picks") or []]
        if state.get("done") or int(state.get("block") or 0) != block or state.get("fingerprint", print_) != print_:
            return False
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    return picks == (selection(BY_HAND, last["numbers"], job["plan"]["total"]) if last["start"] == BY_HAND else [])


def md_run(job: dict, input_root: Path | None) -> dict | None:
    """`run` for graph.build; None = a first start, everything comes from the draft."""
    if job["plan"]["whole"] or not (job["resumed"] or job["runs"]):
        return None
    from . import md

    plan, text = job["plan"], job["sent"]["md_text"]
    last, block = _last_run(job), next_block(job)
    if not text or last is None or block is None:       # stopped before anything was sent
        start, numbers = md.pick_values(plan["picks"], plan["total"])
        return {"md_text": md.with_job_line(job["draft"]["form"]["md"]["text"], job["id"]),
                "start": start, "numbers": numbers, "merge": False}
    if last["start"] != BY_HAND:
        return {"md_text": text, "start": IN_ORDER, "numbers": str(block), "merge": False}
    if state_usable(job, input_root, block):
        return {"md_text": text, "start": BY_HAND, "numbers": last["numbers"], "merge": False}
    have = newest(job)
    numbers = _ranges([n for n in plan["picks"] if n not in have])
    return {"md_text": text, "start": BY_HAND, "numbers": numbers, "merge": False}


def _ranges(numbers: list[int]) -> str:
    runs: list[list[int]] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def md_warnings(job: dict, input_root: Path | None) -> list[str]:
    """Said when a film is resumed and the plugin has forgotten its series."""
    block = next_block(job)
    if job["kind"] != "md" or block is None or _last_run(job) is None or state_usable(job, input_root, block):
        return []
    info = next((b for b in job["plan"]["blocks"] if b["n"] == block), {})
    out = []
    if info.get("follows"):
        out.append(f"第 {block} 塊不再接續上一塊的尾幀")
    if info.get("lead"):
        out.append(f"第 {block} 塊和上一塊之間的疊化會變成硬切")
    return out


def frozen(job: dict) -> dict:
    """The draft with the LoRA rows, trigger words and block texts that were really sent.

    Settings such as recipes may have changed since; a film must not change in the middle, and the md
    must stay the same byte for byte or the plugin starts a new one.
    """
    draft = json.loads(json.dumps(job["draft"]))
    sent = job["sent"]
    if not sent["prompt"]:
        return draft
    draft["loras"] = [{"on": True, "lora": r["lora"], "strength": r["strength"]} for r in sent["loras"]]
    draft.update(recipe="", must=False, triggers=False)
    if job["kind"] == "md":
        md_form = (studio_form(sent["prompt"]) or {}).get("md") or {}
        draft["form"]["md"]["edits"] = dict(md_form.get("edits") or {})
    return draft


def studio_id(graph: dict) -> str:
    return next((k for k, n in graph.items() if isinstance(n, dict) and n.get("class_type") == STUDIO), "2")


def studio_form(graph: dict) -> dict | None:
    try:
        form = json.loads(graph[studio_id(graph)]["inputs"]["studio"])
    except (KeyError, TypeError, ValueError):
        return None
    return form if isinstance(form, dict) else None


# ---------------------------------------------------------------- history entries and records

def outcome(entry: dict, prompt_id: str) -> dict:
    """What `/history/<id>` says: {state, records, cached, error, node, ended}."""
    if "outputs" not in entry and isinstance(entry.get(prompt_id), dict):
        entry = entry[prompt_id]
    status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
    out: dict[str, Any] = {"state": "done", "records": [], "cached": set(), "error": "", "ended": 0}
    interrupted = failed = False
    for message in status.get("messages") or []:
        if not (isinstance(message, (list, tuple)) and len(message) >= 2 and isinstance(message[1], dict)):
            continue
        name, data = message[0], message[1]
        if name == "execution_cached":
            out["cached"] = {str(n) for n in data.get("nodes") or []}
        elif name == "execution_interrupted":
            interrupted = True
        elif name == "execution_error":
            failed = True
            kind = str(data.get("exception_type") or "")
            text = str(data.get("exception_message") or "").strip()
            out["error"] = text if not kind or kind.endswith(("StudioError", "TelaError")) else f"{kind}: {text}"
        if name in ("execution_success", "execution_error", "execution_interrupted"):
            stamp = data.get("timestamp")
            out["ended"] = int(stamp) if isinstance(stamp, (int, float)) else 0
    for node in (entry.get("outputs") or {}).values():
        if isinstance(node, dict):
            out["records"] += [r for r in node.get("tela_studio") or [] if isinstance(r, dict)]
    if interrupted:
        out["state"] = "canceled"
    elif failed or status.get("status_str") == "error":
        out["state"] = "error"
    return out


def _num(value: Any, kind: type = int) -> Any:
    try:
        return kind(value)
    except (TypeError, ValueError, OverflowError):
        return kind(0)


def size_of(text: Any) -> tuple[int, int]:
    found = re.fullmatch(r"\s*(\d+)\s*[×xX*]\s*(\d+)\s*", str(text or ""))
    return (int(found[1]), int(found[2])) if found else (0, 0)


def make_result(record: dict, run: dict, index: int, seed: int) -> dict:
    """Result without its files."""
    md_part = record.get("md") if isinstance(record.get("md"), dict) else {}
    whole = bool(md_part.get("whole"))
    block: Any = record.get("block")
    if not isinstance(block, (int, str)) or block == "":
        block = run["block"]
    if not whole and isinstance(block, str) and block.isdigit():
        block = int(block)
    uid = str(record.get("uid") or "") or hashlib.sha256(f"{run['prompt_id']}:{index}".encode()).hexdigest()[:32]
    indexes = [n for n in md_part.get("indexes") or [] if isinstance(n, int)]
    return {"uid": uid, "block": block, "blocks": indexes if whole else None, "range": str(md_part.get("range") or ""),
            "mode": str(record.get("mode") or ""), "seed": _num(record.get("seed", seed)),
            "frames": _num(record.get("frames")), "seconds": _num(record.get("seconds"), float),
            "elapsed": _num(record.get("elapsed")), "size": str(record.get("size") or ""),
            "preset": str(record.get("preset") or ""), "time": now_ms(), "edited": bool(md_part.get("edited")),
            "video": None, "source": None, "white": None, "compare": None, "film": None,
            "saved": True, "bytes": 0, "head": "", "gone": False, "record": record, "prompt_id": run["prompt_id"]}


def file_head(path: Path) -> tuple[str, int]:
    """(sha256 of the first MiB, size): how a dropped file is recognised."""
    with open(path, "rb") as file:
        head = file.read(1 << 20)
        return hashlib.sha256(head).hexdigest(), os.fstat(file.fileno()).st_size


# ---------------------------------------------------------------- films

def join_mode(job: dict) -> str:
    """`plugin`, `own` or `none` for a job whose blocks are all there."""
    wanted = job["draft"]["film"].get("join") or "auto"
    if not is_film(job) or len(job["plan"]["picks"]) < 2 or wanted == "none":
        return "none"
    if job["kind"] == "pack" or job["resumed"]:
        return "own"
    decided = ((job["check"] or {}).get("film") or {}).get("join") or wanted
    return "plugin" if decided == "plugin" else "own"


def sound_mode(job: dict) -> str:
    """`keep`, `source` or `card:audio:N`."""
    wanted = str(job["draft"]["film"].get("sound") or "auto")
    if wanted != "auto":
        return wanted
    decided = str(((job["check"] or {}).get("film") or {}).get("sound") or "keep")
    return decided if decided == "source" and job["kind"] == "md" else "keep"


def source_ranges(job: dict, results: list[dict]) -> list[list[float]]:
    """Per result its piece of video 1 in seconds of the trimmed clip; may lie partly outside."""
    plan = job["plan"]
    info = {b["n"]: b for b in plan["blocks"]}
    runs = {r["prompt_id"]: r for r in job["runs"]}
    hold = round(plan["hold"] * FPS) / FPS
    out = []
    for result in results:
        block = info[result["block"]]
        run = runs.get(result.get("prompt_id", "")) or {}
        chosen = selection(run.get("start") or IN_ORDER, run.get("numbers") or "", plan["total"])
        after = next((n for n in chosen if n > block["n"]), None)
        held = info[after]["lead"] if after == block["n"] + 1 and not info[after]["passthrough"] else 0
        end = round(block["end"] * FPS) - held          # the plugin blends these frames into the next block
        start = end - result["frames"]                  # a crossfaded block starts early by its own lead
        out.append([start / FPS - hold, end / FPS - hold])
    return out


def film_results(job: dict) -> list[dict]:
    have = newest(job)
    return [have[n] for n in job["plan"]["picks"] if n in have]


def film_name(job: dict) -> str:
    name = job["title"] or job["draft"].get("title") or job["draft"]["form"]["md"].get("name") or "film"
    name = re.sub(r"\.(?:md|markdown|txt)$", "", str(name).strip(), flags=re.I)
    name = re.sub(r'[\x00-\x1f\\/:*?"<>|%\s]+', "_", name).strip("._ ")[:40].strip("._ ")
    return name or "film"


def _cut_audio(app: Any, path: Path, trim: list[float], cancelled: Callable[[], bool]) -> Path:
    """The trimmed part as WAV, so that everything outside of it is silence."""
    from . import ff

    out = app.store.tmp(".wav")
    source, stdin = ff.source(path)
    args = ["-ss", f"{max(0.0, trim[0]):.6f}"]
    if trim[1] > 0:
        args += ["-t", f"{max(0.0, trim[1] - trim[0]):.6f}"]
    ff.run(app, [*args, *source, "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", "-y", str(out)],
           stdin=stdin, timeout=1800, cancelled=cancelled)
    return out


def wants_source_sound(job: dict) -> bool:
    """True when the passes were rendered silent to get the sound of the inpainted clip afterwards (graph.sent_audio)."""
    sent = studio_form((job.get("sent") or {}).get("prompt") or {}) or {}
    return bool((sent.get("inpaint") or {}).get("on")) and sent.get("audio") == "none" and \
        job["draft"]["form"]["audio"] == "forced" and "video:1" in job["draft"]["cards"]


def add_source_sound(app: Any, job: dict, result: dict, cancelled: Callable[[], bool]) -> None:
    """Puts the matching piece of video 1's sound on a silent result, in place; the picture is not encoded again."""
    from . import ff, forms

    from . import video

    card, path = job["draft"]["cards"]["video:1"], app.media.resolve(result["video"])
    if video.probe(app, path)["has_audio"]:
        return                                              # a block with its own @sound
    length = result["frames"] / FPS
    begin, stop = forms.range_of(card)
    if not is_film(job):
        stop = float(card["info"].get("duration") or 0)     # the canvas may be read past the range (graph._fit_canvas)
    span = source_ranges(job, [result])[0] if is_film(job) else [0.0, length]
    start, end = begin + max(0.0, span[0]), begin + span[1]
    end = min(end, stop) if stop > 0 else end
    if end <= start:
        return
    wav, out = _cut_audio(app, app.media.resolve(card["file"]), [start, end], cancelled), path.with_name(f"{path.stem}.sound.part.mp4")
    try:
        source, stdin = ff.source(path)
        ensure_space(app, path.parent, path.stat().st_size * 2)
        ff.run(app, [*source, "-i", str(wav), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                     "-af", f"adelay={round(max(0.0, -span[0]) * 1000)}:all=1,apad", "-t", f"{length:.6f}",
                     "-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags", "-f", "mp4", "-y", str(out)],
               stdin=stdin, timeout=600, cancelled=cancelled)
        retry(lambda: os.replace(out, path))
    finally:
        for temp in (wav, out):
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def make_film(app: Any, job: dict, sound: str, out: Path, cancelled: Callable[[], bool],
              progress: Callable[[float], None]) -> dict:
    """Joins the newest result of every finished block into `out`. Returns Info."""
    from . import join

    results = film_results(job)
    if not results:
        raise ApiError(409, "wrong_state", "還沒有完成的分鏡可以合併")
    temps: list[Path] = []
    try:
        clips = [{"path": app.media.resolve(r["video"]), "seconds": None, "audio": None, "audio_range": None}
                 for r in results]
        info = {b["n"]: b for b in job["plan"]["blocks"]}
        if job["kind"] == "pack" and job["draft"]["film"].get("cut", True):
            for clip, result in zip(clips, results):
                seconds = info[result["block"]]["seconds"]
                clip["seconds"] = seconds if 0 < seconds < result["seconds"] + 1 else None
        song = None

        def audio_of(key: str) -> Path:
            card = job["draft"]["cards"].get(key)
            if not card:
                raise ApiError(422, "video1_missing" if key == "video:1" else "media_missing",
                               f"合併需要的素材 {key} 不在這個任務裡")
            path = app.media.resolve(card["file"])
            trim = [float(x) for x in card.get("trim") or [0, 0]]
            if trim[0] <= 0 and trim[1] <= 0:
                return path
            temps.append(_cut_audio(app, path, trim, cancelled))
            return temps[-1]

        if sound == "source":
            if job["kind"] != "md":
                raise ApiError(422, "bad_field", "製作包沒有影片 1 的原聲，請選保留各鏡頭的聲音", {"field": "film.sound"})
            path = audio_of("video:1")
            for clip, span in zip(clips, source_ranges(job, results)):
                clip["audio"], clip["audio_range"] = path, span
        elif sound.startswith("card:"):
            song = audio_of(sound[5:])
        made = next((r for r in results if r["preset"] != PASSTHROUGH), results[0])
        w, h = size_of(made["size"])
        ensure_space(app, out.parent, int(sum(r["bytes"] for r in results) * 1.5))
        return join.join(app, clips, out, w=w, h=h, crf=int(job["draft"]["form"]["output"]["crf"]), sound="keep",
                         song=song, cancelled=cancelled, progress=progress)
    finally:
        for path in temps:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


# ---------------------------------------------------------------- the thread `jobs`

class _Away(Exception):
    """ComfyUI cannot be asked now; the job waits."""


class _Failed(Exception):
    def __init__(self, error: dict):
        super().__init__(error["title"])
        self.error = error


def problem(code: str, title: str, advice: str = "", raw: str = "", block: Any = None) -> dict:
    return {"code": code, "title": title, "advice": advice, "raw": raw, "block": block}


class _Watch:
    """What the follower remembers between two looks at ComfyUI."""

    def __init__(self) -> None:
        self.pid = ""
        self.misses = 0
        self.next = 0.0
        self.grace_end = 0.0
        self.resync = False


class Runner:
    """Drives the queue. `jobs` owns the documents; this class owns the order of steps."""

    def __init__(self, app: Any, jobs: Any):
        self.app = app
        self.jobs = jobs
        self._cond = threading.Condition()
        self._events: collections.deque[tuple[str, dict]] = collections.deque(maxlen=4000)
        self._woken = False
        self._stop = False
        self._thread: threading.Thread | None = None
        self._current = ""                      # job whose events are wanted
        self._kicked: set[str] = set()          # prompt ids that reported their end
        self._resync = False
        self._quiet_since = 0.0
        self._tela_asked = 0.0
        self._previews = True
        self._crashes: collections.Counter[str] = collections.Counter()
        self._joins: dict[str, str] = {}        # job id -> task id of a running own join
        self._discover_lock = threading.Lock()
        self._sweep_until = 0.0                 # so long a late successor of an ended job is looked for

    # -- life

    def start(self) -> None:
        self._stop = False
        self._sweep_later()
        if self.app.comfy is not None:
            self.app.comfy.subscribe(self.on_event)
        self.app.bus.subscribe("task", self._task_news)
        self._thread = threading.Thread(target=self._loop, name="jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self.wake()
        if self._thread is not None:
            self._thread.join(15)

    def wake(self) -> None:
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    def _pause(self, seconds: float) -> None:
        with self._cond:
            if not self._woken and not self._stop:
                self._cond.wait(max(0.0, seconds))
            self._woken = False

    def _stopping(self) -> bool:
        return self._stop or self.app.stopping

    def on_event(self, kind: str, data: dict) -> None:
        """In the websocket thread: only notes the event."""
        if kind == "ws_open":
            self._resync = True
            self.wake()
            return
        current = self._current
        if not current or not isinstance(data, dict) or current not in (data.get("workflow"), data.get("workflow_id")):
            return
        if kind == "feihou_tela_studio_preview" and isinstance(data.get("file"), dict):
            if self._previews:
                self.jobs.live.offer(current, data["file"], {
                    "kind": "linear" if data.get("kind") == "linear" else "clear",
                    "step": _num(data.get("step")), "steps": _num(data.get("steps"))})
            else:
                self._note("feihou_tela_studio_preview", {**data, "wait": True})
            return
        self._note(kind, data)

    def _note(self, kind: str, data: dict) -> None:
        with self._cond:
            self._events.append((kind, data))
            self._woken = True
            self._cond.notify_all()

    # -- main loop

    def _loop(self) -> None:
        while not self._stopping():
            worked, job_id = False, ""
            try:
                self._look_after_joins()
                job_id = self.jobs.active_job()
                if job_id:
                    self._continue(job_id)
                    worked = True
                else:
                    job_id = self._choose()
                    if job_id:
                        worked = self._start(job_id)
                if job_id and not self.jobs.unfinished(job_id):
                    self._crashes.pop(job_id, None)
            except Cancelled:                   # the server stops
                worked = False
            except Exception as error:
                if self._cannot_store(error):   # keep the job and its render, look again after a pause
                    self.app.log.warn(f"jobs: writing failed ({job_id[:8]}): {type(error).__name__}")
                    self.app.bus.publish("notice", {"level": "error", "code": "disk_full", "text":
                                                    "任務紀錄無法寫入，請檢查磁碟空間；恢復後會自動繼續"}, "disk_full")
                    self._pause(self.app.tuning["queue_wait_s"])
                    continue
                self.app.log.exception(f"jobs: step failed ({job_id[:8]})")
                worked = False
                if job_id:
                    self._crashed(job_id)
            finally:
                self._current = ""
                self.jobs.live.clear()          # an event may have come after the job was closed
            try:
                self.jobs.flush()
            except Exception:
                self.app.log.exception("jobs: writing the index failed")
            if not worked:
                self._pause(self.app.tuning["queue_wait_s"])

    @staticmethod
    def _cannot_store(error: Exception) -> bool:
        return isinstance(error, OSError) or isinstance(error, ApiError) and error.code == "disk_full"

    def _crashed(self, job_id: str) -> None:
        """A bug: try again from the stored state, but not forever."""
        self._crashes[job_id] += 1
        if self._crashes[job_id] < 4:
            return
        self._crashes.pop(job_id, None)
        try:
            for run in self.jobs.snapshot(job_id)["runs"]:
                if run["state"] in OPEN:
                    self.app.comfy.cancel(run["prompt_id"])
        except Exception:
            self.app.log.exception("jobs: cleaning up after a failure")
        try:
            self.jobs.close(job_id, "error", problem("internal", "本程式處理這個任務時出錯",
                                                     "細節在伺服器紀錄檔。請再送一次；一再發生時請重新啟動本程式。"))
        except Exception:
            self.app.log.exception("jobs: closing a failed job")

    def _choose(self) -> str:
        """The first waiting job when ComfyUI is free for it, else ""."""
        job_id = self.jobs.head()
        if not job_id:
            if time.monotonic() < self._sweep_until:
                self._obstacle()
            return ""
        wait = self._obstacle()
        self.jobs.set_wait(job_id, wait)
        return "" if wait else job_id

    def _obstacle(self) -> str:
        comfy = self.app.comfy
        if comfy is None or not comfy.online:
            return "comfy_offline"
        try:
            items = comfy.queue()
        except ApiError:
            return "comfy_offline"
        foreign = False
        for item in items:
            foreign = True
            fate = self.jobs.orphan(item.workflow_id) if item.workflow_id else ""
            if fate == "cancel":                # a successor that slipped through a cancel
                try:
                    comfy.cancel(item.prompt_id)
                except ApiError:
                    pass
            elif fate == "attach":              # given up too early: it runs after all
                self.jobs.reattach(item.workflow_id)
        return "foreign" if foreign else ""

    def _sweep_later(self) -> None:
        self._sweep_until = time.monotonic() + 3 * self.app.tuning["chain_grace_s"]

    def _cancelled(self, job_id: str) -> bool:
        return self._stopping() or self.jobs.cancel_wanted(job_id)

    def _start(self, job_id: str) -> bool:
        gate = self.app.gate

        def away() -> bool:                     # canceled, or somebody moved another job to the front
            return self._stopping() or self.jobs.head() != job_id

        def waiting(_text: str) -> None:
            self.jobs.set_wait(job_id, "llm" if gate.llm_active() else "foreign")

        try:
            with gate.render(away, waiting):
                wait = self._obstacle()
                if wait:
                    self.jobs.set_wait(job_id, wait)
                    return False
                if away() or not self.jobs.begin(job_id):
                    return True
                self._events.clear()            # nothing of an earlier try of the same job
                self._current = job_id
                try:
                    if not self._prepare(job_id):
                        return False
                except Cancelled:
                    if not self._stopping():
                        self.jobs.close(job_id, "canceled")
                    return True
                except _Failed as failure:
                    self.jobs.close(job_id, "error", failure.error)
                    return True
                self._follow(job_id, resync=False)
        except Cancelled:
            return True
        self._finish_film(job_id)
        return True

    def _continue(self, job_id: str) -> None:
        """A job that was active when we stopped, or that was found running again."""
        state = self.jobs.snapshot(job_id)["state"]
        if state == "preparing":                # nothing was sent yet
            self.jobs.back_to_queue(job_id, "")
            return
        if state != "joining":
            with self.app.gate.render(self._stopping, lambda _text: None, force=True):
                self._current = job_id
                self._follow(job_id, resync=True)
        self._finish_film(job_id)

    # -- preparing

    def _prepare(self, job_id: str) -> bool:
        """False = put back into the queue. True = a run was sent, found, or nothing is left to run."""
        jobs, app = self.jobs, self.app

        def cancelled() -> bool:
            return self._cancelled(job_id)

        jobs.progress(job_id, new=True, state="prepare", label="準備送出")
        try:
            if jobs.snapshot(job_id)["runs"]:
                self.discover(job_id)
                job = jobs.snapshot(job_id)
                if any(r["state"] in OPEN for r in job["runs"]) or (is_film(job) and next_block(job) is None):
                    jobs.set_state(job_id, "running")
                    return True
            job = jobs.snapshot(job_id)
            from . import preflight

            draft = frozen(job)
            check = preflight.run(app, draft)
            blocking = [i for i in check["issues"] if i["level"] == "block"]
            unknown = ((app.comfy.status or {}).get("tela") or {}).get("state") == "unknown"
            if any(i["code"] == "comfy_offline" or (i["code"] == "engine_missing" and unknown) for i in blocking):
                raise _Away
            if blocking:
                first = blocking[0]
                more = "" if len(blocking) == 1 else "其他問題：" + "；".join(i["text"] for i in blocking[1:6])
                raise _Failed(problem(first["code"], first["text"], more, "", first.get("block")))
            if cancelled():
                raise Cancelled()
            pack = self._prepare_pack(job, check) if job["kind"] == "pack" else None
            with jobs.edit(job_id) as doc:
                doc["check"] = check
                if pack:
                    doc["sent"]["pack"] = pack
            job = jobs.snapshot(job_id)
            self._send(job_id, job, draft, first=True)
            return True
        except _Away:
            jobs.back_to_queue(job_id, "comfy_offline")
            return False
        except ApiError as error:
            if error.code == "disk_full" and jobs.snapshot(job_id)["state"] != "preparing":
                raise                           # the run may be on its way already: never give it up
            if error.code in COMFY_AWAY and not (error.code == "comfy_error" and app.comfy.online):
                jobs.back_to_queue(job_id, "comfy_offline")
                return False
            raise _Failed(self._api_problem(error)) from error

    def _api_problem(self, error: ApiError) -> dict:
        issues = error.details.get("issues") if isinstance(error.details, dict) else None
        advice = "；".join(str(i.get("text") or "") for i in issues[:6]) if isinstance(issues, list) else ""
        if error.code == "comfy_error":
            told = explain(error.message)
            if told["code"] != "unknown":
                return {**told, "block": None}
        return problem(error.code, error.message, advice)

    def _prepare_pack(self, job: dict, check: dict) -> dict:
        """A snapshot of our own: another job may prepare the same pack in the meantime."""
        settings = job["draft"]["pack"]
        words = job["sent"]["triggers"] if job["sent"]["prompt"] else str(check.get("triggers") or "")
        cut = [next_block(job)] if self.jobs.pack_touched(job["id"]) else []
        before = self.app.packs.get(settings["id"])["shots"]
        pack = self.app.packs.prepare(settings["id"], settings.get("lang") or "zh", settings.get("transitions") or {},
                                      words=words, picks=list(job["plan"]["picks"]), cut=[n for n in cut if n])
        # the page may also have been read again before this run: then the numbers in the plan mean other shots
        if pack["shots"] != before or [s["id"] for s in pack["shots"]] != [b["id"] for b in job["plan"]["blocks"]]:
            raise ApiError(422, "pack_invalid", "製作包的網頁改過了，請看過新的分鏡再生成")
        made = pack.get("prepared") or {}
        if not made.get("package_id"):
            raise ApiError(422, "pack_invalid", "製作包準備失敗，請重新匯入")
        return {"package_id": made["package_id"], "key": made.get("key") or "", "total": int(made.get("total") or 0)}

    def _send(self, job_id: str, job: dict, draft: dict, *, first: bool) -> None:
        """Builds the graph of the next run, copies its media and posts it."""
        from . import graph

        app, jobs, plan = self.app, self.jobs, job["plan"]
        block = next_block(job) if is_film(job) else None
        if job["kind"] == "pack":
            app.packs.used_by(job["draft"]["pack"]["id"], job_id)
            run: dict | None = {"package_id": job["sent"]["pack"]["package_id"], "shot": block}
        elif job["kind"] == "md":
            run = md_run(job, app.cfg.input_root)
        else:
            run = None
        built = graph.build(app, draft, job["check"], job_id=job_id, seed=job["seed"], run=run)
        for asset_id in built.assets:
            if self._cancelled(job_id):
                raise Cancelled()
            app.comfy.ensure_input(asset_id, lambda: self._cancelled(job_id))
        start = numbers = ""
        if job["kind"] == "md":
            md_form = (studio_form(built.prompt) or {}).get("md") or {}
            start, numbers = str(md_form.get("start") or IN_ORDER), str(md_form.get("numbers") or "")
            if not plan["whole"] and block is None:
                block = selection(start, numbers, plan["total"])[0]
        elif job["kind"] == "pack":
            start, numbers = BY_HAND, str(block)
        prompt_id = str(uuid.uuid4())
        with jobs.edit(job_id) as doc:
            if doc["cancel"] or self._stopping():
                raise Cancelled()
            if first or not doc["sent"]["prompt"]:
                doc["sent"].update(
                    md_text=built.md_text, triggers=built.triggers, profile=built.profile, hash=built.hash,
                    loras=[{"lora": r["lora"], "strength": r["strength"]} for r in built.loras
                           if r.get("from") != "preset"])
            doc["sent"]["prompt"] = built.prompt
            doc["runs"].append({"prompt_id": prompt_id, "block": block, "start": start, "numbers": numbers,
                                "state": "saved", "created": now_ms(), "ended": None})
            if doc["state"] == "preparing":
                doc["state"] = "submitting"
        jobs.remember_profile(built.profile)
        self._fresh_run(job_id, block)
        self._post(job_id, prompt_id, graph.body(built, job_id=job_id, prompt_id=prompt_id,
                                                 client_id=app.comfy.client_id), block)

    def _post(self, job_id: str, prompt_id: str, body: dict, block: Any) -> None:
        """After this the run is `sent`, refused, or still `saved` when nobody knows whether it arrived."""
        from .comfy import SubmitError

        try:
            self.app.comfy.submit(body)
        except SubmitError as error:
            if not error.definite:
                self.app.log.warn(f"jobs: no answer for {prompt_id[:8]}, looking it up")
                return
            if not error.node_errors and error.code in ("comfy_offline", "comfy_timeout"):
                with self.jobs.edit(job_id) as doc:         # ComfyUI is closed: nothing was sent
                    doc["runs"] = [r for r in doc["runs"] if r["prompt_id"] != prompt_id]
                raise _Away from error
            if error.node_errors:               # ComfyUI may run the rest of the graph: stop it
                try:
                    self.app.comfy.cancel(prompt_id)
                except ApiError:
                    pass
            self._run_state(job_id, prompt_id, "error")
            told = explain(str(getattr(error, "message", "") or error))
            if told["code"] == "unknown":
                told["title"] = "ComfyUI 拒絕了這個工作"
            raise _Failed({**told, "block": block}) from error
        except ApiError as error:
            self.app.log.warn(f"jobs: sending {prompt_id[:8]}: {error.code}, looking it up")
            return
        self._run_state(job_id, prompt_id, "sent")

    def _run_state(self, job_id: str, prompt_id: str, state: str) -> None:
        with self.jobs.edit(job_id) as doc:
            for run in doc["runs"]:
                if run["prompt_id"] == prompt_id and run["state"] in OPEN:
                    run["state"] = state
                    if state not in OPEN:
                        run["ended"] = now_ms()
            if state in ("sent", "running") and doc["state"] == "submitting":
                doc["state"], doc["wait"] = "running", ""

    def _fresh_run(self, job_id: str, block: Any) -> None:
        self.jobs.live.clear()
        self._quiet_since = time.monotonic()
        prefs = self.app.settings.get("prefs") if self.app.settings is not None else None
        self._previews = not isinstance(prefs, dict) or prefs.get("preview") is not False
        self.jobs.progress(job_id, new=True, state="prepare", label="等待 ComfyUI 開始", block=block)

    # -- following

    def _follow(self, job_id: str, *, resync: bool) -> None:
        """Until the job has ended or only the join is left."""
        watch = _Watch()
        watch.resync = resync
        if resync:
            self._quiet_since = time.monotonic()
            self.jobs.progress(job_id, new=True, state="prepare", label="重新連接這個任務",
                               block=next_block(self.jobs.snapshot(job_id)))
        while not self._stopping():
            pause = 0.0
            try:
                self._drain(job_id)
                if self._resync:
                    self._resync, watch.resync = False, True
                if self.jobs.cancel_wanted(job_id):
                    self._cancel_live(job_id, watch.resync)
                    return
                if watch.resync:
                    self.discover(job_id)
                    watch.resync = False
                job = self.jobs.snapshot(job_id)
                run = next((r for r in job["runs"] if r["state"] in OPEN), None)
                if run is not None:
                    pause = self._look(job_id, run, watch)
                    self._loading(job_id)
                else:
                    if self._advance(job_id, job, watch):
                        return
                    pause = self.app.tuning["chain_poll_s"]
                self.jobs.set_wait(job_id, "")
            except _Failed as failure:
                self.jobs.close(job_id, "error", failure.error)
                return
            except Cancelled:
                continue                        # the flag is read at the top
            except _Away:
                self.jobs.set_wait(job_id, "comfy_offline")
                watch.resync = True
                pause = self.app.tuning["job_poll_s"]
            except ApiError as error:
                if error.code == "disk_full":
                    raise
                if error.code not in COMFY_AWAY:
                    self.jobs.close(job_id, "error", self._api_problem(error))
                    return
                self.jobs.set_wait(job_id, "comfy_offline")
                watch.resync = True
                pause = self.app.tuning["job_poll_s"]
            self.jobs.publish_progress(job_id)
            if pause > 0:
                self._pause(min(pause, 0.5) if self.jobs.progress_due(job_id) else pause)

    def _drain(self, job_id: str) -> None:
        while True:
            with self._cond:
                if not self._events:
                    return
                kind, data = self._events.popleft()
            self._event(job_id, kind, data)

    def _event(self, job_id: str, kind: str, data: dict) -> None:
        jobs = self.jobs
        if job_id not in (data.get("workflow"), data.get("workflow_id")):
            return                              # left over from the job before
        self._quiet_since = time.monotonic()
        if kind == "feihou_tela_studio_state":
            state = str(data.get("state") or "")
            if state not in LABELS or state in ("loading", "joining", "waiting"):
                return
            detail = str(data.get("detail") or "")
            for old, new in _WORDS:
                detail = detail.replace(old, new)
            sub, overall = data.get("sub"), data.get("overall")
            jobs.progress(job_id, state=state, label=LABELS[state], detail=detail,
                          sub=min(1.0, max(0.0, float(sub))) if isinstance(sub, (int, float)) else None,
                          overall=min(1.0, max(0.0, float(overall))) if isinstance(overall, (int, float)) else 0.0,
                          step=_num(data.get("step")), steps=_num(data.get("steps")))
            if state == "save":
                jobs.preview_state(job_id, "unsupported", only_if="none")
        elif kind == "feihou_tela_studio_preview":
            jobs.preview_state(job_id, "wait" if self._previews else "none", only_if="none")
        elif kind == "feihou_tela_studio_white":
            file = data.get("record")
            if isinstance(file, dict):
                copy = self._studio_copy(job_id, file)
                if copy:
                    jobs.progress(job_id, white=copy)
        elif kind == "execution_start":
            prompt_id = str(data.get("prompt_id") or "")
            if prompt_id:
                self._add_runs(job_id, [prompt_id])
                self._run_state(job_id, prompt_id, "running")
        elif kind in ("execution_success", "execution_error", "execution_interrupted") or (
                kind == "executing" and data.get("node") is None):
            if data.get("prompt_id"):
                self._kicked.add(str(data["prompt_id"]))

    def _add_runs(self, job_id: str, ids: list[str]) -> bool:
        """Successors the plugin queued. They inherit the selection of the run before."""
        known = {r["prompt_id"] for r in self.jobs.snapshot(job_id)["runs"]}
        if all(i in known for i in ids):
            return False
        with self.jobs.edit(job_id) as doc:
            place = 0
            for prompt_id in ids:
                at = next((i for i, r in enumerate(doc["runs"]) if r["prompt_id"] == prompt_id), None)
                if at is not None:
                    place = max(place, at + 1)
                    continue
                if not place:                   # older than nothing we know: it belongs to the newest start
                    place = len(doc["runs"])
                before = doc["runs"][place - 1] if place else {"start": "", "numbers": "", "block": None}
                block = None
                if is_film(doc) and isinstance(before["block"], int):
                    chosen = selection(before["start"], before["numbers"], doc["plan"]["total"])
                    block = next((n for n in chosen if n > before["block"]), None)
                doc["runs"].insert(place, {"prompt_id": prompt_id, "block": block, "start": before["start"],
                                           "numbers": before["numbers"], "state": "sent", "created": now_ms(), "ended": None})
                place += 1
        run = next((r for r in self.jobs.snapshot(job_id)["runs"] if r["state"] in OPEN), None)
        if run is not None and job_id == self._current:
            self._fresh_run(job_id, run["block"])
        return True

    def discover(self, job_id: str) -> None:
        """Asks ComfyUI for every prompt of this job and reads the finished ones. ApiError when it is away."""
        with self._discover_lock:
            ids = self.app.comfy.find(job_id)
            self._add_runs(job_id, ids)
            for run in self.jobs.snapshot(job_id)["runs"]:
                if run["state"] == "done" or run["prompt_id"] not in ids:
                    continue
                entry = self.app.comfy.history(run["prompt_id"])
                if run["state"] not in OPEN:            # given up too early: it still runs, or it finished after all
                    if entry and outcome(entry, run["prompt_id"])["state"] != "done":
                        continue
                    self._reopen(job_id, run["prompt_id"])
                if entry:
                    self._take(job_id, run, entry)
                elif run["state"] == "saved":
                    self._run_state(job_id, run["prompt_id"], "sent")

    def _reopen(self, job_id: str, prompt_id: str) -> None:
        with self.jobs.edit(job_id) as doc:
            for run in doc["runs"]:
                if run["prompt_id"] == prompt_id and run["state"] not in (*OPEN, "done"):
                    run["state"], run["ended"] = "sent", None

    def _look(self, job_id: str, run: dict, watch: _Watch) -> float:
        """One look at an open run. Returns the time until the next one is due."""
        poll = self.app.tuning["job_poll_s"]
        comfy, prompt_id = self.app.comfy, run["prompt_id"]
        if watch.pid != prompt_id:
            watch.pid, watch.misses, watch.next = prompt_id, 0, 0.0
        kicked = prompt_id in self._kicked
        now = time.monotonic()
        if not kicked and now < watch.next:
            return watch.next - now
        self._kicked.discard(prompt_id)
        watch.next = now + poll
        watch.grace_end = 0.0
        if kicked:
            entry = comfy.history(prompt_id)
            if entry:
                self._take(job_id, run, entry)
                return 0.0
        for item in comfy.queue():
            if item.prompt_id == prompt_id:
                watch.misses = 0
                wanted = "running" if item.running else "sent"
                if run["state"] != wanted:
                    self._run_state(job_id, prompt_id, wanted)
                return poll
        entry = comfy.history(prompt_id)        # read last: it may have ended since the look at the queue
        if entry:
            self._take(job_id, run, entry)
            return 0.0
        watch.misses += 1
        if watch.misses < self.app.tuning["miss_limit"]:
            return poll
        if self._add_runs(job_id, comfy.find(job_id)):
            watch.misses = 0
            return 0.0
        entry = comfy.history(prompt_id)
        if entry:
            self._take(job_id, run, entry)
            return 0.0
        self._run_state(job_id, prompt_id, "error")
        self._sweep_later()
        never = run["state"] == "saved"
        raise _Failed(problem("lost", "ComfyUI 沒有收到這個工作" if never else "ComfyUI 已經沒有這個工作",
                              "可能是 ComfyUI 重新啟動或清空了佇列。" + (
                                  "按「續跑」從沒完成的分鏡繼續。" if is_film(self.jobs.snapshot(job_id)) else "請再送一次。"),
                              "", run["block"]))

    def _advance(self, job_id: str, job: dict, watch: _Watch) -> bool:
        """No run is open: the job is complete, or its next block must come. True = nothing left to follow."""
        last = job["runs"][-1] if job["runs"] else None
        if last is None:
            self.jobs.back_to_queue(job_id, "")
            return True
        left = next_block(job)
        complete = (is_film(job) and left is None) or (not is_film(job) and bool(job["results"]))
        if not complete:
            if last["state"] == "canceled":
                self.jobs.close(job_id, "canceled")
                return True
            if last["state"] == "error":
                error = job["error"] or problem("unknown", "執行失敗", "請再送一次。", "", last["block"])
                self.jobs.close(job_id, "error", error)
                return True
            if not is_film(job):
                raise _Failed(problem("no_result", "ComfyUI 說已完成，但沒有影片",
                                      "看 ComfyUI 視窗的訊息後再送一次。", "", last["block"]))
            if job["kind"] == "pack":
                self._send(job_id, job, frozen(job), first=False)
                return False
            return self._await_successor(job_id, job, last, watch)
        mode = join_mode(job)
        if mode == "plugin":
            if self._plugin_film(job_id, job):
                self.jobs.close(job_id, "done")
                return True
            self.app.log.warn(f"jobs: the plugin made no film for {job_id[:8]}, joining it ourselves")
        if mode == "none":
            self.jobs.close(job_id, "done")
            return True
        with self.jobs.edit(job_id) as doc:
            doc["state"], doc["wait"] = "joining", ""
            doc["film"].update(state="wait", by="own", error="")
        return True

    def _await_successor(self, job_id: str, job: dict, last: dict, watch: _Watch) -> bool:
        """The plugin queues the next block shortly after the history entry of the one before."""
        now, tuning = time.monotonic(), self.app.tuning
        newest_ = job["results"][-1] if job["results"] else None
        part = (newest_["record"].get("md") or {}) if newest_ and newest_["prompt_id"] == last["prompt_id"] else {}
        over = bool(part.get("is_last"))        # the plugin will queue nothing more
        if not watch.grace_end:
            watch.grace_end = now + (0 if over else tuning["chain_grace_s"])
        ids = [i.prompt_id for i in self.app.comfy.queue() if i.workflow_id == job_id]
        if ids and self._add_runs(job_id, ids):
            watch.grace_end = 0.0
            return False
        if now < watch.grace_end:
            return False
        if self._add_runs(job_id, self.app.comfy.find(job_id)):
            watch.grace_end, watch.resync = 0.0, True
            return False
        block = next_block(job)
        self._sweep_later()
        raise _Failed(problem("chain_broken", f"第 {block} 塊沒有接著執行",
                              "已完成的分鏡都保留。按「續跑」從這一塊繼續。", "", block))

    def _loading(self, job_id: str) -> None:
        """No event is sent while tela loads its weights (T9)."""
        now, tuning = time.monotonic(), self.app.tuning
        if self.jobs.progress_state(job_id) not in ("prepare", "assets"):
            return
        if now - self._quiet_since < tuning["loading_quiet_s"] or now - self._tela_asked < min(
                tuning["monitor_active_s"], tuning["loading_quiet_s"]):
            return
        self._tela_asked = now
        try:
            tela = self.app.engine.tela() if self.app.engine is not None else None
        except ApiError:
            return
        run = next((r for r in self.jobs.snapshot(job_id)["runs"] if r["state"] in OPEN), None)
        if tela and run and run["state"] == "running" and (not tela.get("running") or not tela.get("busy")):
            self.jobs.progress(job_id, state="loading", label=LABELS["loading"], detail="", sub=None)
            if not self.jobs.snapshot(job_id)["loaded_model"]:
                with self.jobs.edit(job_id) as doc:
                    doc["loaded_model"] = True

    # -- results

    def _take(self, job_id: str, run: dict, entry: dict) -> None:
        """A run has ended: stores its records and its state."""
        got = outcome(entry, run["prompt_id"])
        job = self.jobs.snapshot(job_id)
        known = {r["uid"] for r in job["results"]}
        results = []
        reused = ""
        if got["state"] == "done" and job["kind"] == "single":
            origin = self._origin(job, got)
            if origin is not None:
                reused, results = self._reuse(job, run, origin)
        if not results:
            for index, record in enumerate(got["records"]):
                result = make_result(record, run, index, job["seed"])
                if result["uid"] not in known:
                    results.append(self._with_files(job_id, result))
        added = []
        with self.jobs.edit(job_id) as doc:
            mine = next((r for r in doc["runs"] if r["prompt_id"] == run["prompt_id"]), None)
            if mine is None or mine["state"] not in OPEN:
                return                          # somebody else was faster (resume route)
            have = {r["uid"] for r in doc["results"]}
            added = [r for r in results if r["uid"] not in have]
            doc["results"] += added
            mine["state"], mine["ended"] = got["state"], got["ended"] or now_ms()
            mine["ended"] = max(mine["ended"], mine["created"])
            if added and added[-1]["block"] is not None:
                mine["block"] = added[-1]["block"]
            if got["state"] == "done" and self._was_cached(doc, got) and doc["kind"] == "single":
                doc["reused_from"] = reused
                doc["cached"] = True
            if got["state"] == "error":
                doc["error"] = {**explain(got["error"]), "block": mine["block"]}
            if doc["state"] == "submitting":
                doc["state"] = "running"
        for result in added:
            self.app.bus.publish("result", {"id": job_id, "result": result}, result["uid"])
        if added:
            self.app.bus.publish("media", {}, "media")

    @staticmethod
    def _was_cached(job: dict, got: dict) -> bool:
        return studio_id(job["sent"]["prompt"]) in got["cached"]

    def _origin(self, job: dict, got: dict) -> dict | None:
        """The job whose result ComfyUI answered from its cache."""
        if not self._was_cached(job, got):
            return None
        found = ""
        for record in got["records"]:
            found = found or self.jobs.uid_owner(str(record.get("uid") or ""), job["id"])
        found = found or self.jobs.same_hash(job["sent"]["hash"], skip=job["id"])
        try:
            return self.jobs.snapshot(found) if found else None
        except ApiError:
            return None

    def _reuse(self, job: dict, run: dict, origin: dict) -> tuple[str, list[dict]]:
        results = []
        for old in origin["results"]:
            new = json.loads(json.dumps(old))
            new["prompt_id"] = run["prompt_id"]
            for key in ("video", "source", "white"):
                if new[key] and new[key]["src"] == "store":
                    new[key] = self.jobs.link_store(job["id"], new[key]) or new[key]
            results.append(new)
        return origin["id"], results

    def _with_files(self, job_id: str, result: dict) -> dict:
        """Turns the plugin's file names into FileRefs; previews are copied, the plugin keeps only 120."""
        record = result["record"]
        for key in ("video", "source", "white", "compare", "film"):
            file = record.get(key)
            if not isinstance(file, dict) or not file.get("filename"):
                continue
            if file.get("type") == "output" and self.app.cfg.media_root is not None:
                try:
                    result[key] = self.app.media.ref_output(str(file["filename"]), str(file.get("subfolder") or ""))
                except ApiError:
                    result[key] = None
            else:
                result[key] = self._studio_copy(job_id, file)
        if result["video"] is None:
            name = re.sub(r"[^\w.-]", "_", str((record.get("video") or {}).get("filename") or "missing.mp4"))
            result["video"], result["gone"] = {"src": "store", "path": f"jobs/{job_id}/{name}"}, True
        elif result["preset"] != PASSTHROUGH:
            job = self.jobs.snapshot(job_id)
            if wants_source_sound(job):
                try:
                    add_source_sound(self.app, job, result, lambda: self._stopping())
                except (ApiError, Cancelled, OSError) as error:
                    result["note"] = "貼回原片聲音失敗，這個結果沒有聲音"
                    self.app.log.warn(f"source sound: {getattr(error, 'message', '') or error}")
        result["saved"] = result["video"]["src"] == "output" or (record.get("video") or {}).get("type") == "output"
        try:
            result["head"], result["bytes"] = file_head(self.app.media.resolve(result["video"]))
        except (ApiError, OSError):
            result["gone"] = True
        return result

    def _studio_copy(self, job_id: str, file: dict) -> dict | None:
        """Copies a file of ComfyUI into store/jobs/<id>/. None when it is gone."""
        original = str(file.get("filename") or "")
        name = re.sub(r"[^\w.-]", "_", original)
        if not _STUDIO_NAME.match(name) or name.startswith("."):
            return None
        target = self.app.store.path("store", "jobs", job_id, name)
        ref = {"src": "store", "path": f"jobs/{job_id}/{name}"}
        if target.is_file() and target.stat().st_size:
            return ref
        for attempt in range(3):
            part = target.with_name(f"{name}.{uuid.uuid4().hex[:8]}.part")
            try:
                ensure_space(self.app, target.parent, 0)
                size = 0
                with open(part, "wb") as out:
                    for chunk in self.app.comfy.fetch({"filename": original, "subfolder": str(file.get("subfolder") or ""),
                                                       "type": str(file.get("type") or "studio")}):
                        out.write(chunk)
                        size += len(chunk)
                if size:
                    os.replace(part, target)
                    return ref
            except (ApiError, OSError) as error:
                code = getattr(error, "code", "") or type(error).__name__
                self.app.log.warn(f"jobs: copy of a preview failed ({code})")
                if getattr(error, "status", 0) == 404 or code == "disk_full":
                    if code == "disk_full":
                        self.app.bus.publish("notice", {"level": "error", "code": "disk_full", "text": str(error)})
                    return None
            finally:
                part.unlink(missing_ok=True)
            time.sleep(0.2 * (attempt + 1))
        return None

    def _plugin_film(self, job_id: str, job: dict) -> bool:
        ref = next((r["film"] for r in reversed(job["results"]) if r["film"]), None)
        if ref is None:
            return False
        try:
            head, size = file_head(self.app.media.resolve(ref))
        except (ApiError, OSError):
            return False
        with self.jobs.edit(job_id) as doc:
            doc["film"].update(state="done", by="plugin", file=ref, head=head, bytes=size, task="", error="")
        return True

    # -- cancel

    def _cancel_live(self, job_id: str, lost_sight: bool) -> None:
        """Stops the running prompt and a successor that may just be appearing, then closes the job."""
        comfy, tuning = self.app.comfy, self.app.tuning
        self.jobs.progress(job_id, state="waiting", label="正在取消", detail="", sub=None)
        self.jobs.publish_progress(job_id, force=True)
        quiet_since = away_since = 0.0          # no prompt of this job since; ComfyUI away since
        while not self._stopping():
            job = self.jobs.snapshot(job_id)
            known = {r["prompt_id"] for r in job["runs"]}
            unsure = any(r["state"] == "saved" for r in job["runs"])
            try:
                live = [i.prompt_id for i in comfy.queue() if i.workflow_id == job_id or i.prompt_id in known]
                self._add_runs(job_id, live)
                for prompt_id in live:
                    comfy.cancel(prompt_id)
                for run in self.jobs.snapshot(job_id)["runs"]:
                    if run["state"] in OPEN and run["prompt_id"] not in live:
                        entry = comfy.history(run["prompt_id"])
                        if entry:
                            self._take(job_id, run, entry)
                if lost_sight:                  # blocks that finished while we were away keep their results
                    self.discover(job_id)
                    lost_sight = False
                self.jobs.set_wait(job_id, "")
                away_since = 0.0
            except ApiError as error:
                if error.code not in COMFY_AWAY:
                    raise
                self.jobs.set_wait(job_id, "comfy_offline")
                quiet_since = 0.0
                away_since = away_since or time.monotonic()
                if time.monotonic() - away_since > 3 * tuning["chain_grace_s"]:
                    break                       # ComfyUI was closed; `orphan` catches what is left if it returns
                self._pause(tuning["job_poll_s"])
                continue
            now = time.monotonic()
            quiet_since = 0.0 if live else quiet_since or now
            # A successor may just be on its way, and so may a POST whose answer was lost: an event makes us
            # look at once, but only quiet time ends the wait.
            looks = 4 if unsure else 2 if is_film(job) else 1
            if quiet_since and now - quiet_since >= looks * tuning["chain_poll_s"]:
                break
            self._pause(tuning["chain_poll_s"])
        if self._stopping():
            return
        self._sweep_later()
        with self.jobs.edit(job_id) as doc:
            for run in doc["runs"]:
                if run["state"] in OPEN:
                    run["state"], run["ended"] = "canceled", now_ms()
        job = self.jobs.snapshot(job_id)
        if job["results"] and not is_film(job):
            self.jobs.close(job_id, "done")     # it was finished before the cancel arrived
        elif is_film(job) and next_block(job) is None:
            mode = join_mode(job)
            if mode != "none" and not (mode == "plugin" and self._plugin_film(job_id, job)):
                with self.jobs.edit(job_id) as doc:
                    doc["film"].update(state="error", by="own", error="canceled")
            self.jobs.close(job_id, "done")
        else:
            self.jobs.close(job_id, "canceled")

    # -- own join

    def _finish_film(self, job_id: str) -> None:
        """Second half of a film job: waits for the join. The GPU is free meanwhile."""
        try:
            job = self.jobs.snapshot(job_id)
        except ApiError:
            return
        if job["state"] != "joining" or self._stopping():
            return
        self.jobs.live.clear()
        self.jobs.progress(job_id, new=True, state="joining", label=LABELS["joining"])
        try:
            if job["cancel"]:
                raise Cancelled()
            task = self.start_join(job_id, sound_mode(job))
            while not self._stopping():
                state = self.app.tasks.get(task["id"])
                if state["state"] in ("done", "error", "canceled"):
                    break
                done = state.get("done")
                self.jobs.progress(job_id, overall=float(done or 0), sub=float(done or 0))
                self.jobs.publish_progress(job_id)
                self._pause(0.3)
        except (ApiError, Cancelled) as error:
            with self.jobs.edit(job_id) as doc:
                doc["film"].update(state="error", by="own", error=getattr(error, "message", "canceled"))
        if self._stopping():
            return
        with self.jobs.edit(job_id) as doc:
            if doc["film"]["state"] in ("wait", "run"):         # the task ended before our function ran
                doc["film"].update(state="error", error="canceled")
        self._joins.pop(job_id, None)
        self.jobs.close(job_id, "done")

    def start_join(self, job_id: str, sound: str) -> dict:
        """Starts (or returns the running) join task of a job."""
        app, jobs = self.app, self.jobs
        if app.tasks is None or app.media is None:
            raise ApiError(503, "ffmpeg_missing", "合併功能沒有載入")
        job = jobs.snapshot(job_id)
        if not film_results(job):
            raise ApiError(409, "wrong_state", "還沒有完成的分鏡可以合併")
        jobs.join_cancel.discard(job_id)
        gate = threading.Event()                # the task may run before film.task is stored

        def work(ctx: Any) -> dict:
            gate.wait(10)
            return self._join(job_id, sound, ctx)

        task = app.tasks.run("film", job["title"] or film_name(job), work, key=job_id)
        self._joins[job_id] = task["id"]
        try:
            with jobs.edit(job_id) as doc:
                if doc["film"]["task"] != task["id"] or doc["film"]["state"] not in ("run", "wait"):
                    doc["film"].update(state="run", by="own", task=task["id"], error="")
                    doc["film"]["sound"] = sound
        finally:
            gate.set()
        return task

    def _join(self, job_id: str, sound: str, ctx: Any) -> dict:
        app, jobs = self.app, self.jobs

        def cancelled() -> bool:
            return (bool(ctx.cancelled()) or self.app.stopping or job_id in jobs.join_cancel
                    or jobs.cancel_wanted(job_id))

        def fail(text: str) -> None:
            if not self.app.stopping:           # after a restart the join starts again
                with jobs.edit(job_id) as doc:
                    doc["film"].update(state="error", error=text)

        target = None
        try:
            from . import join

            job = jobs.snapshot(job_id)
            folder, _ = app.media.output_dir()
            target = join.film_path(folder, film_name(job))
            info = make_film(app, job, sound, target, cancelled, ctx.progress)     # writes a .part first
            ref = app.media.ref_of(target)
            head, size = file_head(target)
            with jobs.edit(job_id) as doc:
                doc["film"].update(state="done", by="own", file=ref, head=head, bytes=size, error="")
            app.media.changed()
            return {"file": ref, "info": info}
        except Cancelled:
            fail("canceled")
            raise
        except ApiError as error:
            fail(error.message)
            raise
        except Exception:
            fail("合併時發生錯誤，細節在伺服器紀錄檔")
            raise
        finally:
            jobs.join_cancel.discard(job_id)
            if target is not None:              # it reserved the name; `join` may not have come to it
                try:
                    target.with_name(target.name + ".part").unlink(missing_ok=True)
                except OSError:
                    pass

    def _task_news(self, task: dict) -> None:
        if task["kind"] == "film" and task["state"] == "canceled":
            self.app.tasks.defer(lambda: self._join_gone(task["ref"], task["id"]))

    def _join_gone(self, job_id: str, task_id: str) -> None:
        """A join that was canceled while it waited for a worker never came to `_join`."""
        try:
            film = self.jobs.snapshot(job_id)["film"]
            if film["task"] == task_id and film["state"] in ("wait", "run"):
                with self.jobs.edit(job_id) as doc:
                    if doc["film"]["task"] == task_id and doc["film"]["state"] in ("wait", "run"):
                        doc["film"].update(state="error", error="canceled")
        except ApiError as error:
            if error.status not in (404, 409):  # deleted meanwhile
                raise

    def _look_after_joins(self) -> None:
        """Joins of finished jobs: restarts those a restart interrupted, closes those whose task is gone."""
        for job_id in self.jobs.open_joins():
            task_id = self._joins.get(job_id)
            if task_id:
                try:
                    if self.app.tasks.get(task_id)["state"] not in ("done", "error", "canceled"):
                        continue
                except ApiError:
                    pass
                self._joins.pop(job_id, None)
                with self.jobs.edit(job_id) as doc:
                    if doc["film"]["state"] in ("wait", "run"):
                        doc["film"].update(state="error", error="canceled")
                continue
            try:
                job = self.jobs.snapshot(job_id)
                self.start_join(job_id, job["film"].get("sound") or sound_mode(job))
            except ApiError as error:
                with self.jobs.edit(job_id) as doc:
                    doc["film"].update(state="error", error=error.message)
