"""Storyboard md: parser, writer and small text helpers. Pure: no I/O, no app object.

The grammar is the one the Tela Studio node reads (docs/ARCHITECTURE.md 4.11). `parse` never
raises: it reports every problem it finds with its line, while the node stops at the first one.
A text without `errors` here is accepted by the node, and the values are the ones it uses.
"""
from __future__ import annotations

import copy
import hashlib
import math
import re
from typing import Any, Callable

from .errors import ApiError

FPS = 24
MIN_BLOCK_S = 0.2
MAX_PASSTHROUGH_S = 20.0
MAX_SPLIT_S = 15.0
MIN_SPLIT_S = 0.5
MAX_HOLD_S = 600.0
MAX_TEXT = 4 * 1024 * 1024
MAX_BLOCKS = 1000
CROSSFADE_RANGE = (2, 48)
CROSSFADE_DEFAULT = 12
MASK_SCALE = (60.0, 300.0)
MASK_UP = (-50.0, 50.0)
ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "9:16", "16:9", "21:9")
ASPECTS_USED = ("9:16", "3:4", "1:1", "4:3", "16:9", "21:9")      # the node ignores the others

_SENTINEL = re.compile(r"=+\s*FEIHOU_SHOT\s+(\d+)\s*=+", re.IGNORECASE)
_JOB_LINE = re.compile(r"#\s*webui-job\s*[:：]\s*(\S*)", re.IGNORECASE)
_TITLE = re.compile(r"#(?!#)\s*(\S.*)")
_SEPARATORS = re.compile(r"[\s,，;；、]+")
_RANGE_DASH = re.compile(r"\s*[-–—~～至]\s*")

_KEYS: dict[str, tuple[str, ...]] = {
    "passthrough": ("原片", "原片直出", "直出"),
    "sound": ("声音", "音频输出"),
    "hold": ("定格", "开头定格"),
    "video": ("视频", "参考视频"),
    "audio": ("音频", "音频卡"),
    "first": ("首帧", "首帧图"),
    "transition": ("转场", "过渡"),
    "face_blur": ("脸部模糊", "模糊", "blur", "faceblur"),
    "blur_people": ("模糊人物", "模糊的人", "people"),
    "face_mask": ("遮罩尺寸", "遮罩", "facemask"),
    "face_mode": ("脸部渲染", "白模模式"),
    "aspect": ("aspect_ratio", "画幅", "画幅比例", "比例"),
    "mode": ("模式",),
    "segment": ("segmentation", "分段", "分段方式"),
}
_ALIASES = {alias: key for key, names in _KEYS.items() for alias in (key, *names)}
_BLOCK_ONLY = {"range", "pictures", "continue", "relay", "split", "passthrough", "sound", "video", "first",
               "transition", "face_blur"}
_BLOCK_KEYS = _BLOCK_ONLY | {"aspect", "mode", "segment", "face_mode", "face_mask", "blur_people"}

_NO = {"0", "false", "no", "off", "否", "不", "硬切", "不用"}
_SOUND = {"source": "source", "原声": "source", "原声音频": "source",
          "generated": "generated", "生成": "generated", "生成音频": "generated"}
_VIDEO_OFF = {"none", "no", "off", "0", "false", "-", "无", "空", "不送", "不用", "关"}
_AUDIO_BLOCK = {"分块", "按分块", "跟随分镜", "跟随分块", "window", "slice", "range", "block", "blocks"}
_FADE = {"crossfade", "dissolve", "fade", "叠化", "溶解", "交叉淡化"}
_CUT = {"cut", "none", "off", "硬切", "无", "关"}
_FADE_NAMES = {"frames", "length", "帧数", "帧", "长度"}
_MODES = {"关闭": "off", "关": "off", "原生": "off", "off": "off", "none": "off",
          "人物替换": "swap", "替换": "swap", "换人": "swap", "remake": "swap", "swap": "swap"}
_MODES_GONE = {"动作迁移", "迁移", "motion", "motion_transfer"}
_SEG_KIND = {"不分段": "whole", "整段": "whole", "关闭": "whole", "关": "whole", "whole": "whole", "off": "whole",
             "帧窗口": "chain", "接续": "chain", "chain": "chain",
             "上下文窗口": "context", "上下文": "context", "context": "context"}
_SEG_NAMES = {"window": "window", "窗口": "window", "length": "length", "段长": "length", "每段帧数": "length",
              "overlap": "overlap", "重叠": "overlap",
              "chunk": "chunk", "segment": "chunk", "每段": "chunk", "每段上限": "chunk",
              "fade": "fade", "crossfade": "fade", "叠化": "fade", "叠化帧数": "fade"}
_SEG = {"chain": {"fields": ("length", "overlap"), "range": (39, 497), "overlaps": (22, 39, 5), "default": (124, 22)},
        "context": {"fields": ("window", "overlap", "chunk", "fade"), "range": (124, 362),
                    "overlaps": (22, 39, 56, 73, 90, 107), "default": (345, 73)}}
_OLD_OVERLAPS = {34: 39, 68: 73, 102: 107}
_WHITE = re.compile(r"(?:white_model|whitemodel|white|白模（深度）|白模\(深度\)|白模|深度|depth)"
                    r"(?:[,:=]?(?:depth|level|强度|深度|挡位|档位)?=?([1-6])[挡档]?)?")
_PEOPLE = re.compile(r"([0-9:.]+)s?@([0-9.]+)[:：/]([0-9.]+)")
_TAG_FIXES = tuple(
    (re.compile(rf"@\s*(?:{names})\s*(\d+)", re.IGNORECASE), re.compile(rf"<\s*(?:{chinese})\s*(\d+)\s*>"), tag)
    for names, chinese, tag in (("图片|图像|Picture|Image", "图片|图像", "Picture"),
                                ("视频|Video", "视频", "Video"),
                                ("音频|音乐|Audio", "音频", "Audio")))


class _Bad(ValueError):
    """A directive value that the node would refuse."""


# ------------------------------------------------------------------ small readers

def _lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _clean(text: Any) -> str:
    """The text without a byte order mark: with one, the node would not see a first block line."""
    text = "" if text is None else str(text)
    return text[1:] if text.startswith("\ufeff") else text


def _sentinel(line: str) -> int | None:
    found = _SENTINEL.fullmatch(line.strip())
    return int(found.group(1)) if found else None


def _directive(line: str) -> tuple[str, str] | None:
    """(key, value) of an `@key value` line; None for prompt text such as `@图片1 …`."""
    text = line.strip()
    if not text.startswith("@"):
        return None
    end = 1
    while end < len(text) and (text[end] == "_" or text[end].isascii() and text[end].isalpha()
                               or "\u4e00" <= text[end] <= "\u9fff"):
        end += 1
    if end == 1:
        return None
    rest = text[end:]
    value = rest.lstrip()
    if rest:
        if value[:1] in tuple(":：=＝"):
            value = value[1:].lstrip()
        elif value == rest:
            return None
    key = text[1:end].lower()
    return _ALIASES.get(key, key), value.strip()


def read_time(value: Any) -> float:
    """Seconds of `83`, `01:23.4` or `00:01:23.400`; ValueError for anything else."""
    text = str(value if value is not None else "").strip().replace("：", ":").replace("．", ".").replace("，", ".")
    parts = text.split(":")
    if not text or len(parts) > 3:
        raise _Bad(f"看不懂的時間「{value}」（可寫 12.5、01:12.5 或 00:01:12.500）")
    try:
        total = float(parts[-1])
        for part, unit in zip(reversed(parts[:-1]), (60, 3600)):
            total += int(part) * unit
    except ValueError:
        raise _Bad(f"看不懂的時間「{value}」（可寫 12.5、01:12.5 或 00:01:12.500）") from None
    if not math.isfinite(total):
        raise _Bad(f"看不懂的時間「{value}」")
    return total


def time_text(seconds: float) -> str:
    """`mm:ss.mmm`, the form the writer uses."""
    ms = max(0, int(round(float(seconds) * 1000)))
    return f"{ms // 60000:02d}:{ms % 60000 / 1000:06.3f}"


def _yes(value: str) -> bool:
    return value.strip().lower() not in _NO if value.strip() else True


def _equals(value: str) -> str:
    return re.sub(r"\s*[=＝:：]\s*", "=", value.strip())


def _words(value: str) -> list[str]:
    return [part for part in _SEPARATORS.split(_equals(value)) if part]


def _whole_number(text: str) -> int | None:
    return int(text) if text.isdecimal() else None


def _read_range(value: str) -> tuple[float, float]:
    parts = _RANGE_DASH.split(value.strip())
    if len(parts) != 2:
        raise _Bad("@range 要寫成「起-止」，例如 00:03.08-00:07.21")
    return read_time(parts[0]), read_time(parts[1])


def _read_pictures(value: str) -> list[int]:
    if not value or value.strip().lower() in {"none", "no", "-", "无", "空"}:
        return []
    found: list[int] = []
    for part in re.split(r"[\s,;，、]+", value.strip()):
        if not part:
            continue
        try:
            number = int(part)
        except ValueError:
            raise _Bad(f"@pictures 只能寫圖片編號，看不懂「{part}」") from None
        if not 1 <= number <= 9:
            raise _Bad(f"@pictures 的編號只能是 1–9，寫的是 {number}")
        if number not in found:
            found.append(number)
    return found


def _read_split(value: str, start: float, end: float) -> list[float]:
    points = [read_time(part) for part in re.split(r"[,，;；\s]+", value.strip()) if part]
    if not points:
        return []
    edges = [start, *points, end]
    for left, right in zip(edges, edges[1:]):
        if right <= left + MIN_SPLIT_S:
            raise _Bad("@split 的時間要落在 @range 之內、由早到晚，每段至少 0.5 秒")
        if right - left > MAX_SPLIT_S + 1e-6:
            raise _Bad(f"@split 分出的 {time_text(left)}-{time_text(right)} 超過 {MAX_SPLIT_S:.0f} 秒")
    return points


def _read_transition(value: str) -> int:
    parts = _words(value)
    kind = parts[0].lower() if parts else ""
    if kind in _CUT:
        if len(parts) > 1:
            raise _Bad("@transition cut 後面不能再寫參數")
        return 0
    if kind not in _FADE:
        raise _Bad("@transition 只能寫 crossfade 或 cut，例如 @transition crossfade,frames=12")
    if len(parts) > 2:
        raise _Bad("@transition crossfade 只有 frames 一個參數")
    frames: int | None = CROSSFADE_DEFAULT
    if len(parts) == 2:
        name, sign, raw = parts[1].partition("=")
        if sign and name.strip().lower() not in _FADE_NAMES:
            raise _Bad(f"@transition crossfade 沒有「{name}」這個參數，只能寫 frames")
        frames = _whole_number((raw if sign else name).strip().removesuffix("帧"))
    if frames is None or not CROSSFADE_RANGE[0] <= frames <= CROSSFADE_RANGE[1]:
        raise _Bad(f"疊化影格數要是 {CROSSFADE_RANGE[0]}–{CROSSFADE_RANGE[1]} 的整數")
    return frames


def _seg_unit(text: str, unit: str) -> str:
    return text.strip().lower().removesuffix(unit).removesuffix("s").strip()


def _read_segment(value: str) -> dict[str, Any]:
    parts = _words(value)
    kind = _SEG_KIND.get(parts[0].lower()) if parts else None
    if kind is None:
        raise _Bad("@segment 要先寫 whole、chain 或 context，例如 @segment context,window=192,overlap=39")
    if kind == "whole":
        if len(parts) > 1:
            raise _Bad("@segment whole 後面不能再寫參數")
        return {"kind": "whole", "window": 0, "overlap": 0}
    spec = _SEG[kind]
    names, named, bare = spec["fields"], {}, []
    for part in parts[1:]:
        name, sign, raw = part.partition("=")
        if not sign:
            bare.append(part)
            continue
        field = _SEG_NAMES.get(name.strip().lower())
        if field not in names:
            raise _Bad(f"@segment {kind} 沒有「{name}」這個參數，只能寫 {'、'.join(names)}")
        if field in named:
            raise _Bad(f"@segment 的「{name}」寫了兩次")
        named[field] = raw
    if bare:
        if named:
            raise _Bad("@segment 不能把 name=value 和沒有名稱的數字混著寫")
        if len(bare) > len(names):
            raise _Bad(f"@segment {kind} 的參數太多")
        named = dict(zip(names, bare))
    window = _whole_number(_seg_unit(named.get(names[0], str(spec["default"][0])), "帧"))
    low, high = spec["range"]
    if window is None or not low <= window <= high or (window - 5) % 17:
        raise _Bad(f"@segment {kind} 的 {names[0]} 要是 5+17N，介於 {low}–{high}（例如 124、141、192）")
    overlap_text = _seg_unit(named.get("overlap", str(spec["default"][1])), "帧")
    overlap = _whole_number(overlap_text)
    if kind == "context" and overlap_text in {str(old) for old in _OLD_OVERLAPS}:
        overlap = _OLD_OVERLAPS[int(overlap_text)]
    if overlap not in spec["overlaps"] or overlap_text != str(int(overlap_text)):
        raise _Bad(f"@segment {kind} 的 overlap 只能是 {' / '.join(map(str, spec['overlaps']))}")
    result: dict[str, Any] = {"kind": kind, "window": window, "overlap": overlap}
    extra = []
    if "chunk" in named:
        chunk = _seg_unit(named["chunk"], "秒")
        if chunk not in {"整块一次", "整块", "all", "whole"} and _whole_number(chunk) not in (20, 30, 45, 60):
            raise _Bad("@segment context 的 chunk 只能是 20、30、45、60 或 all")
        extra.append(f"chunk={chunk if chunk.isdecimal() else 'all'}")
    if "fade" in named:
        fade = _seg_unit(named["fade"], "帧")
        if fade not in ("all", "全部", "全部重叠", "6", "12", "18", "24"):
            raise _Bad("@segment context 的 fade 只能是 6、12、18、24 或 all")
        extra.append(f"fade={fade if fade.isdecimal() else 'all'}")
    if extra:
        result["extra"] = ",".join(extra)       # kept for the writer only; the Studio node does not use it
    return result


def _read_mode(value: str) -> str:
    parts = [part.lower() for part in _words(value)]
    if parts and parts[0].split("=")[0] in _MODES_GONE:
        raise _Bad("@mode 的動作遷移已被外掛移除，只能寫 swap（人物替換）或 off")
    if not parts or parts[0] not in _MODES:
        raise _Bad("@mode 只能寫 swap（人物替換）或 off（關閉）")
    if len(parts) > 1:
        raise _Bad("@mode 後面只能有一個值")
    return _MODES[parts[0]]


def _read_aspect(value: str) -> str:
    text = re.sub(r"\s+", "", value)
    for old in "：xX比":
        text = text.replace(old, ":")
    if text not in ASPECTS:
        raise _Bad(f"@aspect 只能寫 {' / '.join(ASPECTS)}")
    return text


def _read_people(value: str) -> None:
    items = [item for item in re.split(r"[,;，；\s]+", value.strip()) if item]
    if not items:
        raise _Bad("@blur_people 至少要寫一個人，例如 @blur_people 30.13@0.18:0.58")
    for item in items:
        found = _PEOPLE.fullmatch(item)
        try:
            ok = bool(found) and all(0 <= float(found.group(i)) <= 1 for i in (2, 3))
        except ValueError:
            ok = False
        if not ok:
            raise _Bad(f"@blur_people 每個人要寫成「秒@x:y」，x、y 在 0–1 之間，看不懂「{item}」")
        read_time(found.group(1))


def _read_face_blur(value: str) -> str:
    text = value.strip().lower().replace("档", "").replace("级", "")
    if text in {"0", "关", "off", "none", "no", "false", "不模糊", "无"}:
        return "off"
    if text in {"自动", "auto"}:
        return "auto"
    if _whole_number(text) in range(1, 7):
        return str(int(text))
    raise _Bad("@face_blur 只能寫 off、auto 或 1–6")


def _number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else float(value)


def _read_mask(value: str) -> list[int | float]:
    text = value.strip().replace("％", "%").replace("，", ",").replace("、", ",").replace(";", ",")
    parts = [part.strip().rstrip("%") for part in re.split(r"[,\s]+", text) if part.strip()]
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        numbers = []
    if not 1 <= len(numbers) <= 2:
        raise _Bad("@face_mask 要寫「尺寸」或「尺寸,偏移」，例如 @face_mask 130,-10")
    scale = numbers[0] * 100 if 0 < numbers[0] < 10 else numbers[0]
    up = numbers[1] if len(numbers) > 1 else 0.0
    if not MASK_SCALE[0] <= scale <= MASK_SCALE[1]:
        raise _Bad("@face_mask 的尺寸要在 60–300% 之間")
    if not MASK_UP[0] <= up <= MASK_UP[1]:
        raise _Bad("@face_mask 的偏移要在 -50–50% 之間（負數 = 往下）")
    return [_number(float(f"{scale:g}")), _number(float(f"{up:g}"))]


def _read_face(value: str) -> tuple[str, int | None]:
    text = re.sub(r"\s+", "", _equals(value).lower()).replace("，", ",")
    if text in {"off", "none", "no", "关", "关闭", "不处理", "0"}:
        return "off", None
    if text in {"blur", "模糊", "高斯", "gauss"}:
        return "white", None
    found = _WHITE.fullmatch(text)
    if not found:
        raise _Bad("@face_mode 只能寫 white（白模，可加 depth=1–6）或 off")
    return "white", int(found.group(1)) if found.group(1) else None


def _read_hold(value: str) -> float:
    text = value.strip().lower()
    if not text.endswith("ms"):
        text = text.removesuffix("秒").removesuffix("s").strip()
    try:
        seconds = read_time(text)
    except _Bad:
        raise _Bad("@hold 要寫定格秒數，例如 @hold 26.5") from None
    if not 0 <= seconds <= MAX_HOLD_S:
        raise _Bad(f"@hold 要在 0–{MAX_HOLD_S:.0f} 秒之間")
    return seconds


def fix_tags(prompt: str) -> str:
    """`@图片1` and `<视频 2>` become `<Picture 1>` and `<Video 2>`, as the node does by itself."""
    for at_form, _, tag in _TAG_FIXES:
        prompt = at_form.sub(rf"<{tag} \1>", prompt)
    for _, angle_form, tag in _TAG_FIXES:
        prompt = angle_form.sub(rf"<{tag} \1>", prompt)
    return prompt


# ------------------------------------------------------------------ parse

def new_header() -> dict[str, Any]:
    return {"fps": FPS, "aspect": "", "mode": "", "segment": None, "face": None, "depth": None, "mask": None,
            "hold": 0, "audio_block": False, "other": []}


def new_block(n: int = 1) -> dict[str, Any]:
    return {"n": n, "start": 0.0, "end": 0.0, "pictures": None, "continue": False, "relay": False,
            "passthrough": False, "sound": "", "video": True, "first": 0, "transition": 0, "aspect": "", "mode": "",
            "segment": None, "face": None, "depth": None, "mask": None, "split": [], "other": [], "prompt": "",
            "line": 0}


class _Notes:
    def __init__(self) -> None:
        self.errors: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []

    def error(self, line: int | None, block: int | None, text: str) -> None:
        self.errors.append({"line": line, "block": block, "text": text})

    def warn(self, line: int | None, block: int | None, text: str) -> None:
        self.warnings.append({"line": line, "block": block, "text": text})


def parse(text: str) -> dict[str, Any]:
    """MdDoc of the text. Problems go to `errors` (the node would refuse) and `warnings` (no effect there)."""
    notes = _Notes()
    raw = "" if text is None else str(text)
    doc: dict[str, Any] = {"title": "", "job_line": "", "header": new_header(), "blocks": [],
                           "errors": notes.errors, "warnings": notes.warnings}
    if len(raw) > MAX_TEXT:
        notes.error(None, None, "分鏡 md 太大（上限 4 MB）")
        return doc
    head: list[tuple[int, str]] = []
    parts: list[tuple[int, int, list[tuple[int, str]]]] = []
    for number, line in enumerate(_lines(_clean(raw)), 1):
        shot = _sentinel(line)
        if shot is not None:
            parts.append((shot, number, []))
        else:
            (parts[-1][2] if parts else head).append((number, line))
    _parse_header(doc, head, notes)
    if not parts:
        notes.error(None, None, "找不到分鏡分隔行：每個分鏡要以「===== FEIHOU_SHOT 01 =====」開頭")
    if len(parts) > MAX_BLOCKS:
        notes.error(parts[MAX_BLOCKS][1], None, f"分鏡塊太多（{len(parts)}），上限 {MAX_BLOCKS}")
        parts = parts[:MAX_BLOCKS]
    previous_end = 0.0
    for position, (shot, line, body) in enumerate(parts, 1):
        if shot != position:
            notes.error(line, position, f"分鏡序號應該是 {position}，寫的是 {shot}（要從 1 開始連續編號）")
        block = _parse_block(position, line, body, doc["header"], notes)
        if block["end"] > block["start"]:
            if block["start"] < previous_end - 1e-3:
                notes.error(line, position, f"第 {position} 塊從 {time_text(block['start'])} 開始，"
                                            f"早於上一塊的結束 {time_text(previous_end)}")
            previous_end = block["end"]
        doc["blocks"].append(block)
    return doc


def _parse_header(doc: dict[str, Any], lines: list[tuple[int, str]], notes: _Notes) -> None:
    header = doc["header"]
    for number, line in lines:
        text = line.strip()
        if not text:
            continue
        job = _JOB_LINE.fullmatch(text)
        if job:
            doc["job_line"] = text
            continue
        found = _directive(line)
        if found is None:
            title = _TITLE.fullmatch(text)
            if title and not doc["title"] and not header["other"]:
                doc["title"] = title.group(1).strip()
            else:
                header["other"].append(line.rstrip())
            continue
        key, value = found
        try:
            if key == "aspect":
                header["aspect"] = _read_aspect(value)
                _warn_aspect(header["aspect"], number, None, notes)
            elif key == "mode":
                header["mode"] = _read_mode(value)
            elif key == "segment":
                header["segment"] = _read_segment(value)
                _warn_segment(header["segment"], number, None, notes)
            elif key == "face_mode":
                header["face"], header["depth"] = _read_face(value)
            elif key == "face_mask":
                header["mask"] = _read_mask(value)
            elif key == "hold":
                header["hold"] = _number(_read_hold(value))
            elif key == "audio":
                if value.lower() not in _AUDIO_BLOCK:
                    raise _Bad("@audio 只能寫 block（聲音卡按每塊的 @range 截取）")
                header["audio_block"] = True
            elif key == "blur_people":
                _read_people(value)
                header["other"].append(line.strip())
                notes.warn(number, None, "@blur_people 在 Tela Studio 沒有作用（只處理每格最大的臉）")
            elif key == "fps":
                fps = _whole_number(value)
                if fps != FPS:
                    notes.warn(number, None, "@fps 沒有作用，影片固定 24 fps")
            else:
                header["other"].append(line.rstrip())
                if key in _BLOCK_ONLY:
                    notes.warn(number, None, f"@{key} 寫在第一個分鏡之前，沒有作用；請移到分鏡塊裡")
        except _Bad as error:
            notes.error(number, None, str(error))


def _warn_aspect(aspect: str, line: int, block: int | None, notes: _Notes) -> None:
    if aspect not in ASPECTS_USED:
        notes.warn(line, block, f"@aspect {aspect} 在 Tela Studio 沒有作用，會用表單的比例")


def _warn_segment(segment: dict[str, Any], line: int, block: int | None, notes: _Notes) -> None:
    if segment.get("extra"):
        notes.warn(line, block, "@segment 的 chunk 和 fade 在 Tela Studio 沒有作用")


def _parse_block(n: int, line: int, body: list[tuple[int, str]], header: dict[str, Any],
                 notes: _Notes) -> dict[str, Any]:
    block = new_block(n)
    block["line"] = line
    fields: dict[str, tuple[int, str, str]] = {}
    rest = 0
    for offset, (number, text) in enumerate(body):
        if text.strip():
            found = _directive(text)
            if found is None:
                break
            fields[found[0]] = (number, found[1], text.strip())       # the last one wins
        rest = offset + 1
    written = "\n".join(text for _, text in body[rest:]).strip()
    block["prompt"] = fix_tags(written)
    if block["prompt"] != written:
        notes.warn(line, n, f"第 {n} 塊的「@图片1」這類寫法會改成 <Picture 1>")

    def read(key: str, reader: Callable[[str], Any]) -> Any:
        """Value of a written field, or None when it is absent or wrong."""
        if key not in fields:
            return None
        try:
            return reader(fields[key][1])
        except _Bad as error:
            notes.error(fields[key][0], n, f"第 {n} 塊：{error}")
            return None

    block["passthrough"] = "passthrough" in fields and _yes(fields["passthrough"][1])
    times = read("range", _read_range)
    if "range" not in fields:
        notes.error(line, n, f"第 {n} 塊缺少 @range 起-止")
    if times:
        block["start"], block["end"] = times
        seconds = round(times[1] - times[0], 3)
        where = fields["range"][0]
        if times[0] < -1e-6:
            notes.error(where, n, f"第 {n} 塊的開始時間不能是負數")
        if seconds <= 0:
            notes.error(where, n, f"第 {n} 塊的結束時間要晚於開始時間")
        elif seconds < MIN_BLOCK_S:
            notes.error(where, n, f"第 {n} 塊只有 {seconds:.2f} 秒，至少要 {MIN_BLOCK_S} 秒")
        elif block["passthrough"] and seconds > MAX_PASSTHROUGH_S + 1e-6:
            notes.error(where, n, f"第 {n} 塊是原片直出，{seconds:.2f} 秒超過 {MAX_PASSTHROUGH_S:.0f} 秒的上限；"
                                  f"請拆成 {math.ceil(seconds / MAX_PASSTHROUGH_S)} 塊")
    if not block["prompt"] and not block["passthrough"]:
        notes.error(line, n, f"第 {n} 塊沒有提示詞（不生成的塊請寫 @passthrough）")

    if "pictures" in fields:
        block["pictures"] = read("pictures", _read_pictures)
    block["continue"] = "continue" in fields and _yes(fields["continue"][1])
    block["relay"] = "relay" in fields and _yes(fields["relay"][1])
    if times:
        block["split"] = read("split", lambda value: _read_split(value, *times)) or []
        if block["split"]:
            notes.warn(fields["split"][0], n, "@split 在 Tela Studio 沒有作用")
    if "sound" in fields:
        value = fields["sound"][1].lower()
        block["sound"] = _SOUND.get(value, "")
        if not block["sound"]:
            notes.error(fields["sound"][0], n, f"第 {n} 塊：@sound 只能寫 source（原聲）或 generated（生成）")
    if "video" in fields:
        block["video"] = fields["video"][1].lower() not in _VIDEO_OFF
        if block["video"]:
            notes.error(fields["video"][0], n, f"第 {n} 塊：@video 只能寫 none（這塊不送參考影片）")
    if "first" in fields:
        number = _whole_number(fields["first"][1])
        if number is None or not 1 <= number <= 9:
            notes.error(fields["first"][0], n, f"第 {n} 塊：@first 要寫圖片編號 1–9")
        else:
            block["first"] = number
    block["transition"] = read("transition", _read_transition) or 0
    if block["transition"] and n > 1 and block["continue"]:
        notes.error(fields["transition"][0], n, f"第 {n} 塊同時寫了 @continue 和疊化，只能選一個")
    if n == 1:
        for key in ("continue", "relay", "transition"):
            if block[key]:
                block[key] = 0 if key == "transition" else False
                notes.warn(fields[key][0], n, f"第 1 塊前面沒有畫面，@{key} 沒有作用")
    elif block["transition"] and block["passthrough"]:
        block["transition"] = 0
        notes.warn(fields["transition"][0], n, "原片直出的塊不能疊化，會用硬切")
    if "aspect" in fields:
        block["aspect"] = read("aspect", _read_aspect) or ""
        if block["aspect"]:
            _warn_aspect(block["aspect"], fields["aspect"][0], n, notes)
    block["mode"] = read("mode", _read_mode) or ""
    block["segment"] = read("segment", _read_segment)
    if block["segment"]:
        _warn_segment(block["segment"], fields["segment"][0], n, notes)
    block["mask"] = read("face_mask", _read_mask)
    face = read("face_mode", _read_face)
    if face:
        block["face"], block["depth"] = face
    blur = read("face_blur", _read_face_blur)
    if blur:
        # The old field; a @face_mode of the block or the header wins over it.
        if not face and header["face"] is None:
            block["face"] = "off" if blur == "off" else "white"
        if blur.isdecimal():
            block["other"].append(f"@face_blur {blur}")
    if "blur_people" in fields:
        before = len(notes.errors)
        read("blur_people", _read_people)
        if len(notes.errors) == before:
            block["other"].append(fields["blur_people"][2])
            notes.warn(fields["blur_people"][0], n, "@blur_people 在 Tela Studio 沒有作用（只處理每格最大的臉）")
    for key, (number, _, text) in fields.items():
        if key not in _BLOCK_KEYS:
            block["other"].append(text)
            notes.warn(number, n, f"第 {n} 塊的「{text[:40]}」不是認得的設定，外掛會忽略它，也不會當成提示詞")
    return block


# ------------------------------------------------------------------ views on a parsed doc

def effective(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Copies of the blocks with the header defaults filled in."""
    header = doc["header"]
    result = []
    for source in doc["blocks"]:
        block = copy.deepcopy(source)
        for key in ("aspect", "mode"):
            block[key] = block[key] or header[key]
        for key in ("segment", "mask"):
            if block[key] is None:
                block[key] = copy.deepcopy(header[key])
        if block["face"] is None:
            block["face"], block["depth"] = header["face"], header["depth"]
        result.append(block)
    return result


def tags(block: dict[str, Any]) -> list[str]:
    """Short labels of a block for the block list. Pass a block of `effective` to include header defaults."""
    found: list[str] = []
    if block["passthrough"]:
        found.append("原片直出")
    elif not block["video"]:
        found.append("不送影片")
    if block["pictures"] is not None:
        found.append(f"圖片 {'、'.join(map(str, block['pictures']))}" if block["pictures"] else "不送圖片")
    if block["first"]:
        found.append(f"首幀=圖片 {block['first']}")
    if block["continue"] or block["relay"]:
        found.append("接上一塊")
    if block["transition"]:
        found.append(f"疊化 {block['transition']} 幀")
    if block["sound"]:
        found.append("原聲" if block["sound"] == "source" else "生成聲音")
    if block["mode"] == "swap":
        found.append("換人")
    if block["aspect"]:
        found.append(block["aspect"])
    if block["face"]:
        found.append("不處理臉" if block["face"] == "off" else "白模")
    window = segment_window(block["segment"])
    if window:
        found.append(f"分窗口 {window[0]}/{window[1]}")
    return found


def segment_window(seg: dict[str, Any] | None) -> tuple[int, int] | None:
    """(window, overlap) in frames; None when nothing is written or the block is not divided."""
    if not seg or seg["kind"] == "whole":
        return None
    return int(seg["window"]), int(seg["overlap"])


# ------------------------------------------------------------------ write

def _field_error(field: str, text: str, block: int | None = None) -> ApiError:
    return ApiError(400, "bad_field", text, {"field": field, "block": block})


def _one_line(value: Any, field: str, block: int | None = None) -> str:
    text = str(value if value is not None else "").strip()
    if len(_lines(text)) > 1:
        raise _field_error(field, "這一欄只能有一行", block)
    return text


def _segment_line(seg: Any, field: str, block: int | None) -> str | None:
    if seg is None:
        return None
    if not isinstance(seg, dict) or seg.get("kind") not in ("whole", "chain", "context"):
        raise _field_error(field, "分段設定不正確", block)
    if seg["kind"] == "whole":
        return "@segment whole"
    name = "window" if seg["kind"] == "context" else "length"
    extra = _one_line(seg.get("extra"), field, block)
    line = f"{seg['kind']},{name}={seg.get('window')},overlap={seg.get('overlap')}" + (f",{extra}" if extra else "")
    try:
        _read_segment(line)
    except _Bad as error:
        raise _field_error(field, str(error), block) from None
    return f"@segment {line}"


def _shared_lines(source: dict[str, Any], block: int | None) -> list[str]:
    """Lines for the settings that a header and a block have in common."""
    where = "header" if block is None else f"blocks.{block - 1}"
    lines: list[str] = []
    checks: list[tuple[str, str | None, Callable[[str], Any]]] = [
        ("aspect", _one_line(source.get("aspect"), f"{where}.aspect", block) or None, _read_aspect),
        ("mode", _one_line(source.get("mode"), f"{where}.mode", block) or None, _read_mode)]
    face, depth, mask = source.get("face"), source.get("depth"), source.get("mask")
    if face is not None:
        checks.append(("face_mode", f"white,depth={depth}" if face == "white" and depth is not None else str(face),
                       _read_face))
    if mask is not None:
        if not isinstance(mask, (list, tuple)) or len(mask) != 2:
            raise _field_error(f"{where}.mask", "遮罩要是 [尺寸, 偏移]", block)
        checks.append(("face_mask", f"{mask[0]},{mask[1]}", _read_mask))
    for key, value, reader in checks:
        if value is None:
            continue
        try:
            reader(value)
        except _Bad as error:
            raise _field_error(f"{where}.{key}", str(error), block) from None
        lines.append(f"@{key} {value}")
    segment = _segment_line(source.get("segment"), f"{where}.segment", block)
    if segment:
        lines.append(segment)
    return lines


def _numbers(value: Any, field: str, block: int) -> list[Any]:
    if not isinstance(value, (list, tuple)) or any(isinstance(x, bool) or not isinstance(x, (int, float))
                                                   for x in value):
        raise _field_error(field, "這一欄要是數字清單", block)
    return list(value)


def check_prompt(prompt: str, n: int) -> str:
    """The prompt as it will stand in the md; refuses text that would change the structure of the file."""
    text = "\n".join(_lines(str(prompt or ""))).strip()
    lines = text.split("\n")
    if any(_sentinel(line) is not None for line in lines):
        raise ApiError(422, "md_invalid", f"第 {n} 塊的提示詞裡有分鏡分隔行（FEIHOU_SHOT），會把檔案切開",
                       {"block": n})
    if _directive(lines[0]) is not None:
        raise ApiError(422, "md_invalid", f"第 {n} 塊的提示詞不能以「{lines[0][:20]}」開頭，會被當成設定行",
                       {"block": n})
    return text


def write(doc: dict[str, Any]) -> str:
    """md text of an MdDoc. Blocks are numbered by position. `parse(write(doc))` gives the same content."""
    try:
        return _write(doc)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):     # a field of a wrong type
        raise _field_error("doc", "分鏡資料的格式不正確") from None


def _write(doc: dict[str, Any]) -> str:
    if not isinstance(doc, dict) or not isinstance(doc.get("blocks"), list):
        raise _field_error("doc", "分鏡資料不完整")
    header = {**new_header(), **(doc.get("header") or {})}
    title = _one_line(doc.get("title"), "title").lstrip("#").strip()
    out: list[str] = [f"# {title}"] if title else []
    if doc.get("job_line"):
        job = _one_line(doc["job_line"], "job_line")
        if not _JOB_LINE.fullmatch(job):
            raise _field_error("job_line", "任務行不正確")
        out.append(job)
    out.append(f"@fps {FPS}")
    out += _shared_lines(header, None)
    try:
        hold = float(header["hold"] or 0)
        if not 0 <= hold <= MAX_HOLD_S:
            raise ValueError
    except (TypeError, ValueError):
        raise _field_error("header.hold", f"定格秒數要在 0–{MAX_HOLD_S:.0f} 之間") from None
    if hold:
        out.append(f"@hold {hold:.3f}".rstrip("0").rstrip("."))
    if header["audio_block"]:
        out.append("@audio block")
    for line in header["other"] or []:
        text = str(line).rstrip()
        if len(_lines(text)) > 1 or _sentinel(text) is not None:
            raise _field_error("header.other", "標頭行不正確")
        out.append(text)
    out.append("")
    if len(doc["blocks"]) > MAX_BLOCKS:
        raise _field_error("blocks", f"分鏡塊太多，上限 {MAX_BLOCKS}")
    for n, source in enumerate(doc["blocks"], 1):
        if not isinstance(source, dict):
            raise _field_error("blocks", "分鏡資料不完整", n)
        out += _block_lines({**new_block(n), **source}, n)
    return "\n".join(out).rstrip("\n") + "\n"


def _block_lines(block: dict[str, Any], n: int) -> list[str]:
    where = f"blocks.{n - 1}"
    start, end = _numbers([block["start"], block["end"]], f"{where}.start", n)
    if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end < 0:
        raise _field_error(f"{where}.start", "時間不正確", n)
    out = [f"===== FEIHOU_SHOT {n:02d} =====", f"@range {time_text(start)}-{time_text(end)}"]
    if block["pictures"] is not None:
        pictures = _numbers(block["pictures"], f"{where}.pictures", n)
        if any(int(x) != x or not 1 <= x <= 9 for x in pictures):
            raise _field_error(f"{where}.pictures", "圖片編號只能是 1–9", n)
        out.append("@pictures " + (",".join(str(int(x)) for x in pictures) or "none"))
    if not block["video"]:
        out.append("@video none")
    if block["sound"]:
        if block["sound"] not in ("source", "generated"):
            raise _field_error(f"{where}.sound", "聲音只能是 source 或 generated", n)
        out.append(f"@sound {block['sound']}")
    if block["first"]:
        if block["first"] not in range(1, 10):
            raise _field_error(f"{where}.first", "首幀圖片編號只能是 1–9", n)
        out.append(f"@first {int(block['first'])}")
    out += [f"@{key}" for key in ("continue", "relay", "passthrough") if block[key]]
    if block["transition"]:
        if block["transition"] not in range(CROSSFADE_RANGE[0], CROSSFADE_RANGE[1] + 1):
            raise _field_error(f"{where}.transition", "疊化影格數要是 2–48 的整數", n)
        out.append(f"@transition crossfade,frames={int(block['transition'])}")
    out += _shared_lines(block, n)
    if block["split"]:
        out.append("@split " + ", ".join(time_text(t) for t in _numbers(block["split"], f"{where}.split", n)))
    for line in block["other"] or []:
        text = str(line).strip()
        found = None if len(_lines(text)) > 1 else _directive(text)
        if found is None or found[0] in _BLOCK_KEYS - {"blur_people", "face_blur"}:
            raise _field_error(f"{where}.other", "多餘的設定行不正確", n)
        out.append(text)
    prompt = check_prompt(block["prompt"], n)
    return out + (["", prompt, ""] if prompt else [""])


# ------------------------------------------------------------------ text helpers

def _raw_lines(text: str) -> list[str]:
    """Lines with their own line ends, split where the parser splits."""
    return re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z", text)


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _without_job_line(text: str) -> str:
    kept, in_header = [], True
    for line in _raw_lines(_clean(text)):
        if in_header and _sentinel(line) is not None:
            in_header = False
        if in_header and _JOB_LINE.fullmatch(line.strip()):
            continue
        kept.append(line)
    return "".join(kept)


def with_job_line(text: str, job_id: str) -> str:
    """The text with `# webui-job: <id>` in its header, so that every job has its own identity in the plugin."""
    if not re.fullmatch(r"[0-9A-Za-z._-]{1,80}", job_id or ""):
        raise ValueError("job id")
    lines = _raw_lines(_without_job_line(text))
    at = 0
    while at < len(lines) and not lines[at].strip():
        at += 1
    first = lines[at].strip() if at < len(lines) else ""
    at = at + 1 if _TITLE.fullmatch(first) and lines[at].endswith(("\n", "\r")) else 0
    lines.insert(at, f"# webui-job: {job_id}{_newline(text)}")
    return "".join(lines)


def map_prompts(text: str, fn: Callable[[int, str], str]) -> str:
    """Runs `fn(block number, prompt)` over every prompt body; all other bytes stay as they are."""
    text = _clean(text)
    lines = _raw_lines(text)
    out: list[str] = []
    at, n = 0, 0
    while at < len(lines):
        if _sentinel(lines[at]) is None:
            out.append(lines[at])
            at += 1
            continue
        n += 1
        out.append(lines[at])
        at += 1
        while at < len(lines) and _sentinel(lines[at]) is None and (
                not lines[at].strip() or _directive(lines[at]) is not None):
            out.append(lines[at])
            at += 1
        end = at
        while end < len(lines) and _sentinel(lines[end]) is None:
            end += 1
        body = "".join(lines[at:end])
        core = body.strip()
        if core:
            plain = "\n".join(_lines(core))
            changed = fn(n, plain)
            if changed != plain and str(changed).strip():
                new = check_prompt(changed, n).replace("\n", _newline(text))
                lead = body[:len(body) - len(body.lstrip())]
                body = lead + new + body[len(body.rstrip()):]
        out.append(body)
        at = end
    return "".join(out)


def pick_values(picks: list[int] | None, total: int) -> tuple[str, str]:
    """The node's `start` and `numbers` for a selection of blocks."""
    if picks is None:
        return "顺序生成", "1!"
    chosen = sorted({int(n) for n in picks if 1 <= int(n) <= total})
    if not chosen:
        raise ApiError(422, "md_invalid", "至少要勾選一塊", {"field": "film.picks"})
    if chosen == list(range(chosen[0], total + 1)):
        return "顺序生成", f"{chosen[0]}!"
    runs: list[list[int]] = []
    for n in chosen:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return "手动设置", ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def fingerprint(text: str) -> str:
    """The plugin's identity of an md: sha256 with CRLF read as LF."""
    return hashlib.sha256(str(text or "").replace("\r\n", "\n").encode("utf-8", "surrogatepass")).hexdigest()


def key(text: str) -> str:
    """Our identity of an md, the same with and without the job line; "" for an empty text."""
    if not str(text or "").strip():
        return ""
    return fingerprint(_without_job_line(str(text)))[:16]
