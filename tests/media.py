"""Small test media made on the fly. Nothing here is committed as a binary file."""
from __future__ import annotations

import atexit
import math
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import wave
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
HAVE_FFMPEG = bool(FFMPEG and FFPROBE)
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}

SHARED = "TELA_TEST_MEDIA"         # set by __main__: all processes use one folder, so each clip is made once
_DIR = Path(os.environ.get(SHARED) or tempfile.mkdtemp(prefix="h3tela_media_"))
_LOCK = threading.Lock()
if SHARED not in os.environ:
    atexit.register(shutil.rmtree, _DIR, True)


def png(w: int = 64, h: int = 64, seed: int = 0) -> bytes:
    """A valid RGB PNG; another seed gives other bytes."""
    row = bytearray([0])
    for x in range(w):
        row += bytes(((x * 3 + seed * 41) % 256, (seed * 83 + 40) % 256, (x + seed * 17) % 256))
    body = zlib.compress(bytes(row) * h)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    head = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", body) + chunk(b"IEND", b"")


def wav(seconds: float = 2.0, hz: float = 440.0, rate: int = 8000) -> bytes:
    path = _DIR / f"tone_{seconds}_{hz}_{rate}.wav"
    with _LOCK:
        if not path.exists():
            with wave.open(str(_part(path)), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(b"".join(
                    struct.pack("<h", int(12000 * math.sin(2 * math.pi * hz * i / rate)))
                    for i in range(int(seconds * rate))))
            _ready(path)
    return path.read_bytes()


def step_hz(second: int) -> int:
    """Frequency of the stepped tone in the given second: the sound tells which second it is."""
    return 400 + 100 * second


def _steps_wav(seconds: int) -> Path:
    path = _DIR / f"steps_{seconds}.wav"
    if not path.exists():
        rate = 16000
        with wave.open(str(_part(path)), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            data = bytearray()
            for s in range(seconds):
                hz = step_hz(s)
                for i in range(rate):
                    data += struct.pack("<h", int(12000 * math.sin(2 * math.pi * hz * i / rate)))
            out.writeframes(bytes(data))
        _ready(path)
    return path


def _part(path: Path) -> Path:
    return path.with_name(f"{os.getpid()}_{path.name}")


def _ready(path: Path) -> None:
    """Moves the finished file to its name; when another process was faster, its file is just as good."""
    try:
        os.replace(_part(path), path)
    except OSError:
        if not path.exists():
            raise


def clip(frames: int = 48, w: int = 64, h: int = 36, *, audio: str = "tone", fps: int = 24,
         cuts: tuple[float, ...] = (), tag: str = "") -> bytes:
    """An H.264 mp4. audio: "" none, "tone" 1 kHz, "steps" one frequency per second (step_hz).

    cuts = seconds at which the picture changes hard. tag makes the bytes unique.
    """
    if not HAVE_FFMPEG:
        body = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + f"{frames}{w}{h}{audio}".encode()
        return body + _free(tag)
    name = f"clip_{frames}_{w}x{h}_{audio}_{fps}_{'-'.join(map(str, cuts))}.mp4"
    path = _DIR / name
    with _LOCK:
        if not path.exists():
            seconds = frames / fps
            args = [FFMPEG, "-v", "error", "-y"]
            if cuts:
                edges = [0.0, *cuts, seconds]
                colors = ["0x203040", "0xd0c050", "0x903020", "0x30a060", "0x8040c0"]
                parts = []
                for i, (a, b) in enumerate(zip(edges, edges[1:])):
                    args += ["-f", "lavfi", "-i", f"color=c={colors[i % 5]}:s={w}x{h}:r={fps}:d={b - a:.4f}"]
                    parts.append(f"[{i}:v]")
                graph = "".join(parts) + f"concat=n={len(parts)}:v=1:a=0[v]"
                video, count = ["-filter_complex", graph, "-map", "[v]"], len(parts)
            else:
                args += ["-f", "lavfi", "-i", f"testsrc=s={w}x{h}:r={fps}:d={seconds + 1:.4f}"]
                video, count = ["-map", "0:v"], 1
            if audio == "steps":
                args += ["-i", str(_steps_wav(math.ceil(seconds) + 1))]
            elif audio:
                args += ["-f", "lavfi", "-i", f"sine=f=1000:r=48000:d={seconds:.4f}"]
            args += video
            if audio:
                args += ["-map", f"{count}:a", "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-ar", "48000",
                         "-t", f"{seconds:.4f}"]
            args += ["-frames:v", str(frames), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                     "-g", "12", str(_part(path))]
            subprocess.run(args, check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, **NO_WINDOW)
            _ready(path)
    return path.read_bytes() + _free(tag)


def _free(tag: str) -> bytes:
    """An mp4 "free" box: players skip it, the hash of the file changes."""
    if not tag:
        return b""
    data = tag.encode()
    return struct.pack(">I", 8 + len(data)) + b"free" + data


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def probe(path: Path) -> dict:
    """{frames, seconds, w, h, audio} of a file by ffprobe."""
    import json

    out = subprocess.run([FFPROBE, "-v", "error", "-count_packets", "-show_entries",
                          "stream=codec_type,width,height,nb_read_packets,duration:format=duration",
                          "-of", "json", str(path)], check=True, capture_output=True, timeout=60,
                         stdin=subprocess.DEVNULL, **NO_WINDOW).stdout
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    return {"frames": int(video["nb_read_packets"]), "seconds": float(data["format"]["duration"]),
            "w": int(video["width"]), "h": int(video["height"]),
            "audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def tone_at(path: Path, start: float, length: float = 0.4) -> float:
    """Main frequency of a stretch of sound by zero crossings; 0.0 = silence."""
    rate = 16000
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-ss", f"{start:.4f}", "-t", f"{length:.4f}",
                          "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", str(rate), "-"],
                         check=True, capture_output=True, timeout=60, stdin=subprocess.DEVNULL, **NO_WINDOW).stdout
    samples = struct.unpack(f"<{len(raw) // 2}h", raw[:len(raw) // 2 * 2])
    if not samples or max(map(abs, samples)) < 200:
        return 0.0
    ups = [i for i in range(1, len(samples)) if samples[i - 1] < 0 <= samples[i]]
    return (len(ups) - 1) * rate / (ups[-1] - ups[0]) if len(ups) > 2 else 0.0


def hang_up(sock: socket.socket, *, wait: float = 0.0) -> None:
    """Closes a connection without leaving it in TIME_WAIT.

    The tests make thousands of short connections; Windows has 16384 local ports and keeps a used one for two
    minutes, so normal closing would leave the whole PC without ports. wait = seconds for the other side to close first.
    """
    try:
        if wait:
            sock.settimeout(wait)
            while sock.recv(65536):
                pass
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if os.name == "nt" else "ii", 1, 0))
    except OSError:
        pass
    sock.close()


class QuietServer(ThreadingHTTPServer):
    """Server of the fakes: ends connections with hang_up."""

    daemon_threads = True
    block_on_close = False

    def shutdown_request(self, request: Any) -> None:
        hang_up(request, wait=0.5)
