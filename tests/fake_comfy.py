"""A stand-in for ComfyUI with the FeiHou Easy H3 plugin (contracts C3, C4, C8, C9).

It copies the observable behaviour only: routes, events, records, the md chain with its state file and
the pack loader with its state per pack. No model, no GPU. The texts are our own.

    fake = FakeComfy(step_s=0.01)
    url = fake.start()
    fake.script("ok", {"do": "error", "block": 2})
    ...
    fake.stop()

Script steps (strings, or dicts {"do": <name>, ...}):
  used up by the next POST /prompt
    node_errors   200 with node_errors, the prompt is still queued (as ComfyUI does for a dropped output)
    refuse        400 with an error object
    lose          the prompt is accepted, the connection closes without an answer
    vanish        the connection closes without an answer and the prompt is NOT accepted
  used up by the next run (with "block": only by the run of that md block or pack shot)
    ok
    error         execution_error; "text" = message
    hang          stops in state "at" (default render) until release() or a cancel
    slow_load     stays "s" seconds in assets with tela not running
    drop_ws       closes all websockets in the middle of the run
    broken_film   the plugin's own join fails, the record has no film
    no_successor  the queue hook does not queue the next block
    no_preview    no preview event at all
    unsaved_gone  the unsaved result has been pruned already
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import struct
import tempfile
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import media

POST_STEPS = {"node_errors", "refuse", "lose", "vanish"}
UUID4 = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
PLUGIN = "/feihou_easy_h3"
NEVER = ("/tela/studio/save", "/shot_md/", "/prompt_optimize", "/local_dependencies/", "/continue_")
FOREIGN_HEADERS = ("Origin", "Referer", "Cookie", "Sec-Fetch-Site", "Sec-Fetch-Mode")
RATIOS = {"9:16": 9 / 16, "3:4": 3 / 4, "1:1": 1.0, "4:3": 4 / 3, "16:9": 16 / 9, "21:9": 21 / 9}
SETTINGS = {"path": "", "gpu": "", "gpu_limit": "off", "vram_budget": "auto", "preload_codecs": "auto",
            "spark_reuse": "auto", "text_quant": "auto", "cache_dir": "", "port": 0, "extra_args": ""}
CHECKPOINTS = ["MiniMax H3\\h3_ref2va_pruned_int8.safetensors", "MiniMax H3\\h3_fl2va_pruned_int8.safetensors",
               "MiniMax H3\\viggle_remake_swap_pruned_int8.safetensors", "Other\\something_else.safetensors"]
ENCODERS = ["自动", "MiniMax H3\\qwen3vl_h3.safetensors"]
LORAS = ["MiniMax H3\\ref_turbo_8.safetensors", "MiniMax H3\\fl_turbo_8.safetensors",
         "MiniMax H3\\pika_flex.safetensors", "MiniMax H3\\style_a.safetensors", "MiniMax H3\\style_b.safetensors",
         "MiniMax H3\\viggle_remake.safetensors"]


def _knots(steps: int) -> str:
    return ",".join(f"{1 - i / steps:.4f}" for i in range(steps + 1))


def default_catalog() -> dict[str, Any]:
    """Same keys and shapes as the plugin's catalog; names and texts are ours."""
    remake = {"id": "remake", "name": "Remake 6 步", "sampler": "euler", "cfg": 1, "knots": _knots(6),
              "opts": ["remake=on"], "desc": "测试"}
    ref = [remake,
           {"id": "pika6", "name": "Pika Flex 6 步", "sampler": "euler", "cfg": 1, "knots": _knots(6),
            "loras": ["pika_flex.safetensors"], "accel": "pika", "desc": "测试"},
           {"id": "turbo8", "name": "加速 LoRA", "sampler": "euler", "cfg": 1, "knots": _knots(8),
            "loras": ["H3/ref_turbo_8.safetensors"], "accel": "turbo", "desc": "测试"},
           {"id": "default", "name": "tela 默认", "cfg": 1, "desc": "测试"},
           {"id": "std25", "name": "原版 25 步", "sampler": "euler", "cfg": 1, "knots": _knots(25), "desc": "测试"}]
    frame = [{"id": "turbo8", "name": "Turbo 8 步", "sampler": "euler", "cfg": 1, "shift": "6/3", "knots": _knots(8),
              "loras": ["H3/fl_turbo_8.safetensors"], "desc": "测试"},
             {"id": "std25", "name": "标准 25 步", "sampler": "euler", "cfg": 1, "shift": "6/3", "knots": _knots(25),
              "desc": "测试"},
             {"id": "default", "name": "tela 默认", "desc": "测试"}]
    ref_audio = [["forced", "原片声音"], ["generate", "生成"], ["none", "无声"]]
    frame_audio = [["generate", "生成声音"], ["none", "无声"]]

    def mode(name: str, rec: str, presets: list, audio: list, need: bool) -> dict:
        return {"name": name, "icon": "", "family": rec.split("|")[0], "ckpt": "", "rec": rec,
                "presets": copy.deepcopy(presets), "audio": audio, "need_video": need, "hint": "测试提示",
                "ph": "写提示词", "templates": [["示例", "测试模板"]]}

    from_form = {"mode": "replace", "prompt": "", "neg": "", "preset": "", "audio": "", "face_blur": "自动"}
    return {
        "modes": {"multi": mode("多图参考", "ref2va", ref, ref_audio, False),
                  "replace": mode("人物替换", "ref2va", ref, ref_audio, True),
                  "fl": mode("首尾帧", "fl2va", frame, frame_audio, False),
                  "t2v": mode("文生视频", "fl2va|ref2va", frame, frame_audio, False)},
        "samplers": [[s, s] for s in ("euler", "lcm", "piflow", "euler_ancestral", "res_2s", "res_multistep",
                                      "dpmpp_2m", "dpmpp_2m_sde", "er_sde", "dpmpp_3m_sde")],
        "ratios": list(RATIOS), "sides": [480, 544, 640, 736, 864, 1088],
        "valid_frames": [5 + 17 * k for k in range(1, 86)], "fps": 24, "defaults": from_form,
        "preset_loras": {"pika_flex.safetensors": "MiniMax H3\\pika_flex.safetensors",
                         "H3/ref_turbo_8.safetensors": "MiniMax H3\\ref_turbo_8.safetensors",
                         "H3/fl_turbo_8.safetensors": "MiniMax H3\\fl_turbo_8.safetensors"},
        "remake": remake,
        "latent_upscalers": [{"file": "latent_upscale_models/h3_up.safetensors", "name": "h3_up", "mb": 659}],
        "controlnets": [{"file": "model_patches/h3_cn.safetensors", "name": "h3_cn", "mb": 4321}],
        "dials": [{"file": "dials/h3_aura.safetensors", "name": "h3_aura", "mb": 0},
                  {"file": "loras/dials/h3_glow.safetensors", "name": "h3_glow", "mb": 0}],
        "refmods": [{"file": "refmods/hero.safetensors", "name": "hero", "mb": 0}],
        "upscalers": {"relayvsr-x2": True, "relayvsr-x4": False, "seedvr2": True, "seedvr2-7b": False,
                      "seedvr2-7b-sharp": False},
        "upscaler_names": {"relayvsr-x2": "RelayVSR ×2", "relayvsr-x4": "RelayVSR ×4", "seedvr2": "SeedVR2 3B",
                           "seedvr2-7b": "SeedVR2 7B", "seedvr2-7b-sharp": "SeedVR2 7B sharp"},
        "face_blur": ["关", "自动", "1", "2", "3", "4", "5", "6"], "white": "",
        "mask": {"min": 60, "max": 300, "up_min": -50, "up_max": 50, "size": 130, "up": -10},
    }


# ---------------------------------------------------------------- md, numbers

def frames_for(seconds: float) -> int:
    n = round(seconds * 24 - 0.5)
    return 17 * max(1, -(-(n - 5) // 17)) + 5


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def _clock(text: str) -> float:
    value = 0.0
    for part in text.strip().split(":"):
        value = value * 60 + float(part)
    return value


FLAG_OFF = {"0", "false", "no", "off", "否", "不", "硬切", "不用"}


def parse_md(text: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Just enough of the md grammar for the chain. ValueError with a line number for bad input."""
    header: dict[str, str] = {}
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for number, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        line = raw.strip()
        head = re.fullmatch(r"=+\s*FEIHOU_SHOT\s+(\d+)\s*=+", line, re.I)
        if head:
            if int(head.group(1)) != len(blocks) + 1:
                raise ValueError(f"第 {number} 行：块号不连续")
            current = {"n": len(blocks) + 1, "line": number, "keys": {}, "body": []}
            blocks.append(current)
            continue
        key = re.match(r"@([A-Za-z_一-鿿]+)\s*(?:[:：=＝]|\s|$)\s*(.*)$", line)
        if current is None:
            if key:
                header[key.group(1).lower()] = key.group(2).strip()
        elif key and not "".join(current["body"]).strip():
            current["keys"][key.group(1).lower()] = key.group(2).strip()
        else:
            current["body"].append(raw)
    if not blocks:
        raise ValueError("第 1 行：没有分镜块")
    last = 0
    for block in blocks:
        keys = block["keys"]
        bounds = re.split(r"\s*[-–—~～至]\s*", keys.get("range", ""))
        if len(bounds) != 2:
            raise ValueError(f"第 {block['line']} 行：缺少 @range")
        start, end = _clock(bounds[0]), _clock(bounds[1])
        block["start"], block["end"] = round(start * 24), round(end * 24)
        if end - start < 0.2 or block["start"] < last:
            raise ValueError(f"第 {block['line']} 行：@range 不对")
        last = block["end"]
        block["seconds"] = (start, end)
        block["prompt"] = "\n".join(block.pop("body")).strip()
        block["passthrough"] = "passthrough" in keys and keys["passthrough"].lower() not in FLAG_OFF
        block["follows"] = any(k in keys and keys[k].lower() not in FLAG_OFF for k in ("continue", "relay"))
        block["lead"] = 0
        fade = keys.get("transition", "").lower()
        if fade.startswith(("crossfade", "dissolve", "fade")) and block["n"] > 1 and not block["passthrough"]:
            found = re.search(r"\d+", fade)
            block["lead"] = min(int(found.group()) if found else 12, block["start"])
        pictures = keys.get("pictures")
        block["pictures"] = None if pictures is None else [int(x) for x in re.findall(r"\d", pictures)]
        block["video"] = keys.get("video", "").lower() not in {"none", "no", "off", "0", "false", "无"}
        if not block["prompt"] and not block["passthrough"]:
            raise ValueError(f"第 {block['line']} 行：没有提示词")
    return header, blocks


def parse_picks(value: Any, total: int) -> list[int]:
    text = str(value or "").strip()
    if not text or re.fullmatch("0+", text):
        return []
    picks: set[int] = set()
    for part in re.split(r"[,，\s]+", text):
        low, _, high = part.partition("-")
        if not low.isdigit() or (high and not high.isdigit()):
            raise ValueError(f"镜号看不懂：{part}")
        picks.update(range(int(low), int(high or low) + 1))
    if min(picks) < 1 or max(picks) > total:
        raise ValueError(f"没有这个块号，一共 {total} 块")
    return sorted(picks)


class RunError(Exception):
    pass


class Interrupted(Exception):
    pass


class _Socket:
    """One websocket client."""

    def __init__(self, sock: socket.socket, sid: str):
        self.sock, self.sid, self.lock, self.open = sock, sid, threading.Lock(), True

    def frame(self, opcode: int, data: bytes) -> None:
        n = len(data)
        head = bytes([0x80 | opcode])
        head += bytes([n]) if n < 126 else struct.pack(">BH", 126, n) if n < 65536 else struct.pack(">BQ", 127, n)
        with self.lock:
            if not self.open:
                return
            try:
                self.sock.sendall(head + data)
            except OSError:
                self.open = False

    def close(self) -> None:
        self.open = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class FakeComfy:
    """See the module text. `graphs` = every body posted to /prompt that was accepted or refused."""

    def __init__(self, step_s: float = 0.01, *, root: Path | None = None, successor_s: float = 0.03):
        self.step_s, self.successor_s = step_s, successor_s
        self._own_root = root is None
        self.root = Path(root or tempfile.mkdtemp(prefix="h3tela_fake_"))
        self.output, self.input = self.root / "output", self.root / "input"
        self.previews, self.temp = self.root / "user" / "previews", self.root / "temp"
        self.models = self.root / "models"
        for folder in (self.output, self.input, self.previews, self.temp, self.models / "loras",
                       self.models / "refmods", self.models / "vae"):
            folder.mkdir(parents=True, exist_ok=True)
        self.catalog = default_catalog()
        self.checkpoints, self.encoders, self.loras = list(CHECKPOINTS), list(ENCODERS), list(LORAS)
        self.lora_assets: list[dict] | None = None          # None = ComfyUI runs without --enable-assets
        self.settings = dict(SETTINGS)
        self.comfy_settings: dict[str, Any] = {}
        self.runtime = {"ready": True, "path": str(self.root / "studio" / "bin" / "tela.exe"), "version": "0.5.25",
                        "abi": 5, "source": "测试", "release": "v0.5.20", "update": False, "notes": []}
        self.tela = {"running": True, "busy": False, "parked": False}
        self.download_job: dict[str, Any] = {"state": "idle"}
        self.vram_free = 24_000_000_000
        self.graphs: list[dict] = []
        self.requests: list[tuple[str, str, dict]] = []     # method, path, headers
        self.violations: list[str] = []                     # calls the contract forbids
        self.history: dict[str, dict] = {}
        self.runs: list[dict] = []                          # one entry per executed prompt
        self.frees: list[str] = []
        self.packs: dict[str, dict] = {}                    # package id -> snapshot
        self.size: tuple[int, int] | None = None            # real size of the made clips
        self.clip_sound = "tone"
        self.jobs_route = True                              # False = older ComfyUI without /api/jobs
        self._pending: list[list] = []
        self._running: list | None = None
        self._between = False
        self._foreign: list[list] = []
        self._post_steps: list[dict] = []
        self._run_steps: list[dict] = []
        self._cache: dict[str, dict] = {}
        self._memory: dict[str, dict] = {}                  # md states of this ComfyUI session
        self._tails: dict[str, set[int]] = {}
        self._held: dict[str, int] = {}
        self._number = 0
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._release = threading.Event()
        self._interrupt = threading.Event()
        self._stop = False
        self._sockets: dict[str, _Socket] = {}
        self._httpd: media.QuietServer | None = None
        self._worker: threading.Thread | None = None
        self.port = 0
        self.make_model_files()

    # ------------------------------------------------------------ control

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> str:
        self._listen()
        self._worker = threading.Thread(target=self._work, name="fake-comfy", daemon=True)
        self._worker.start()
        return self.url

    def _listen(self) -> None:
        fake = self

        class Handler(_Handler):
            comfy = fake

        class Server(media.QuietServer):
            def shutdown_request(self, request: Any) -> None:
                media.hang_up(request, wait=0.0 if fake._down else 0.5)

            def verify_request(self, request: Any, client_address: Any) -> bool:
                return not fake._down

        self._down = False
        self._httpd = Server(("127.0.0.1", self.port), Handler)
        self.port = self._httpd.server_address[1]
        threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def offline(self) -> None:
        """The network is gone; a running job goes on inside.

        The port stays open and drops every connection: on Windows a closed port costs each client two seconds.
        """
        self._down = True
        self.drop_sockets()

    def online(self) -> None:
        self._down = False

    def restart(self) -> None:
        """ComfyUI starts again: queue, history, cache and remembered states are lost, files stay."""
        self.offline()
        with self._lock:
            self._interrupt.set()
            self._pending.clear()
        deadline = time.monotonic() + 5
        while self._running and time.monotonic() < deadline:
            time.sleep(0.01)
        with self._lock:
            self.history.clear()
            self._cache.clear()
            self._memory.clear()
            self._interrupt.clear()
        self.online()

    def stop(self) -> None:
        self._stop = True
        self._release.set()
        self._interrupt.set()
        with self._wake:
            self._wake.notify_all()
        self.offline()
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._worker:
            self._worker.join(5)
        if self._own_root:
            shutil.rmtree(self.root, ignore_errors=True)

    def script(self, *steps: str | dict) -> None:
        for step in steps:
            step = {"do": step} if isinstance(step, str) else dict(step)
            if step["do"] == "cached":
                continue                                    # happens by itself: same graph, no md
            with self._lock:
                (self._post_steps if step["do"] in POST_STEPS else self._run_steps).append(step)

    def release(self) -> None:
        """Lets a run that hangs go on."""
        self._release.set()

    def drop_sockets(self) -> None:
        with self._lock:
            sockets, self._sockets = list(self._sockets.values()), {}
        for sock in sockets:
            sock.close()

    def add_foreign(self) -> str:
        """Somebody else's prompt sits in the running queue."""
        item = [0, str(uuid.uuid4()), {}, {"client_id": "other"}, []]
        with self._lock:
            self._foreign.append(item)
        return item[1]

    def remove_foreign(self, prompt_id: str) -> None:
        with self._wake:
            self._foreign = [i for i in self._foreign if i[1] != prompt_id]
            self._wake.notify_all()

    @property
    def queue(self) -> dict[str, list]:
        with self._lock:
            running = ([self._running] if self._running else []) + self._foreign
            return copy.deepcopy({"queue_running": running, "queue_pending": self._pending})

    @property
    def sockets(self) -> int:
        with self._lock:
            return sum(1 for s in self._sockets.values() if s.open)

    @property
    def idle(self) -> bool:
        with self._lock:
            return self._running is None and not self._pending and not self._between

    def make_model_files(self) -> None:
        for kind, names in (("loras", self.loras), ("diffusion_models", self.checkpoints),
                            ("text_encoders", self.encoders[1:])):
            for name in names:
                path = self.models / kind / name.replace("\\", os.sep)
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists():
                    path.write_bytes(b"\x02\x00\x00\x00\x00\x00\x00\x00{}")

    def state_file(self, md_text: str) -> Path:
        return self.input / "feihou_h3_motion" / f"{fingerprint(md_text)[:16]}.state.json"

    def forget_state(self, md_text: str) -> None:
        """What a cleaned input folder plus a ComfyUI restart leaves behind: nothing."""
        self._memory.pop(fingerprint(md_text), None)
        self.state_file(md_text).unlink(missing_ok=True)

    def form(self, index: int = -1) -> dict:
        """The studio form of a posted graph."""
        return json.loads(self.graphs[index]["prompt"]["2"]["inputs"]["studio"])

    def cards(self, index: int = -1) -> list[dict]:
        return json.loads(self.graphs[index]["prompt"]["2"]["inputs"]["studio_media"])

    # ------------------------------------------------------------ websocket

    def _send(self, kind: str, data: dict, sid: str | None = None) -> None:
        text = json.dumps({"type": kind, "data": data}).encode()
        with self._lock:
            targets = [s for s in self._sockets.values() if sid is None or s.sid == sid]
        for sock in targets:
            sock.frame(1, text)

    def attach(self, sock: _Socket) -> None:
        with self._lock:
            old = self._sockets.get(sock.sid)
            self._sockets[sock.sid] = sock
        if old:
            old.close()
        sock.frame(1, json.dumps({"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 0}},
                                                             "sid": sock.sid}}).encode())
        sock.frame(2, b"\x00\x00\x00\x01binary preview")     # ComfyUI also sends these: must be ignored

    def detach(self, sock: _Socket) -> None:
        with self._lock:
            if self._sockets.get(sock.sid) is sock:
                del self._sockets[sock.sid]

    # ------------------------------------------------------------ queue

    def post_prompt(self, body: dict) -> tuple[int, dict | None]:
        """None = close the connection without an answer."""
        self.graphs.append(copy.deepcopy(body))
        with self._lock:
            step = self._post_steps.pop(0) if self._post_steps else {"do": "ok"}
        do = step["do"]
        if do == "vanish":
            return 0, None
        if do == "refuse":
            return 400, {"error": {"type": "prompt_no_outputs", "message": step.get("text", "Prompt has no outputs"),
                                   "details": "", "extra_info": {}}, "node_errors": {}}
        prompt_id = body.get("prompt_id", str(uuid.uuid4()))
        if not isinstance(prompt_id, str) or not UUID4.fullmatch(prompt_id):
            return 400, {"error": {"type": "invalid_prompt_id", "message": "invalid prompt_id", "details": ""},
                         "node_errors": {}}
        error = self._invalid(body.get("prompt"))
        if error:
            return 400, {"error": {"type": "prompt_outputs_failed_validation", "message": error, "details": error},
                         "node_errors": {"2": {"errors": [{"message": error}]}}}
        extra = copy.deepcopy(body.get("extra_data") or {})
        if "client_id" in body:
            extra["client_id"] = body["client_id"]
        extra["create_time"] = int(time.time() * 1000)
        with self._wake:
            known = {i[1] for i in self._pending} | set(self.history) | ({self._running[1]} if self._running else set())
            if prompt_id in known:
                self.violations.append(f"prompt {prompt_id} posted twice")
            self._number += 1
            self._pending.append([self._number, prompt_id, copy.deepcopy(body["prompt"]), extra, ["2"]])
            self._wake.notify_all()
        errors = {"2": {"errors": [{"message": "output dropped", "details": "", "type": "x"}],
                        "dependent_outputs": ["2"], "class_type": "FeiHouEasyH3TelaStudio"}}
        answer = {"prompt_id": prompt_id, "number": self._number, "node_errors": errors if do == "node_errors" else {}}
        return (0, None) if do == "lose" else (200, answer)

    @staticmethod
    def _invalid(graph: Any) -> str:
        need = {"FeiHouEasyH3TelaStudio": ("studio", "seed"),
                "FeiHouEasyH3TelaModels": ("checkpoint", "text_encoder", "vae_encode", "spark", "vram_budget",
                                           "tela_path"),
                "FeiHouEasyH3LoraStack": (),
                "FeiHouEasyH3ProductionPackLoader": (
                    "source", "shotlist_file", "audio_file", "shot_index", "prompt_language", "package_id",
                    "continuous_runtime_config", "continuation", "context_frames", "use_pack", "continue_video")}
        if not isinstance(graph, dict) or not graph:
            return "no prompt"
        for key, node in graph.items():
            kind = node.get("class_type")
            if kind not in need:
                return f"unknown node {kind}"
            for name in need[kind]:
                if name not in node.get("inputs", {}):
                    return f"Required input is missing: {name}"
            for name, value in node["inputs"].items():
                if isinstance(value, list) and str(value[0]) not in graph:
                    return f"bad link {name} of node {key}"
        if not any(n["class_type"] == "FeiHouEasyH3TelaStudio" for n in graph.values()):
            return "Prompt has no outputs"
        return ""

    def cancel(self, prompt_id: str) -> bool:
        with self._lock:
            before = len(self._pending)
            self._pending = [i for i in self._pending if i[1] != prompt_id]
            if len(self._pending) != before:
                return True
            if self._running and self._running[1] == prompt_id:
                self._interrupt.set()
                return True
        return False

    def jobs(self, workflow: str) -> list[dict]:
        queue, rows = self.queue, []
        for key, status in (("queue_running", "in_progress"), ("queue_pending", "pending")):
            for item in queue[key]:
                rows.append({"id": item[1], "status": status, "priority": item[0],
                             "create_time": item[3].get("create_time"), "workflow_id": _workflow(item[3])})
        for prompt_id, entry in list(self.history.items()):
            row = {"id": prompt_id, "status": {"success": "completed", "error": "failed"}[entry["status"]["status_str"]],
                   "create_time": entry["prompt"][3].get("create_time"), "workflow_id": _workflow(entry["prompt"][3])}
            for name, data in entry["status"]["messages"]:
                if name == "execution_start":
                    row["execution_start_time"] = data["timestamp"]
                elif name == "execution_interrupted":
                    row["status"] = "cancelled"
            rows.append(row)
        rows = [r for r in rows if not workflow or r["workflow_id"] == workflow]
        # successors copy create_time, so this order says nothing: hand them out mixed up
        return sorted(rows, key=lambda r: r["id"])

    # ------------------------------------------------------------ worker

    def _work(self) -> None:
        while True:
            with self._wake:
                while not self._stop and (not self._pending or self._foreign):
                    self._wake.wait(0.2)
                if self._stop:
                    return
                item = self._running = self._pending.pop(0)
                self._interrupt.clear()
                self._release.clear()
            follow = None
            try:
                follow = self._run(item)
            except Exception as exc:                         # a bug in the fake must be visible
                self.violations.append(f"fake crashed: {exc!r}")
            with self._lock:
                self._running, self._between = None, follow is not None
            if follow:                                       # for a moment the queue looks empty
                time.sleep(self.successor_s)
                with self._wake:
                    self._between = False
                    if not self._stop:
                        self._pending.insert(0, follow)

    def _step_for(self, block: Any) -> dict:
        with self._lock:
            for i, step in enumerate(self._run_steps):
                if step.get("block") is None or step["block"] == block:
                    return self._run_steps.pop(i)
        return {"do": "ok"}

    def _run(self, item: list) -> list | None:
        number, prompt_id, graph, extra, outputs_of = item
        workflow, sid = _workflow(extra), extra.get("client_id")
        ids = {"prompt_id": prompt_id, **({"workflow_id": workflow} if workflow else {})}
        messages: list = []

        def event(kind: str, /, **data: Any) -> None:
            data = {**data, **ids}
            if kind.startswith("execution_"):
                data["timestamp"] = int(time.time() * 1000)
                messages.append([kind, dict(data)])
            if sid:
                self._send(kind, data, sid)

        studio = next(k for k, n in graph.items() if n["class_type"] == "FeiHouEasyH3TelaStudio")
        form = json.loads(graph[studio]["inputs"]["studio"])
        has_md = bool(str((form.get("md") or {}).get("text") or "").strip())
        pack = graph[studio]["inputs"].get("production_shot")
        cache_key = json.dumps(graph, sort_keys=True)
        event("execution_start")
        outputs: dict = {}
        info = {"prompt_id": prompt_id, "workflow": workflow, "form": form, "graph": graph, "state": "running",
                "block": None}
        self.runs.append(info)
        follow = None
        status = "error"
        try:
            if not has_md and not pack and cache_key in self._cache:
                event("execution_cached", nodes=list(graph))
                outputs = copy.deepcopy(self._cache[cache_key])
                event("executed", node=studio, display_node=studio, output=outputs[studio])
                info["state"] = "cached"
            else:
                event("execution_cached", nodes=[])
                event("executing", node=studio, display_node=studio)
                record, after = self._studio(item, graph, studio, form, info, event)
                outputs = {studio: {"tela_studio": [record]}}
                self._cache[cache_key] = outputs
                event("executed", node=studio, display_node=studio, output=outputs[studio])
                info["state"] = "done"
                info["record"] = record
                follow = after
            event("execution_success")
            status = "success"
        except Interrupted:
            self._push("feihou_tela_studio_state", studio, workflow, state="fail")
            event("execution_interrupted", node_id=studio, node_type="FeiHouEasyH3TelaStudio", executed=[])
            info["state"] = "interrupted"
        except (RunError, ValueError, KeyError) as exc:
            self._push("feihou_tela_studio_state", studio, workflow, state="fail")
            event("execution_error", node_id=studio, node_type="FeiHouEasyH3TelaStudio", executed=[],
                  exception_message=str(exc), exception_type="StudioError", traceback=[], current_inputs={})
            info["state"], info["error"] = "error", str(exc)
        self.tela["busy"] = False
        event("executing", node=None)
        with self._lock:
            self.history[prompt_id] = {
                "prompt": [number, prompt_id, graph, extra, outputs_of], "outputs": outputs,
                "status": {"status_str": status, "completed": status == "success", "messages": messages}, "meta": {}}
        return follow() if follow and status == "success" else None

    def _push(self, kind: str, node: str, workflow: str | None, /, **data: Any) -> None:
        self._send(kind, {"node": node, "workflow": workflow, **data})

    def _pause(self, seconds: float | None = None) -> None:
        if self._interrupt.wait(self.step_s if seconds is None else seconds) and not self._stop:
            raise Interrupted
        if self._stop:
            raise Interrupted

    # ------------------------------------------------------------ the Studio node

    def _studio(self, item: list, graph: dict, node: str, form: dict, info: dict, event: Any) -> tuple[dict, Any]:
        inputs = graph[node]["inputs"]
        workflow = info["workflow"]
        cards = json.loads(inputs.get("studio_media") or "[]")
        md = form.get("md") or {}
        shot: dict[str, Any] | None = None
        after = None
        if inputs.get("production_shot"):
            shot, after = self._pack_shot(item, graph, str(inputs["production_shot"][0]))
        elif str(md.get("text") or "").strip():
            shot, after = (self._md_whole(md) if md.get("render", "whole") == "whole" else self._md_block(item, node, md))
        info["block"] = shot["block"] if shot else None
        info["shot"] = shot
        step = self._step_for(info["block"])
        do = step["do"]
        info["step"] = do
        self._check_media(cards, info)
        mode = form.get("mode") or "replace"
        passthrough = bool(shot and shot.get("passthrough"))
        if not passthrough:
            if "h3_bundle" not in inputs:
                raise RunError("h3_bundle 没有接")
            if not (shot or str(form.get("prompt") or "").strip()):
                raise RunError("先写提示词")
        slots = {c["slot"] for c in cards}
        if mode == "replace" and 10 not in slots and not (shot and shot.get("pack")):
            raise RunError("人物替换没有视频 1")

        def state(name: str, label: str, sub: float | None, overall: float, detail: str = "") -> None:
            self._push("feihou_tela_studio_state", node, workflow, state=name, label=label, detail=detail, sub=sub,
                       overall=overall, step=1, steps=3)
            if do == "hang" and step.get("at", "render") == name:
                while not self._release.is_set():
                    self._pause(0.01)
            self._pause()

        state("prepare", "读取素材", 0.5, 0.02, "解码视频 48/304 帧")
        if not passthrough:
            white = self._white(form, slots, node, workflow, state)
            state("assets", "整理素材交给 tela", None, 0.3)
            if do == "slow_load":
                self.tela.update(running=False, busy=False)
                self._pause(step.get("s", 0.5))
            self.tela.update(running=True, parked=False, busy=True)
            state("render", "tela 生成", 0.0, 0.43)
            if do != "no_preview":
                self._push("feihou_tela_studio_preview", node, workflow, wait=True)
            for i in range(1, 4):
                if do != "no_preview":
                    self._live(i, node, workflow)
                event("progress", value=i * 33, max=100, node=node)
                state("render", "tela 生成", i / 3, 0.43 + 0.17 * i, f"{i * 33}%")
                if do == "error" and i == 2:
                    raise RunError(step.get("text", "tela 生成失败：CUDA out of memory"))
                if do == "drop_ws" and i == 2:
                    self.drop_sockets()
            self.tela["busy"] = False
            for live in self.previews.glob("live_*.mp4"):
                _remove(live)
            state("save", "保存结果", 0.5, 0.97)
        else:
            white = None
        if form.get("release_vram"):
            self.tela["parked"] = True
        return self._record(item, graph, form, shot, slots, white, passthrough, do, node, workflow), (
            None if do == "no_successor" else after)

    def _check_media(self, cards: list[dict], info: dict) -> None:
        for card in cards:
            path = card["path"]
            root = self.output if path.endswith(" [output]") else self.temp if path.endswith(" [temp]") else self.input
            rel = re.sub(r" \[(output|temp)\]$", "", path)
            if not (root / rel).is_file():
                raise RunError(f"Embedded media file does not exist: {rel}")
        info["cards"] = cards

    def _white(self, form: dict, slots: set, node: str, workflow: str | None, state: Any) -> dict | None:
        face = form.get("face") or {}
        on = face.get("mode") == "white" or (not face.get("mode") and form.get("face_blur") != "关")
        if not on or 10 not in slots or form.get("mode") not in ("multi", "replace"):
            return None
        state("detect", "白模 · 找脸", 0.5, 0.1, "120/304 帧")
        state("depth", "白模 · 画深度图", 0.5, 0.2, "120/304 帧")
        record = self._studio_file("_white")
        self._push("feihou_tela_studio_white", node, workflow, record=record)
        return record

    def _live(self, step: int, node: str, workflow: str | None) -> None:
        for old in self.previews.glob("live_*.mp4"):
            _remove(old)
        name = f"live_{secrets.token_hex(5)}.mp4"
        (self.previews / name).write_bytes(media.clip(12, audio="", tag=name))
        self._push("feihou_tela_studio_preview", node, workflow, step=step, steps=8,
                   kind="clear" if step > 1 else "linear", file={"filename": name, "subfolder": "", "type": "studio"})

    def _studio_file(self, suffix: str, frames: int = 24) -> dict:
        name = f"{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}{suffix}.mp4"
        (self.previews / name).write_bytes(media.clip(frames, audio="", tag=name))
        return {"filename": name, "subfolder": "", "type": "studio"}

    def _record(self, item: list, graph: dict, form: dict, shot: dict | None, slots: set, white: dict | None,
                passthrough: bool, do: str, node: str, workflow: str | None) -> dict:
        mode = form.get("mode") or "replace"
        frames = shot["frames"] if shot else frames_for(float(form.get("seconds") or 5))
        output = form.get("output") or {}
        save = output.get("save", True) is not False
        real = self.size or (64, 36)
        if passthrough:
            real = (96, 54)                                  # keeps the size of the source
        data = media.clip(frames, *real, audio="" if form.get("audio") == "none" else self.clip_sound,
                          tag=secrets.token_hex(8))
        if save:
            video = self._output_file(str(output.get("prefix") or "EasyH3_TelaStudio/video"), data)
        else:
            video = {"filename": f"{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}.mp4", "subfolder": "",
                     "type": "studio"}
            if do != "unsaved_gone":
                (self.previews / video["filename"]).write_bytes(data)
        remake = mode in ("multi", "replace") and "remake" in json.dumps(graph).lower()
        record: dict[str, Any] = {
            "video": video, "seed": graph[node]["inputs"]["seed"], "mode": mode, "frames": frames,
            "seconds": round(frames / 24, 2), "elapsed": 0 if passthrough else 3, "size": f"{real[0]}×{real[1]}",        # as in reality: the size of the file
            "preset": "原片直出" if passthrough else "Remake 6 步" if remake else "加速 LoRA",
            "first": form.get("first") if mode == "fl" else 0, "last": form.get("last") if mode == "fl" else 0,
            "time": time.strftime("%H:%M")}
        if 10 in slots and mode in ("multi", "replace") and not passthrough:
            record["source"] = self._studio_file("_src")
            if save and output.get("compare"):
                record["compare"] = self._output_file(str(output.get("prefix")) + "_compare", data)
        if white:
            record["white"] = white
        if shot:
            if not save and not shot.get("whole"):
                raise RunError("FileNotFoundError: block")
            record.update(block=shot["block"], blocks=shot["total"], shot_source="制作包" if shot.get("pack") else "md")
            if "md" in shot:
                record["md"] = shot["md"]
            if not shot.get("whole"):
                self._film(shot, form, record, data, do)
        record["uid"] = uuid.uuid4().hex
        self._push("feihou_tela_studio_result", node, workflow, record=copy.deepcopy(record))
        self._prune()
        return record

    def _film(self, shot: dict, form: dict, record: dict, data: bytes, do: str) -> None:
        folder = self.output / "EasyH3_TelaStudio" / "films" / shot["key"]
        if shot.get("pack") and shot["block"] == 1:
            shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"block_{shot['block']:03}.mp4").write_bytes(data)
        (folder / f"tail_{shot['block']:03}.png").write_bytes(media.png())
        self._tails.setdefault(shot["key"], set()).add(shot["block"])
        merge = (form.get("md") or {}).get("merge") is not False or shot.get("pack")
        blocks = sorted(folder.glob("block_*.mp4"))
        if shot["is_last"] and merge and len(blocks) > 1 and do != "broken_film":
            record["film"] = self._output_file(str((form.get("output") or {}).get("prefix")) + "_film", data + b"")
            self.runs[-1]["film_of"] = [p.name for p in blocks]

    def _output_file(self, prefix: str, data: bytes) -> dict:
        prefix = re.sub(r"%date(?::([^%]*))?%", lambda m: _stamp(m.group(1) or "yyyy-MM-dd"), prefix, flags=re.I)
        prefix = re.sub(r'[:*?"<>|]', "-", prefix).strip("/")
        if ".." in prefix.split("/"):
            raise RunError("Saving outside the output folder")
        folder, _, stem = prefix.rpartition("/")
        path = self.output / folder
        path.mkdir(parents=True, exist_ok=True)
        n = 1
        while (path / f"{stem}_{n:05}_.mp4").exists():
            n += 1
        (path / f"{stem}_{n:05}_.mp4").write_bytes(data)
        return {"filename": f"{stem}_{n:05}_.mp4", "subfolder": folder, "type": "output"}

    def _prune(self) -> None:
        clips = sorted(self.previews.glob("*.mp4"), key=lambda p: p.stat().st_mtime)
        for old in clips[:-120]:
            _remove(old)

    # ------------------------------------------------------------ md

    def _read_state(self, key: str) -> dict | None:
        path = self.input / "feihou_h3_motion" / f"{key[:16]}.state.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            remembered = self._memory.get(key)
            if remembered:
                self._write_state(key, remembered)
            return copy.deepcopy(remembered)
        return data if data.get("fingerprint") == key else None

    def _write_state(self, key: str, data: dict) -> None:
        path = self.input / "feihou_h3_motion" / f"{key[:16]}.state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {**data, "version": 1, "fingerprint": key, "updated": time.time()}
        self._memory[key] = data
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _new_series(self, key: str) -> str:
        for path in (self.input / "feihou_h3_motion").glob("*.state.json"):
            if path.stat().st_mtime < time.time() - 48 * 3600:
                path.unlink()
                for known in [k for k in self._memory if k[:16] == path.name[:16]]:
                    del self._memory[known]
        return f"{time.strftime('%Y%m%d_%H%M%S')}_{key[:6]}_{secrets.token_hex(2)}"

    def _finish(self, key: str, block: int) -> int | None:
        """The queue hook: moves the state on; the next block or None at the end."""
        state = self._read_state(key)
        if not state or state.get("done"):
            return None
        rest = [p for p in state["picks"] if p > block] if state["picks"] else (
            [block + 1] if block < state["total"] else [])
        if not rest:
            self._memory.pop(key, None)
            (self.input / "feihou_h3_motion" / f"{key[:16]}.state.json").unlink(missing_ok=True)
            return None
        self._write_state(key, {**state, "block": rest[0]})
        return rest[0]

    def _md_block(self, item: list, node: str, md: dict) -> tuple[dict, Any]:
        key = fingerprint(md["text"])
        _, blocks = parse_md(md["text"])
        total = len(blocks)
        state = self._read_state(key)
        alive = bool(state and not state.get("done"))
        manual = md.get("start") == "手动设置"
        fresh = False
        text = str(md.get("numbers") or "").strip()
        if manual:
            picks = parse_picks(text, total) or list(range(1, total + 1))
            alive = alive and state["picks"] == picks
            n, series = (state["block"], state["series"]) if alive else (picks[0], "")
        else:
            picks = []
            forced = text.endswith("!")
            wanted = (parse_picks(text.rstrip("!"), total) or [0])[0]
            if alive and wanted == state["block"] and wanted and not forced:
                n, series = wanted, state["series"]
            elif wanted <= 1:
                n, series = 1, ""
            else:
                n, series, fresh = wanted, (state or {}).get("series", ""), True
        series = series or self._new_series(key)
        self._write_state(key, {"block": n, "total": total, "series": series, "done": False, "picks": picks})
        block = blocks[n - 1]
        last = n >= (max(picks) if picks else total)
        following = next((p for p in picks if p > n), None) if picks else (n + 1 if n < total else None)
        held = blocks[n]["lead"] if following == n + 1 else 0
        tail = (n - 1) in self._tails.get(series, set())
        lead = block["lead"] if tail and f"{series}:{n}" in self._held else 0
        if held:
            self._held[f"{series}:{n + 1}"] = held
        edits = md.get("edits") or {}
        shot = {"block": n, "total": total, "key": series, "is_last": last, "passthrough": block["passthrough"],
                "frames": block["end"] - block["start"] + lead - held, "lead": lead, "held": held,
                "tail_used": block["follows"] and not fresh and tail, "prompt": edits.get(str(n)) or block["prompt"],
                "md": {"index": n, "total": total, "next": following, "is_last": last,
                       "range": _range(block["seconds"]), "fp": key, "edited": bool(edits.get(str(n)))}}

        def after() -> list | None:
            nxt = self._finish(key, n)
            sid = item[3].get("client_id")
            if sid:
                self._send("feihou_shot_progress", {"node": node, "block": n, "shot_done": nxt is None,
                                                    "shot_next": nxt, "prompt_id": item[1],
                                                    "workflow_id": _workflow(item[3])}, sid)
            if nxt is None:
                return None
            graph = copy.deepcopy(item[2])
            if not manual:
                form = json.loads(graph[node]["inputs"]["studio"])
                form["md"]["numbers"] = str(nxt)
                graph[node]["inputs"]["studio"] = json.dumps(form, ensure_ascii=False)
            return self._successor(item, graph)

        return shot, after

    def _successor(self, item: list, graph: dict) -> list:
        self._number += 1
        return [-self._number, str(uuid.uuid4()), graph, copy.deepcopy(item[3]), item[4]]

    def _md_whole(self, md: dict) -> tuple[dict, None]:
        _, blocks = parse_md(md["text"])
        picks = parse_picks(str(md.get("numbers") or "").rstrip("!"), len(blocks)) or [1]
        end = max(picks) if md.get("start") == "手动设置" else len(blocks)
        chosen = [b for b in blocks if min(picks) <= b["n"] <= end]
        if any(b["passthrough"] for b in chosen):
            raise RunError("原片直出，整片一次生成做不了")
        a, b = chosen[0], chosen[-1]
        name = f"{a['n']}–{b['n']}"
        return {"block": name, "total": len(blocks), "whole": True, "is_last": True, "frames": b["end"] - a["start"],
                "md": {"index": a["n"], "total": len(blocks), "next": None, "is_last": True,
                       "range": _range((a["seconds"][0], b["seconds"][1])), "fp": fingerprint(md["text"]),
                       "edited": bool(md.get("edits")), "indexes": [c["n"] for c in chosen], "whole": True}}, None

    # ------------------------------------------------------------ packs

    def _pack_shot(self, item: list, graph: dict, node: str) -> tuple[dict, Any]:
        inputs = graph[node]["inputs"]
        if inputs.get("use_pack") is not True or inputs.get("continue_video") != "自动":
            raise RunError("制作包没有打开")
        pack = self.packs.get(inputs["package_id"])
        if not pack or not pack.get("shots"):
            raise RunError("制作包里没有分镜")
        if pack["source"] != inputs["source"]:
            raise RunError("制作包来源不一样")
        total, key = len(pack["shots"]), pack["key"]
        state = self._read_state(key)
        manual = inputs.get("start") == "手动设置"
        text = str(inputs.get("shot_index") or "").rstrip("!")
        if manual:
            picks = parse_picks(text, total) or list(range(1, total + 1))
            alive = bool(state and not state.get("done") and state["picks"] == picks)
            n = state["block"] if alive else picks[0]
        else:
            picks, n = [], (parse_picks(text, total) or [1])[0]
        self._write_state(key, {"block": n, "total": total, "series": "", "done": False, "picks": picks})
        data = pack["shots"][n - 1]
        prompt = str(data.get(f"prompt_{inputs['prompt_language']}") or "").strip()
        if not prompt:
            raise RunError("分镜没有提示词")
        follows = n > 1 and data.get("transition") in ("接续", "continue")
        shot = {"block": n, "total": total, "key": key[:16], "is_last": n >= total, "pack": inputs["package_id"],
                "frames": frames_for(float(data["seconds"])), "prompt": prompt, "transition": data.get("transition"),
                "tail_used": follows and (n - 1) in self._tails.get(key[:16], set()), "tail_missing":
                    follows and (n - 1) not in self._tails.get(key[:16], set())}

        def after() -> list | None:
            nxt = self._finish(key, n)
            sid = item[3].get("client_id")
            if sid:
                self._send("feihou_shot_progress", {"node": node, "block": n, "shot_done": nxt is None,
                                                    "shot_next": nxt, "prompt_id": item[1],
                                                    "workflow_id": _workflow(item[3])}, sid)
            if nxt is None:
                return None
            copy_graph = copy.deepcopy(graph)
            if not manual:
                copy_graph[node]["inputs"]["shot_index"] = str(nxt)
            return self._successor(item, copy_graph)

        return shot, after

    def pack_route(self, action: str, raw: bytes) -> dict:
        if action == "upload":
            path = self.root / "user" / f"upload_{secrets.token_hex(8)}.zip"
            path.write_bytes(raw)
            return {**self._inspect(str(path)), "source": str(path)}
        body = json.loads(raw.decode("utf-8"))
        if action == "inspect":
            return self._inspect(body["source"])
        if action == "prepare":
            base = self.packs[body["package_id"]]
            errors, seen = [], set()
            for i, shot in enumerate(body["shots"], 1):
                if not shot.get("id") or shot["id"] in seen:
                    errors.append(f"Shot {i}: id")
                seen.add(shot.get("id"))
                if not (shot.get("prompt_zh") or shot.get("prompt_en")):
                    errors.append(f"Shot {i}: prompt")
                if not 0.2 <= float(shot.get("seconds") or 0) <= 30:
                    errors.append(f"Shot {i}: seconds")
            if errors:
                return {"package_id": "", "total": len(body["shots"]), "errors": errors, "report": []}
            ready = secrets.token_hex(16)
            self.packs[ready] = {**base, "shots": copy.deepcopy(body["shots"])}
            return {"package_id": ready, "total": len(body["shots"]), "errors": [], "report": [],
                    "html_file": base["html_file"], "audio_file": body.get("audio_file", "")}
        raise ValueError("Unknown package operation")

    def _inspect(self, source: str) -> dict:
        path = Path(source)
        if path.is_dir():
            files = {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*.htm*")}
        else:
            with zipfile.ZipFile(path) as archive:
                files = {n: archive.read(n) for n in archive.namelist() if n.lower().endswith((".html", ".htm"))}
        if not files:
            raise ValueError("No Shotlist page")
        name = next(iter(files))
        html = files[name].decode("utf-8")
        package = secrets.token_hex(16)
        key = hashlib.sha256(f"{path.resolve()}|{name}|{html}".encode()).hexdigest()[:32]
        self.packs[package] = {"source": source, "html_file": name, "key": key, "shots": []}
        return {"package_id": package, "html": html, "html_file": name, "audio_files": []}

    # ------------------------------------------------------------ plugin answers

    def md_plan(self, text: str) -> dict:
        try:
            header, blocks = parse_md(text)
        except ValueError as exc:
            return {"ok": True, "fp": fingerprint(text), "blocks": [], "errors": [str(exc)], "skipped": []}
        rows = [{"n": b["n"], "start": b["seconds"][0], "end": b["seconds"][1],
                 "seconds": round(b["seconds"][1] - b["seconds"][0], 3),
                 "refs": {"pictures": b["pictures"], "first": int(b["keys"].get("first") or 0), "video": b["video"]},
                 "prompt": b["prompt"], "tags": [], "bad": ""} for b in blocks]
        skipped = [f"@{k}" for b in blocks for k in ("relay", "split") if k in b["keys"]]
        return {"ok": True, "fp": fingerprint(text), "blocks": rows, "errors": [], "skipped": skipped}

    def object_info(self) -> dict:
        return {"FeiHouEasyH3TelaModels": {"input": {
            "required": {"checkpoint": [self.checkpoints, {}], "text_encoder": [self.encoders, {"default": "自动"}],
                         "vae_encode": [["自动", "int8", "fp16"], {}], "spark": [["开", "关"], {}],
                         "vram_budget": ["STRING", {}], "tela_path": ["STRING", {}]},
            "optional": {"lora_stack": ["FEIHOU_MERGE_LORA_STACK", {}]}}, "name": "FeiHouEasyH3TelaModels"}}


def _workflow(extra: dict) -> str | None:
    return ((extra.get("extra_pnginfo") or {}).get("workflow") or {}).get("id")


def _range(pair: tuple[float, float]) -> str:
    return "-".join(f"{int(s // 60):02}:{s % 60:06.3f}" for s in pair)


def _stamp(fmt: str) -> str:
    now = time.localtime()
    table = {"yyyy": f"{now.tm_year}", "yy": f"{now.tm_year % 100:02}", "MM": f"{now.tm_mon:02}", "M": str(now.tm_mon),
             "dd": f"{now.tm_mday:02}", "d": str(now.tm_mday), "hh": f"{now.tm_hour:02}", "h": str(now.tm_hour),
             "mm": f"{now.tm_min:02}", "m": str(now.tm_min), "ss": f"{now.tm_sec:02}", "s": str(now.tm_sec)}
    return re.sub("yyyy|yy|MM|M|dd|d|hh|h|mm|m|ss|s", lambda m: table[m.group()], fmt)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass                                                # somebody reads it (Windows)


class _Handler(BaseHTTPRequestHandler):
    comfy: FakeComfy
    protocol_version = "HTTP/1.1"
    server_version = "FakeComfy"

    def log_message(self, *args: Any) -> None:
        pass

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionError, TimeoutError, OSError):
            pass

    def answer(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.reply(body, "application/json; charset=utf-8", status)

    def reply(self, body: bytes, mime: str, status: int = 200, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_path(self, path: Path) -> None:
        if not path.is_file():
            return self.reply(b"", "text/plain", 404)
        data = path.read_bytes()
        found = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        mime = {"mp4": "video/mp4", "png": "image/png", "jpg": "image/jpeg"}.get(path.suffix[1:], "application/octet-stream")
        if found:
            start = int(found.group(1))
            end = min(int(found.group(2) or len(data) - 1), len(data) - 1)
            return self.reply(data[start:end + 1], mime, 206, {"Content-Range": f"bytes {start}-{end}/{len(data)}"})
        self.reply(data, mime)

    def begin(self) -> tuple[str, dict[str, str]]:
        comfy = self.comfy
        if comfy._down:
            self.close_connection = True
            raise ConnectionAbortedError("offline")
        url = urlsplit(self.path)
        path = unquote(url.path)
        comfy.requests.append((self.command, path, dict(self.headers.items())))
        for name in FOREIGN_HEADERS:
            if self.headers.get(name):
                comfy.violations.append(f"{name} sent to {path}")
        query = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        if path.startswith("/api/"):
            path = path[4:]
        elif path.startswith((PLUGIN, "/jobs", "/assets")):
            comfy.violations.append(f"{path} called without /api")
        if any(part in path for part in NEVER):
            comfy.violations.append(f"forbidden route {path}")
        return path, query

    # ------------------------------------------------------------ GET

    def do_GET(self) -> None:
        comfy = self.comfy
        path, query = self.begin()
        if path == "/ws":
            return self.websocket(query.get("clientId", secrets.token_hex(8)))
        if path == "/system_stats":
            return self.answer({"system": {"os": "win32", "comfyui_version": "0.49.0", "ram_free": 1, "ram_total": 2,
                                           "argv": ["main.py"]},
                                "devices": [{"name": "cuda:0", "type": "cuda", "index": 0,
                                             "vram_total": 25_769_279_488, "vram_free": comfy.vram_free}]})
        if path == "/queue":
            return self.answer(comfy.queue)
        if path == "/history":
            limit = int(query.get("max_items") or 10_000)
            return self.answer(dict(list(comfy.history.items())[-limit:]))
        if path.startswith("/history/"):
            key = path.rsplit("/", 1)[1]
            return self.answer({key: comfy.history[key]} if key in comfy.history else {})
        if path == "/jobs" and comfy.jobs_route:
            rows = comfy.jobs(query.get("workflow_id", ""))
            total = len(rows)
            if query.get("limit"):
                rows = rows[:int(query["limit"])]
            return self.answer({"jobs": rows, "pagination": {"offset": 0, "limit": None, "total": total,
                                                             "has_more": len(rows) < total}})
        if path.startswith("/object_info"):
            return self.answer(comfy.object_info())
        if path == "/models/loras":
            return self.answer(comfy.loras)
        if path == "/assets" and comfy.lora_assets is not None:
            return self.answer({"assets": comfy.lora_assets, "total": len(comfy.lora_assets), "has_more": False})
        if path == "/settings":
            return self.answer(comfy.comfy_settings)
        if path == "/view":
            root = {"input": comfy.input, "output": comfy.output, "temp": comfy.temp}.get(query.get("type", "output"))
            if root is None:
                return self.reply(b"", "text/plain", 400)
            return self.send_path(root / query.get("subfolder", "") / Path(query.get("filename", "")).name)
        if path.startswith(PLUGIN):
            return self.plugin_get(path[len(PLUGIN):], query)
        self.answer({"error": "not found"}, 404)

    def plugin_get(self, path: str, query: dict) -> None:
        comfy = self.comfy
        if path == "/tela/studio/catalog":
            return self.answer({"ok": True, "catalog": comfy.catalog})
        if path.startswith("/tela/studio/preview/"):
            name = path.rsplit("/", 1)[1]
            if not re.fullmatch(r"[\w.-]+\.(mp4|jpg)", name):
                return self.reply(b"", "text/plain", 404)
            return self.send_path(comfy.previews / name)
        if path == "/tela/status":
            return self.answer({"ok": True, "runtime": comfy.runtime, "job": comfy.download_job,
                                "server": dict(comfy.tela)})
        if path == "/tela/gpus":
            return self.answer({"ok": True, "gpus": [{"index": 0, "name": "RTX 3090", "mem_total": 24576}],
                                "auto_vram": "22528mb", "reserve": 2.0})
        if path == "/tela/settings":
            return self.answer({"ok": True, "settings": comfy.settings})
        if path == "/media/probe":
            return self.answer({"ok": True, "fps": 24.0, "frames": 48, "duration": 2.0, "width": 64, "height": 36,
                                "has_audio": True})
        self.answer({"error": "not found"}, 404)

    # ------------------------------------------------------------ POST

    def do_POST(self) -> None:
        comfy = self.comfy
        path, query = self.begin()
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if path == "/upload/image":
            return self.upload(raw)
        if path.startswith(PLUGIN + "/production_pack/"):
            if self.headers.get("X-FeiHou-Pack") != "1":
                comfy.violations.append("pack route without its header")
                return self.answer({"error": "来源检查未通过", "diagnostic": {}}, 403)
            try:
                return self.answer(comfy.pack_route(path.rsplit("/", 1)[1], raw))
            except (ValueError, KeyError, OSError, zipfile.BadZipFile) as exc:
                return self.answer({"error": str(exc)}, 400)
        try:
            body = json.loads(raw)
        except ValueError:
            comfy.violations.append(f"POST {path} without a JSON body")
            return self.answer({"ok": False, "error": "Expecting value"}, 500)
        if path == "/prompt":
            status, data = comfy.post_prompt(body)
            if data is None:
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return None
            return self.answer(data, status)
        if path == "/queue":
            for key in body.get("delete", []):
                with comfy._lock:
                    comfy._pending = [i for i in comfy._pending if i[1] != key]
            if body.get("clear"):
                comfy.violations.append("the whole queue was cleared")
            return self.reply(b"", "text/plain")
        if path == "/interrupt":
            if not body.get("prompt_id"):
                comfy.violations.append("interrupt without a prompt id")
                comfy._interrupt.set()
            elif comfy._running and comfy._running[1] == body["prompt_id"]:
                comfy._interrupt.set()
            return self.reply(b"", "text/plain")
        found = re.fullmatch(r"/jobs/([^/]+)/cancel", path)
        if found and comfy.jobs_route:
            return self.answer({"cancelled": comfy.cancel(found.group(1))})
        if path == "/free":
            comfy.frees.append("comfy")
            if not comfy.tela["busy"]:
                comfy.tela["parked"] = comfy.tela["running"]
            return self.reply(b"", "text/plain")
        if path == "/settings":
            comfy.comfy_settings.update(body)
            return self.reply(b"", "text/plain")
        if path.startswith(PLUGIN):
            return self.plugin_post(path[len(PLUGIN):], body)
        self.answer({"error": "not found"}, 404)

    def plugin_post(self, path: str, body: dict) -> None:
        comfy = self.comfy
        if path == "/tela/studio/md_plan":
            return self.answer(comfy.md_plan(str(body.get("text") or "")))
        if path == "/tela/studio/fill_preview":
            prompt = str((body.get("form") or {}).get("prompt") or "")
            if not isinstance(body.get("form"), dict) or not isinstance(body.get("cards"), dict):
                return self.answer({"ok": False, "error": "form"}, 500)
            done = "subject_definitions" in prompt
            return self.answer({"ok": True, "prompt": prompt if done else f"subject_definitions:\n{prompt}",
                                "filled": not done, "note": ""})
        if path.startswith("/tela/studio/"):
            return self.answer({"ok": False, "error": "测试服务器没有这个功能"}, 404)
        if self.headers.get("X-FeiHou-Tela-Download") != "1":
            comfy.violations.append(f"{path} without its header")
            return self.answer({"ok": False, "error": "请从本机页面操作"}, 403)
        if path == "/tela/free":
            comfy.frees.append("tela")
            if comfy.tela["busy"]:
                return self.answer({"ok": False, "error": "tela 正在生成，生成完再清理显存。"})
            freed = comfy.tela["running"]
            comfy.tela["parked"] = freed
            return self.answer({"ok": True, "freed": freed})
        if path == "/tela/stop":
            comfy.tela.update(running=False, busy=False, parked=False)
            return self.answer({"ok": True})
        if path == "/tela/settings":
            comfy.settings = {key: body.get(key, default) for key, default in SETTINGS.items()}   # replaces everything
            return self.answer({"ok": True, "settings": comfy.settings})
        if path == "/tela/download":
            comfy.download_job = {"state": "cancelled"} if body.get("cancel") else {
                "state": "running", "stage": "下载", "done": 40, "total": 100, "speed": 5, "message": ""}
            return self.answer({"ok": True, "job": comfy.download_job})
        self.answer({"error": "not found"}, 404)

    def upload(self, raw: bytes) -> None:
        kind = self.headers.get("Content-Type", "")
        boundary = kind.partition("boundary=")[2].strip('"').encode()
        fields: dict[str, bytes] = {}
        name = "file.bin"
        for part in raw.split(b"--" + boundary)[1:-1]:
            head, _, data = part.partition(b"\r\n\r\n")
            found = re.search(rb'name="([^"]+)"', head)
            fields[found.group(1).decode()] = data[:-2]
            file = re.search(rb'filename="([^"]+)"', head)
            if file:
                name = file.group(1).decode("utf-8")
        root = self.comfy.output if fields.get("type") == b"output" else self.comfy.input
        folder = fields.get("subfolder", b"").decode("utf-8")
        media.write(root / folder / Path(name).name, fields["image"])
        self.answer({"name": Path(name).name, "subfolder": folder, "type": fields.get("type", b"input").decode()})

    # ------------------------------------------------------------ websocket

    def websocket(self, sid: str) -> None:
        key = self.headers.get("Sec-WebSocket-Key", "")
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        self.wfile.flush()
        self.close_connection = True
        sock = _Socket(self.connection, sid)
        self.comfy.attach(sock)
        try:
            while sock.open:
                first, second = self.rfile.read(2)
                if not second & 0x80:
                    self.comfy.violations.append("websocket frame without a mask")
                    break
                size = second & 0x7F
                if size == 126:
                    size = struct.unpack(">H", self.rfile.read(2))[0]
                elif size == 127:
                    size = struct.unpack(">Q", self.rfile.read(8))[0]
                mask = self.rfile.read(4)
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(size)))
                if first & 0x0F == 8:
                    sock.frame(8, data[:2])
                    break
                if first & 0x0F == 9:
                    sock.frame(10, data)
        except (ValueError, OSError, struct.error):
            pass
        finally:
            self.comfy.detach(sock)
            sock.close()
