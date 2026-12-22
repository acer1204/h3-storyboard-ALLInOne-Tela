"""Measuring and sampling media with ffmpeg: probe, cuts, stills, contact sheets, tone, quiet points."""
from __future__ import annotations

import colorsys
import json
import math
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from . import ff
from .errors import ApiError

# -- cut detection ---------------------------------------------------------------------------------------------
W, H = 64, 36                     # analysed picture
PIXELS = W * H
HIST_CUT = 1.3                    # colour histogram distance (0-6): cuts between differently lit shots
GREY_MIN, GREY_RATIO = 0.04, 4.5  # grey change (0-1) and how far it stands out: cuts inside dark, similar film
HIST_SUSPECT = 0.9                # the same two rules, weaker: shown as "please check"
SUSPECT_MIN, SUSPECT_RATIO = 0.028, 3.0
SAME = 0.0006                     # smaller changes are repeated frames (24 fps film in a 60 fps file)
NEAR = 12                         # changing frames on each side that make the local median
EDGE_S = 0.2                      # no cut this close to an end
GAP_S = 0.15                      # two cuts closer than this are one
FLASH_S = 0.4                     # a longer flash: in and out within this time, same picture before and after
_BIN = bytes(i >> 4 for i in range(256))
_BIN_IDS = [bytes([i]) for i in range(16)]


def _num(value: Any) -> float:
    try:
        out = float(value)
        return out if math.isfinite(out) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _rate(value: Any) -> float:
    num, _, den = str(value or "").partition("/")
    return _num(num) / (_num(den or 1) or 1) if _num(num) > 0 else 0.0


def _clock(value: Any) -> float:
    """"00:00:05.123000000" of a matroska DURATION tag, or plain seconds."""
    total = 0.0
    for part in str(value or "").split(":"):
        total = total * 60 + _num(part)
    return total


def _ratio(w: int, h: int) -> str:
    if not (w and h):
        return ""
    try:
        from .numbers import nearest_ratio
    except ImportError:
        return ""
    return nearest_ratio(w, h)


def streams(app: Any, path: Path, extra: list[str] | None = None) -> dict:
    """Raw ffprobe answer; ApiError `unreadable` when the file is not what its extension says."""
    args, stdin = ff.source(path)
    out = ff.run(app, [*(extra or []), "-show_streams", "-show_format", "-of", "json", *args],
                 stdin=stdin, timeout=60, tool="ffprobe")
    try:
        return json.loads(out.decode("utf-8", "replace") or "{}")
    except ValueError:
        return {}


def _picture(info: dict) -> dict | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
                 and not (s.get("disposition") or {}).get("attached_pic")), None)


def _sound(info: dict) -> dict | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)


def _turn(track: dict, frames: Any = ()) -> int:
    """Degrees by which a player turns the stored picture."""
    turn = next((s["rotation"] for part in (track, *frames) for s in part.get("side_data_list") or [] if "rotation" in s),
                (track.get("tags") or {}).get("rotate", 0))
    return int(_num(turn))


def upright(app: Any, p: Path, out: Path) -> bool:
    """Writes a clip that is stored turned (a phone held upright) as it is shown; False when nothing has to be done.

    The plugin decodes the stored picture and ignores the turn, so such a clip would be rendered lying on its side.
    Every frame keeps its time.
    """
    track = _picture(streams(app, p))
    if track is None or not _turn(track) % 360:
        return False
    source, stdin = ff.source(p)
    ff.run(app, [*source, "-map", "0:v:0", "-map", "0:a:0?", "-fps_mode", "passthrough", "-c:v", "libx264", "-crf", "14",
                 "-preset", "veryfast", "-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                 "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", "-f", "mp4", "-y", str(out)],
           stdin=stdin, timeout=3600)
    return True


def probe(app: Any, p: Path) -> dict:
    """Info of 4.3. Raises `unreadable` when a picture has no picture, a video no video track and so on."""
    p = Path(p)
    kind = ff.kind_of(p)
    # the turn a camera noted in a picture (EXIF) shows up at the frame, not at the stream
    data = streams(app, p, ["-show_frames", "-read_intervals", "%+#1"] if kind == "image" else None)
    form, v, a = data.get("format") or {}, _picture(data), _sound(data)
    info = {"kind": kind, "ext": p.suffix.lower().lstrip("."), "size": p.stat().st_size, "w": 0, "h": 0,
            "duration": 0.0, "fps": 0.0, "frames": 0, "has_audio": a is not None and kind != "image", "ratio": ""}
    if kind == "audio":
        if a is None:
            raise ApiError(415, "unreadable", "這個檔案裡沒有聲音")
        info["duration"] = round(_num(a.get("duration")) or _num(form.get("duration")) or _length(app, p, "a:0"), 3)
        return info
    if v is None or not int(_num(v.get("width"))) or not int(_num(v.get("height"))):
        raise ApiError(415, "unreadable", "讀不到畫面，檔案可能已損壞，或內容與副檔名不符")
    w, h = int(v["width"]), int(v["height"])
    if abs(_turn(v, data.get("frames") or [])) % 180 == 90:
        w, h = h, w
    info.update(w=w, h=h, ratio=_ratio(w, h))
    if kind == "image":
        return info
    fps = _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate"))
    if fps > 1000:
        fps = 0.0
    # length of the picture track: a longer sound track would put frames behind the last picture
    length = _num(v.get("duration")) or _clock((v.get("tags") or {}).get("DURATION")) \
        or _num(form.get("duration")) or _length(app, p, "v:0")
    frames = int(_num(v.get("nb_frames"))) or round(length * fps)
    if not fps and length and frames:
        fps = frames / length
    info.update(duration=round(length, 3), fps=round(fps, 3), frames=frames)
    return info


def _length(app: Any, p: Path, stream: str) -> float:
    """Counts packets: a recording that was never finalised carries no length."""
    args, _ = ff.source(p)
    out = ff.run(app, ["-select_streams", stream, "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", *args],
                 timeout=120, tool="ffprobe")
    end = 0.0
    for line in out.decode("ascii", "replace").split():
        parts = line.split(",")
        end = max(end, _num(parts[0]) + (_num(parts[1]) if len(parts) > 1 else 0.0))
    return end


# -- frame changes ---------------------------------------------------------------------------------------------

class _Change:
    """Difference of one frame to the one before it."""
    __slots__ = ("t", "hist", "grey", "across", "before", "after")

    def __init__(self, t: float, hist: float, grey: float):
        self.t, self.hist, self.grey = t, hist, grey
        self.across = -1.0                       # difference between two frames before and two after, if looked at
        self.before: Any = None
        self.after: Any = None


def _grey(buf: bytes) -> array:
    return array("H", [r + g + b for r, g, b in zip(buf[0::3], buf[1::3], buf[2::3])])


def _diff(a: array, b: array) -> float:
    return sum([x - y if x > y else y - x for x, y in zip(a, b)]) / (PIXELS * 765.0)


def _changes(app: Any, p: Path, start: float, end: float, cancelled: Callable[[], bool] | None,
             progress: Callable[[float], None] | None, look: bool) -> tuple[list[_Change], float, float]:
    """(changes, fps, analysed end). `look` = also compare across possible cuts for the flash filter."""
    info = probe(app, p)
    fps = info["fps"] or 24.0
    stop = min(end, info["duration"]) if end > 0 else info["duration"]
    raw = _picture(streams(app, p)) or {}
    rate = next((r for r in (raw.get("avg_frame_rate"), raw.get("r_frame_rate")) if 0 < _rate(r) <= 1000), f"{fps:.6f}")
    fps = _rate(rate)
    # a constant grid of frames, so that frame number / fps is a time also for files with a variable rate
    chain = f"fps={rate},scale={W}:{H}:flags=area"
    args, _ = ff.source(p)
    seek = ["-ss", f"{start:.6f}"] if start > 0 else []
    limit = ["-t", f"{stop - start:.6f}"] if end > 0 and stop > start else []
    first = math.ceil(start * fps - 0.01) if start > 0 else 0
    want = max(1.0, (stop - start) * fps)
    out: list[_Change] = []
    greys: deque[array] = deque(maxlen=4)
    hist: list[int] = []
    n = 0
    size = PIXELS * 3
    with ff.ffmpeg(app, [*seek, *limit, *args, "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", chain, "-fps_mode", "passthrough",
                         "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], timeout=60, cancelled=cancelled) as proc:
        while len(buf := proc.stdout.read(size)) == size:
            grey = _grey(buf)
            bins = [c.count(i) for c in (buf[0::3].translate(_BIN), buf[1::3].translate(_BIN), buf[2::3].translate(_BIN))
                    for i in _BIN_IDS]
            if n:
                change = _Change((first + n) / fps, sum([abs(x - y) for x, y in zip(bins, hist)]) / PIXELS,
                                 _diff(grey, greys[-1]))
                out.append(change)
            greys.append(grey)
            hist = bins
            # change k lies between frames k and k+1; its far neighbours are frames k-1 and k+2
            if look and n >= 3:
                c = out[-2]
                if c.hist >= HIST_SUSPECT * 0.8 or c.grey >= SUSPECT_MIN * 0.8:
                    c.before, c.after = greys[0], greys[3]
                    c.across = _diff(c.before, c.after)
            n += 1
            if n % 24 == 0:
                proc.alive()
                if progress:
                    progress(min(0.99, n / want))
        proc.check(proc.close())
    if not n:
        raise ApiError(415, "unreadable", "讀不到這段影片的畫面")
    return out, fps, (first + n) / fps


def _base(greys: list[float], moving: list[int], place: int, i: int) -> float:
    """Median change of the frames around change i, without repeated frames and without its direct neighbours."""
    around = [greys[k] for k in moving[max(0, place - NEAR):place + NEAR + 1] if abs(k - i) > 1 and abs(k - i) <= 4 * NEAR]
    around.sort()
    m = len(around)
    if not m:
        return 1e-4
    return max(1e-4, around[m // 2] if m % 2 else (around[m // 2 - 1] + around[m // 2]) / 2)


def cuts(app: Any, p: Path, start: float = 0.0, end: float = 0.0, cancelled: Callable[[], bool] | None = None,
         progress: Callable[[float], None] | None = None) -> list[dict]:
    """Hard cuts `{t, kind, score}`; t = time of the first frame of the new shot in seconds of the file.

    kind "cut" passes one of the two rules (score >= 1), "suspect" only a weaker form of them.
    """
    p = Path(p)
    rows, _, stop = _changes(app, p, start, end, cancelled, progress, True)
    greys = [r.grey for r in rows]
    moving = [i for i, g in enumerate(greys) if g > SAME]
    found: list[tuple[_Change, float, bool]] = []
    for place, i in enumerate(moving):
        r = rows[i]
        if r.hist < HIST_SUSPECT and r.grey < SUSPECT_MIN:
            continue
        near = rows[max(0, i - 2):i + 3]
        if r.grey < max(x.grey for x in near) and r.hist < max(x.hist for x in near):
            continue                                                     # only the peak of a change counts
        ratio = r.grey / _base(greys, moving, place, i)
        by_grey = min(r.grey / GREY_MIN, ratio / GREY_RATIO)
        sure = r.hist >= HIST_CUT or by_grey >= 1
        if r.hist < HIST_CUT:
            # drawings held for some frames: every new drawing jumps like a cut, but its neighbours do the same
            like = sorted(x.grey for k, x in enumerate(rows[max(0, i - 24):i + 25], max(0, i - 24))
                          if abs(k - i) > 1 and x.grey >= 0.35 * r.grey)
            if len(like) >= 3:
                if r.grey < 1.5 * like[len(like) // 2]:
                    continue
                sure = False
        if not sure and r.hist < HIST_SUSPECT and not (r.grey >= SUSPECT_MIN and ratio >= SUSPECT_RATIO):
            continue
        if r.t < start + EDGE_S or r.t > stop - EDGE_S:
            continue
        if 0 <= r.across < 0.5 * r.grey:
            continue                                                     # one or two odd frames: a flash
        found.append((r, max(r.hist / HIST_CUT, by_grey), sure))
    # a flash that lasts longer: in and out close together with the same picture around it
    skip: set[int] = set()
    for k in range(len(found) - 1):
        a, b = found[k][0], found[k + 1][0]
        if k not in skip and b.t - a.t <= FLASH_S and a.before is not None and b.after is not None \
                and _diff(a.before, b.after) < 0.5 * min(a.grey, b.grey):
            skip.update((k, k + 1))
    rest = [f for k, f in enumerate(found) if k not in skip]
    keep = [f for f in rest if f[2]]
    out: list[tuple[_Change, float, bool]] = []
    for f in keep:
        if out and f[0].t - out[-1][0].t < GAP_S:
            if f[1] > out[-1][1]:
                out[-1] = f
            continue
        out.append(f)
    sure_times = [f[0].t for f in out]
    for f in rest:
        if not f[2] and all(abs(f[0].t - t) >= GAP_S for t in sure_times):
            out.append(f)
            sure_times.append(f[0].t)
    out.sort(key=lambda f: f[0].t)
    return [{"t": round(r.t, 3), "kind": "cut" if sure else "suspect",
             "score": round(max(score, 1.0) if sure else min(score, 0.99), 2)} for r, score, sure in out]


def still_points(app: Any, p: Path, start: float, end: float, parts: int) -> list[float]:
    """`parts` - 1 split times near the equal parts, each on the frame that changes least, so a seam is hard to see.

    A piece never becomes longer than one pass (`max_frames`) if the equal part fits into it.
    """
    p = Path(p)
    if parts < 2:
        return []
    if end <= 0:
        end = probe(app, p)["duration"]
    step = (end - start) / parts
    if step <= 0:
        raise ApiError(400, "bad_field", "範圍的結束必須在開始之後", {"field": "end"})
    rows, fps, _ = _changes(app, p, start, end, None, None, False)
    cap = float(getattr(app.cfg, "max_frames", 243) or 243) / 24
    room = min(1.0, step * 0.15)
    if step <= cap:                                       # both ends of a piece may move
        room = max(0.0, min(room, (cap - step) / 2 - 1 / fps))
    out = []
    for k in range(1, parts):
        aim = start + step * k
        near = [r for r in rows if abs(r.t - aim) <= room + 1e-6]
        best = min(near, key=lambda r: (r.grey, abs(r.t - aim))).t if near else round(aim * fps) / fps
        out.append(round(best, 3))
    return out


# -- stills ----------------------------------------------------------------------------------------------------

def fit(long_edge: int) -> str:
    """Scale filter: long edge at most this, even sides, never larger than the source; 0 = original size."""
    if not long_edge:
        return "null"
    n = int(long_edge)
    return (f"scale=w='if(gte(iw,ih),2*max(1,round(min({n},iw)/2)),-2)':"
            f"h='if(gte(iw,ih),-2,2*max(1,round(min({n},ih)/2)))':flags=lanczos")


def flat(path: Path, then: str) -> list[str]:
    """Filter arguments that put transparent parts of a picture on white before `then`."""
    if path.suffix.lower() in (".png", ".webp", ".gif"):
        return ["-filter_complex", "[0:v:0]format=rgba,split[a][b];[a]drawbox=x=0:y=0:w=iw:h=ih:c=white:t=fill:replace=1[w];"
                                   f"[w][b]overlay=format=auto,{then}[o]", "-map", "[o]"]
    return ["-map", "0:v:0", "-vf", then]


def _q(quality: float) -> str:
    return str(min(31, max(2, round((1 - quality) * 30))))


def still(app: Any, p: Path, t: float, chain: str, out: list[str], timeout: float = 60) -> bytes:
    """One frame at t; steps back when t is behind the last frame."""
    args, stdin = ff.source(p)
    if stdin is not None:
        data = ff.run(app, [*args, *flat(p, chain), "-frames:v", "1", *out, "pipe:1"], stdin=stdin, timeout=timeout)
        if data:
            return data
        raise ApiError(415, "unreadable", "讀不到這張圖片")
    chain_args = ["-map", "0:v:0", "-an", "-sn", "-vf", chain, "-frames:v", "1", *out, "pipe:1"]
    t = max(0.0, float(t))
    end = None
    for back in (0.0, 0.02, 0.06, 0.15, 0.5, 1.5):
        if back and end is None:                               # nothing at t: go to the last frames
            info = probe(app, p)
            end = min(t, info["duration"])
        at = t if end is None else end - back
        if at < 0:
            break
        data = ff.run(app, ["-ss", f"{at:.4f}", *args, *chain_args], timeout=timeout)
        if data:
            return data
    raise ApiError(415, "unreadable", f"擷取不到第 {t:.2f} 秒的畫面，影片可能已損壞")


def _jpeg(quality: float = 0.9) -> list[str]:
    return ["-f", "image2pipe", "-c:v", "mjpeg", "-q:v", _q(quality)]


def jpeg_chain(chain: str) -> str:
    return f"{chain},scale=out_range=pc:out_color_matrix=bt601,format=yuvj420p"


_PNG = ["-f", "image2pipe", "-c:v", "png"]


def frame(app: Any, p: Path, t: float, long_edge: int, quality: float = 0.9) -> bytes:
    """JPEG of the frame at t seconds; `long_edge` 0 = original size."""
    return still(app, Path(p), t, jpeg_chain(fit(long_edge)), _jpeg(quality))


def picture(app: Any, p: Path, long_edge: int) -> bytes:
    """JPEG copy of a picture on white, for the language model."""
    return still(app, Path(p), 0, jpeg_chain(fit(long_edge)), _jpeg(0.9))


def frame_png(app: Any, p: Path, t: float) -> bytes:
    """The frame at t in full size without loss."""
    return still(app, Path(p), t, "format=rgb24", _PNG)


def last_frame(app: Any, p: Path) -> bytes:
    """PNG of the very last frame."""
    p = Path(p)
    if ff.kind_of(p) == "image":
        return frame_png(app, p, 0)
    length = probe(app, p)["duration"]
    args, _ = ff.source(p)
    tmp = app.store.tmp(".png")
    try:
        for back in (0.4, 2.0, 8.0, None):
            if back is not None and length <= back:
                continue
            seek = ["-ss", f"{length - back:.4f}"] if back is not None else []
            # every frame overwrites the file, so the last one stays, whatever the container says about its length
            ff.run(app, [*seek, *args, "-map", "0:v:0", "-an", "-sn", "-vf", "format=rgb24", "-fps_mode", "passthrough",
                         "-c:v", "png", "-f", "image2", "-update", "1", "-y", _plain(tmp)], timeout=170)
            if tmp.is_file() and tmp.stat().st_size:
                return tmp.read_bytes()
        raise ApiError(415, "unreadable", "擷取不到最後一幀，影片可能已損壞")
    finally:
        tmp.unlink(missing_ok=True)


def _plain(path: Path) -> str:
    """The image2 muxer reads % in a name as a pattern."""
    return str(path).replace("%", "%%")


# -- contact sheet ---------------------------------------------------------------------------------------------

_FONT = {                                                          # 5 x 7 dots, one number per row
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14), "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (31, 2, 4, 2, 1, 17, 14), "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8), "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 2, 12), ".": (0, 0, 0, 0, 0, 12, 12), "s": (0, 0, 14, 16, 14, 1, 30),
    "-": (0, 0, 0, 31, 0, 0, 0),
}
_WHITE, _BLACK, _RED, _YELLOW = b"\xff\xff\xff", b"\x00\x00\x00", b"\xe6\x14\x14", b"\xff\xc8\x00"


class _Canvas:
    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.data = bytearray(_WHITE * (w * h))

    def box(self, x: int, y: int, w: int, h: int, colour: bytes) -> None:
        row = colour * w
        for line in range(y, y + h):
            at = (line * self.w + x) * 3
            self.data[at:at + len(row)] = row

    def paste(self, x: int, y: int, w: int, h: int, rgb: bytes) -> None:
        for line in range(h):
            at = ((y + line) * self.w + x) * 3
            self.data[at:at + w * 3] = rgb[line * w * 3:(line + 1) * w * 3]

    def text(self, x: int, y: int, text: str, dot: int) -> None:
        for ch in text:
            for r, bits in enumerate(_FONT.get(ch, _FONT["-"])):
                for c in range(5):
                    if bits >> (4 - c) & 1:
                        self.box(x + c * dot, y + r * dot, dot, dot, _BLACK)
            x += 6 * dot


def sheet(app: Any, p: Path, times: list[float], *, cuts: Any = (), suspects: Any = (), tile: int = 320,
          max_edge: int = 1600) -> bytes:
    """JPEG contact sheet: one tile per time with the time below it.

    `cuts` and `suspects` are times in seconds; the first tile after a cut gets a red frame, after a suspect a yellow one.
    """
    p = Path(p)
    times = [float(t) for t in times]
    if not times:
        raise ApiError(400, "bad_field", "至少要一個時間點", {"field": "times"})
    info = probe(app, p)
    n, gap, foot = len(times), 6, 26
    w, h, cols = _layout(info["w"], info["h"], n, tile, max_edge, gap, foot)
    chain = f"scale={w}:{h}:flags=lanczos"
    raw = ["-f", "rawvideo", "-pix_fmt", "rgb24"]
    with ThreadPoolExecutor(min(4, n)) as pool:
        tiles = list(pool.map(lambda t: still(app, p, t, chain, raw), times))
    rows = -(-n // cols)
    board = _Canvas(2 * ((cols * (w + gap) + gap + 1) // 2), 2 * ((rows * (h + gap + foot) + gap + 1) // 2))
    for i, (t, rgb) in enumerate(zip(times, tiles)):
        x, y = gap + (i % cols) * (w + gap), gap + (i // cols) * (h + gap + foot)
        before = times[i - 1] if i else None

        def follows(marks: Any) -> bool:
            return before is not None and any(before < float(m) <= t + 1e-6 for m in marks)

        colour = _RED if follows(cuts) else _YELLOW if follows(suspects) else None
        if colour:
            board.box(x - 5, y - 5, w + 10, h + 10, colour)
        board.paste(x, y, w, h, rgb)
        label = f"{t:.2f}s"
        dot = 2 if w >= len(label) * 12 else 1
        board.text(x + max(0, (w - len(label) * 6 * dot) // 2), y + h + 8, label, dot)
    return ff.run(app, ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{board.w}x{board.h}", "-i", "pipe:0",
                        "-vf", jpeg_chain("null"), "-frames:v", "1", *_jpeg(0.9), "pipe:1"], stdin=bytes(board.data), timeout=60)


def _layout(vw: int, vh: int, n: int, tile: int, max_edge: int, gap: int, foot: int) -> tuple[int, int, int]:
    """(tile width, tile height, columns): the largest tiles whose sheet stays inside max_edge x max_edge."""
    best = (0.0, 0, 0, 1)
    long_side = max(vw, vh)
    for cols in range(1, n + 1):
        rows = -(-n // cols)
        scale = min(tile / long_side, ((max_edge - 2 - gap) / cols - gap) / vw, ((max_edge - 2 - gap) / rows - gap - foot) / vh)
        if scale <= 0:
            continue
        w, h = max(16, int(vw * scale) // 2 * 2), max(16, int(vh * scale) // 2 * 2)
        # same tile size: prefer the shape with the smaller long edge
        rank = round(scale, 5) - max(cols * w, rows * h) * 1e-9
        if rank > best[0]:
            best = (rank, w, h, cols)
    if not best[1]:
        raise ApiError(400, "bad_field", "時間點太多，放不進一張聯絡表", {"field": "times"})
    return best[1], best[2], best[3]


# -- tone ------------------------------------------------------------------------------------------------------

def tone(app: Any, p: Path, t: float) -> dict:
    """Brightness and colour of the dark, middle and bright parts of a frame (or picture).

    `{t, median: 0-255, dark|mid|bright: {hue: 0-359, sat: 0-1, rgb: [r, g, b]}}`
    """
    p = Path(p)
    rgb = still(app, p, t, "scale=160:90:flags=area", ["-f", "rawvideo", "-pix_fmt", "rgb24"])
    pixels = sorted(((299 * r + 587 * g + 114 * b, r, g, b) for r, g, b in zip(rgb[0::3], rgb[1::3], rgb[2::3])))
    n = len(pixels)

    def part(low: float, high: float) -> dict:
        some = pixels[int(n * low):max(int(n * low) + 1, int(n * high))]
        r, g, b = (sum(x[i] for x in some) / len(some) for i in (1, 2, 3))
        hue, sat, _ = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        return {"hue": round(hue * 360) % 360, "sat": round(sat, 2), "rgb": [round(r), round(g), round(b)]}

    return {"t": round(float(t), 3), "median": round(pixels[n // 2][0] / 1000),
            "dark": part(0, 0.25), "mid": part(0.4, 0.6), "bright": part(0.92, 0.995)}
