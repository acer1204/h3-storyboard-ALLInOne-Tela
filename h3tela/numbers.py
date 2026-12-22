"""Numbers every part shares: frames, sizes, windows, owners (contract C1). Pure functions only."""
from __future__ import annotations

import math
from typing import Any

FPS = 24
MAX_FRAMES = 86400                    # the plugin cuts a longer length to one hour
MIN_FRAMES = 22
RATIOS: tuple[str, ...] = ("9:16", "3:4", "1:1", "4:3", "16:9", "21:9")
SIDES: tuple[int, ...] = (480, 544, 640, 736, 864, 1088)
DEFAULT_SIDE = 736
FRAME_MODES: tuple[str, ...] = ("fl", "t2v")
# short edges of the video card setting `size`
VIDEO_EDGES: dict[str, int] = {"360P": 360, "480P": 480, "540P": 540, "640P": 640, "720P": 720}


def round_frames(count: float) -> int:
    """Smallest 17k+5 that is not below `count`, at least 22."""
    return 17 * max(1, math.ceil((int(round(max(1, count))) - 5) / 17)) + 5


def frames_within(count: float) -> int:
    """Largest 17k+5 that is not above `count`; 0 when `count` is below the shortest length."""
    return 17 * int((count - 5) // 17) + 5 if count >= MIN_FRAMES else 0


def frames_for(seconds: float) -> int:
    """Rendered frames of a length in seconds."""
    return round_frames(float(seconds) * FPS - 0.5)


def frame_at(seconds: float) -> int:
    """Frame index of a time on the 24 fps line of an md."""
    return int(round(float(seconds) * FPS))


def block_frames(start: float, end: float) -> int:
    """Length of an md block in the film."""
    return max(1, frame_at(end) - frame_at(start))


def lead_frames(start: float, crossfade: int = 0, follows: bool = False) -> int:
    """Extra frames a crossfaded block renders before its own start."""
    return 0 if follows else max(0, min(int(crossfade or 0), frame_at(start)))


def pass_frames(start: float, end: float, crossfade: int = 0, follows: bool = False) -> int:
    """Real length of the render of one md block (architecture 8.2)."""
    return round_frames(block_frames(start, end) + lead_frames(start, crossfade, follows))


def ratio_value(ratio: str) -> float | None:
    """Width / height of a text like "16:9"; None when it is no ratio."""
    left, sep, right = str(ratio).partition(":")
    try:
        w, h = float(left), float(right)
    except ValueError:
        return None
    return w / h if sep and w > 0 and h > 0 else None


def _snap32(value: float) -> int:
    return max(64, int(round(value / 32)) * 32)


def custom_side(value: float) -> int:
    """One side of a custom size: multiple of 32 between 256 and 4096."""
    return max(256, min(4096, int(round(float(value) / 32)) * 32))


def size_for(ratio: str, side: int, cw: int, ch: int, aspect: float | None, mode: str) -> tuple[int, int] | None:
    """Pixel size of the render. None = not fixed: a pixel budget is sent, or tela decides (fl)."""
    if ratio == "custom":
        return custom_side(cw), custom_side(ch)
    side = int(side) if int(side) in SIDES else DEFAULT_SIDE
    value = ratio_value(ratio) if ratio != "auto" else None
    value = value or aspect
    if not value or value <= 0:
        return None
    if value >= 1:
        return _snap32(side * value), side
    return side, _snap32(side / value)


def area_guess(side: int) -> tuple[int, int]:
    """Rough 16:9 size for estimates when `size_for` gives None."""
    side = int(side) if int(side) in SIDES else DEFAULT_SIDE
    return _snap32(side * 16 / 9), side


def decoded_size(w: int, h: int, size: str = "720P", picture_area: float = 0) -> tuple[int, int]:
    """Size at which a reference video is read; it decides the aspect of an automatic ratio.

    picture_area    pixels of the first picture that is sent, for the card setting "like the picture"
    """
    if size == "匹配参考图" and picture_area > 0 and w > 0 and h > 0:
        scale = min(1.0, math.sqrt(picture_area / (w * h)))
        return max(32, int(w * scale) // 32 * 32), max(32, int(h * scale) // 32 * 32)
    edge = VIDEO_EDGES.get(size)
    if not edge or w <= 0 or h <= 0 or min(w, h) <= edge:
        return w, h
    long_edge = max(32, int(round(max(w, h) * edge / min(w, h) / 32)) * 32)
    return (edge, long_edge) if w <= h else (long_edge, edge)


def _latent(frames: int) -> int:
    return 2 if frames <= 5 else (frames - 5) // 17 * 5 + 2


def window_plan(frames: int, window: int, overlap: int) -> list[tuple[int, int]]:
    """Context windows of a render as pixel frames [start, end)."""
    total = _latent(int(frames))
    size = 5 * max(2, (int(window) + 3) // 17) + 2
    if total <= size or total < 12:
        return [(0, int(frames))]
    if overlap > 0:
        want = min(max(int(round(overlap * 5 / 17)), 5), size - 5)
        stride = min(max((size - want + 2) // 5 * 5, 5), size - 5)
    elif size >= 27:
        stride = size - 12
    elif size == 22:
        stride = 15
    else:
        stride = max(5, (size - 7) // 5 * 5)
    starts = list(range(0, total - size, stride))
    if not starts or starts[-1] != total - size:
        starts.append(total - size)
    span = (size - 2) // 5 * 17 + 5
    out: list[tuple[int, int]] = []
    for start in starts:
        begin = min(int(frames), int(round(start * 17 / 5)))
        out.append((begin, min(int(frames), begin + span)))
    return out


def _table(plan: list[tuple[int, int]]) -> list[dict]:
    rows: list[dict] = []
    before = 0
    for start, end in plan:
        fresh = max(start, before) if end > before else start
        rows.append({"start": start, "end": end, "new_start": fresh, "new_end": end})
        before = max(before, end)
    return rows


def window_table(frames: int, window: int, overlap: int) -> list[dict]:
    """Windows with the part each one adds to the film."""
    return _table(window_plan(frames, window, overlap))


def owner_map(blocks: list[dict], windows: list[dict]) -> list[int]:
    """Number of the md block whose prompt each window takes.

    blocks have n, start, end in seconds; the first one starts at 0 (another start is subtracted).
    """
    if not blocks:
        return []
    zero = frame_at(blocks[0]["start"])
    spans = [(b["n"], frame_at(b["start"]) - zero, block_frames(b["start"], b["end"])) for b in blocks]
    if len(windows) <= 1:
        longest = max(spans, key=lambda s: s[2])
        return [longest[0]] * len(windows)
    owners: list[int] = []
    for win in windows:
        begin, end = win["new_start"], win["new_end"]
        best = max(spans, key=lambda s: min(end, s[1] + s[2]) - max(begin, s[1]))
        owners.append(best[0])
    return owners


def nearest_ratio(w: int, h: int) -> str:
    """The one of the six ratios closest to a picture (on a log scale); "" when the size is unknown."""
    if not w or not h or w <= 0 or h <= 0:
        return ""
    value = math.log(w / h)
    return min(RATIOS, key=lambda r: abs(math.log(ratio_value(r) or 1.0) - value))


def mem_bytes(frames: int, w: int, h: int) -> int:
    """Memory the finished clip takes inside ComfyUI (float32 RGB)."""
    return int(frames) * int(w) * int(h) * 12


def clock(seconds: float) -> str:
    """mm:ss:mmm as the media trims want it."""
    ms = max(0, int(round(float(seconds) * 1000)))
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}:{ms % 1000:03d}"


def finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
