"""Cleans and checks one prompt (one part of a windowed prompt). Pure. PROMPTING.md section 9.

Findings are written in Traditional Chinese for the page; the repair call converts them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .hans import to_hans

SIX = ("subject_definitions", "summary", "retention_analysis", "detailed_description",
       "overall_soundscape", "non_diegetic_music")
THREE = ("integrated_multimodal_description", "overall_soundscape", "non_diegetic_music")
VISIBLE = ("fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference")
AUDIBLE = ("fully_copy", "partially_copy", "reference", "weak_reference")
TASKS = ("reference generation", "video editing", "video continuation", "keyframe completion", "audio reuse",
         "audio reference", "character replacement", "background replacement")
SPEECH_CPS = 4.5            # Chinese characters per second that still sound natural


@dataclass
class Spec:
    """One prompt to write or to check. ARCHITECTURE.md section 7.5; the fields after `whole` are additions."""
    unit: int
    profile: str
    seconds: float
    facts: list[str] = field(default_factory=list)
    images: list[tuple[str, bytes]] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    must_tags: list[str] = field(default_factory=list)
    lines: list[dict[str, Any]] = field(default_factory=list)
    shots: int | None = None
    time_rule: str = "none"
    audio: str = "none"
    values: dict[str, str] = field(default_factory=dict)
    extra: list[str] = field(default_factory=list)
    wish: str = ""
    lang: str = "zh"
    note: str = ""
    whole: bool = False
    white: bool = False             # the head in video 1 is replaced by a grey model
    timed: bool = False             # lines "[mm:ss.xx-mm:ss.xx] …" are allowed (Remake expressions)
    handheld: bool = False          # adds the camera section of the dance skill
    free_lines: bool = False        # the model may invent dialogue
    hide_looks: bool = False        # looks of card persons must not be described
    align: str = ""                 # first line for first/last frames, written by the server; {N} = last shot
    defs: str = ""                  # subject_definitions shared by all parts of a windowed prompt


# ---------------------------------------------------------------- what a profile demands

def names_of(spec: Spec) -> tuple[str, ...]:
    return THREE if spec.profile == "frames" else SIX


def is_swap(spec: Spec) -> bool:
    return spec.profile.startswith("swap.") and spec.profile != "swap.remake"


def english(spec: Spec) -> bool:
    return spec.lang == "en" or spec.profile.endswith(".remake")


def task_prefix(spec: Spec) -> str:
    """What `summary` begins with; "" for the three-field format."""
    if spec.profile == "frames":
        return ""
    if spec.profile.endswith(".remake"):
        return "[video editing + character replacement]"
    base = "video editing" if spec.profile.startswith("swap.") else "reference generation"
    extra = {"reuse": " + audio reuse", "timbre": " + audio reference"}.get(spec.audio, "")
    return f"[{base}{extra}]"


def video_rel(spec: Spec) -> str:
    """Demanded relation of <Video 1>; "" = free."""
    if is_swap(spec):
        return "weak_reference"
    return "fully_preserved" if spec.profile.startswith("transfer") or spec.profile.endswith(".remake") else ""


def audio_rels(spec: Spec) -> tuple[str, ...]:
    """Allowed relations of the audio tags; the first one is written when another is found."""
    if spec.audio == "timbre":
        return ("reference",)
    return ("partially_copy", "fully_copy") if spec.audio == "reuse" else AUDIBLE


def line_text(line: dict[str, Any]) -> str:
    """Spoken text on one line; Chinese in simplified characters."""
    text = re.sub(r"\s+", " ", str(line.get("text", ""))).replace("<", "").replace(">", "").strip()
    return to_hans(text) if re.search("chinese|中文|mandarin|cantonese", str(line.get("lang") or "Chinese"), re.I) else text


def spoken(line: dict[str, Any]) -> str:
    return f"<d>[{line.get('lang') or 'Chinese'}] {line_text(line)}</d>"


# ---------------------------------------------------------------- patterns

_TAG = re.compile(r"<(Subject|Picture|Video|Audio) (\d+)>")
_LEGAL = re.compile(r"^(?:(?:Subject|Picture|Video|Audio) \d+|/?d|scenetrans|cutoff)$")
_KINDS = {"图片": "Picture", "圖片": "Picture", "图": "Picture", "image": "Picture", "picture": "Picture", "视频": "Video",
          "影片": "Video", "視頻": "Video", "video": "Video", "音频": "Audio", "音訊": "Audio", "audio": "Audio",
          "主体": "Subject", "subject": "Subject"}
_KIND = "|".join(sorted(_KINDS, key=len, reverse=True))
_LOOSE = re.compile(rf"<\s*({_KIND})\s*[_#:]?\s*(\d+)\s*>|@\s*({_KIND})\s*(\d+)|[\[［【]\s*({_KIND})\s*(\d+)\s*[\]］】]", re.I)
_BARE = re.compile(r"(?<![<\w])(Subject|Picture|Video|Audio) (\d+)(?![>\w])")
_SHOT = re.compile(r"\[Shot (\d+)\]")
_SHOT_ANY = re.compile(r"[\[【［]\s*(?:shot|镜头|分镜)\s*(\d+)\s*[\]】］]|^[ \t]*(?:shot|镜头|分镜)\s*(\d+)\s*[:：][ \t]*", re.I | re.M)
_CLOCK = r"(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?"
# the time after [Shot N]; of a range "00:02-00:05" the start counts
_HEAD_TIME = re.compile(rf"\s*[,，、:：]?\s*(?:At|在|于)?\s*[(（\[［【]?\s*(?:At\s+)?{_CLOCK}"
                        r"(?:\s*[-–—~至到]+\s*\d{1,2}:\d{2}(?:[.:]\d{1,3})?)?\s*[)）\]］】]?\s*(?:秒|处|时)?\s*[-–—,，、:：]?[ \t]*", re.I)
_HEAD_SEC = re.compile(r"\s*[,，、:：]?\s*(?:(?:At|在|于)\s*(\d+(?:\.\d+)?)\s*(?:seconds?\b|s\b|秒)\s*[,，、:：]?"
                       r"|[(（\[［【]?\s*(\d+(?:\.\d+)?)\s*(?:s|秒)?\s*[-–—~至到]\s*\d+(?:\.\d+)?\s*(?:seconds?|s|秒)\s*[)）\]］】,，:：])"
                       r"\s*[,，、:：]?[ \t]*", re.I)
_AT = re.compile(rf"\bAt {_CLOCK}\s*[,，]?\s*", re.I)
_RANGE = re.compile(rf"[\[［【(（]\s*{_CLOCK}\s*[-–—~至到]+\s*{_CLOCK}\s*[\]］】)）]")
_TIMED = re.compile(r"^\[(\d{2}):(\d{2}\.\d{2,3})-(\d{2}):(\d{2}\.\d{2,3})\]\s*")
_LOOSE_TIME = re.compile(r"(?<!\d)\d{1,2}:\d{2}[.:]\d{2,3}(?!\d)|(?<![\d:])00:\d{2}(?!\d)|第\s*\d+(?:\.\d+)?\s*秒"
                         r"|\d+(?:\.\d+)?\s*(?:s|秒)?\s*[-–—~至到]\s*\d+(?:\.\d+)?\s*(?:秒|s\b)")
_RETAIN = re.compile(r"^(<(Subject|Picture|Video|Audio) (\d+)>)\s*([(（][^)）\n]*[)）])?\s*"
                     # models often write "<Subject 1> fully_preserved - …": without a colon only a known marker counts
                     r"(?:[:：]\s*|[-–—=]*\s*(?=(?:fully|partially|attribute|weak)[_\- ]|(?:fully_|partially_)|完全|部分|属性迁移|弱参考))"
                     r"((?i:(?:fully|partially)[_\- ]?(?:preserved|copy|copied)|attribute[_\- ]?transfer|weak[_\- ]?reference)"
                     r"|[A-Za-z_]+|完全保留|部分保留|属性迁移|弱参考|完全复制|部分复制|参考)\s*(?:[-–—:：,，]+\s*|(?=\n|$)"
                     # a legal marker is clear without a separator too
                     r"|(?i:(?<=[_ \-]preserved)|(?<=[_ \-]copy)|(?<=[_ \-]transfer)|(?<=[_ \-:：]reference))(?=[\s(（\u3400-\u9fff]))")
_ONE_LINE = re.compile(r"(?<=[。；;.!！])[ \t]*(?=<(?:Subject|Picture|Video|Audio) \d+>\s*(?:[(（][^)）\n]*[)）])?\s*"
                       r"(?:[:：=]|是|为|is\b|refers to\b|(?:fully|partially|attribute|weak)[_\- ]))")
_MARKERS_ZH = {"完全保留": "fully_preserved", "部分保留": "partially_preserved", "属性迁移": "attribute_transfer",
               "弱参考": "weak_reference", "完全复制": "fully_copy", "部分复制": "partially_copy", "参考": "reference"}
_SX = re.compile(r"[(（]\s*(S\d+(?:\s*[,，、]\s*S\d+)*)\s*[)）]")
_SLOT = re.compile(r"[\"“「『]?\{\{?\s*(L\d+)\s*\}?\}[\"”」』]?")
_SPOKEN = re.compile(r"<d>(.*?)</d>", re.S | re.I)
_CJK = re.compile(r"[\u3400-\u9fff]")
_GATE = re.compile(r"绝不允许|必须落在|一律为[男女]声|不出现[男女]声|无[男女]声|禁止出现[男女]声|不占说话人编号|must never be rendered|"
                   r"no (?:male|female) voice|male-sounding|female-sounding|androgynous", re.I)
# what a model writes after the last field when its rules speak of other outputs: "facts：" alone on a line, "Human:";
# only names that no description of music uses, because a part of the music may have a heading too
_AFTER = re.compile(r"\n[ \t]*\n[ \t]*(?:(?:facts?|happening|wish|rules?|output|analysis|(?:已知)?事实|剧情[^\n:：]{0,12}|分支[^\n:：]{0,12}|用户要求|自检|检查结果)[ \t]*[:：][ \t]*(?=\n|$)|(?:Human|User|Assistant|System)[ \t]*[:：])", re.I)
_KEY = "\x01%d\x01"                 # stands for a <d> block while the rest is checked


def _heads(names: tuple[str, ...]) -> re.Pattern[str]:
    either = "|".join(n.replace("_", r"[_ ]") for n in names)
    return re.compile(rf"^[ \t]*(?:(?:[#>*\-]+|\d+[.、)])[ \t]*)*({either})[ \t]*[*`]*[ \t]*(?:[:：][ \t]*[*`]*[ \t]*|$)", re.I | re.M)


_HEADS = {SIX: _heads(SIX), THREE: _heads(THREE)}


def any_field(text: str) -> bool:
    """True when at least one field name of the two formats stands in the text."""
    return any(head.search(text) for head in _HEADS.values())


def has_fields(text: str) -> bool:
    """True when a text is written in one of the two formats (at least two field names)."""
    return any(len({m.group(1).lower() for m in head.finditer(text)}) >= 2 for head in _HEADS.values())


def clean(text: str) -> str:
    """Removes what a model adds around a prompt."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").replace("\x01", "")
    text = re.sub(r"<think>.*?(?:</think>|\Z)", "", text, flags=re.S | re.I)
    text = re.sub(r"^.*?</think>", "", text, count=1, flags=re.S | re.I)
    text = re.sub(r"^[ \t]*(?:```|~~~)[^\n]*$", "", text, flags=re.M)
    text = text.replace("**", "").replace("`", "")
    return to_hans(text).strip()


def split_fields(text: str, names: tuple[str, ...]) -> list[tuple[str, str]]:
    """(name, body) in the order found; a second copy of the whole prompt is dropped."""
    hits = [(m.group(1).lower().replace(" ", "_"), m.start(), m.end()) for m in _HEADS[names].finditer(text)]
    seen: set[str] = set()
    for i, (name, start, _) in enumerate(hits):
        if name in seen and name == names[0] and len(seen) == len(names):
            hits, text = hits[:i], text[:start]
            break
        seen.add(name)
    return [(name, text[end:hits[i + 1][1] if i + 1 < len(hits) else len(text)].strip())
            for i, (name, _, end) in enumerate(hits)]


def join_fields(parts: list[tuple[str, str]]) -> str:
    return "\n\n".join(f"{name}:\n{body}" for name, body in parts)


def field_of(text: str, name: str) -> str:
    """Body of one field, "" when it is missing."""
    names = THREE if name == THREE[0] else SIX
    return next((body for n, body in split_fields(text, names) if n == name), "")


def _ms(minutes: str, seconds: str, rest: str | None) -> int:
    return int(minutes) * 60000 + int(seconds) * 1000 + int(((rest or "") + "000")[:3])


def head_time(text: str) -> tuple[int, int] | None:
    """(milliseconds, length) of the time that a text begins with, as after `[Shot N]`; of a range the start counts."""
    m = _HEAD_TIME.match(text)
    if m:
        return _ms(*m.groups()), m.end()
    m = _HEAD_SEC.match(text)
    return (round(float(m.group(1) or m.group(2)) * 1000), m.end()) if m else None


def _clock(ms: int) -> str:
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


# ---------------------------------------------------------------- the check

class _Run:
    def __init__(self, text: str, spec: Spec):
        self.spec = spec
        self.names = names_of(spec)
        self.main = self.names[3] if len(self.names) == 6 else self.names[0]
        self.raw = text
        self.parts: list[list[str]] = []
        self.spoken: list[str] = []
        self.errors: list[tuple[str, str, int]] = []
        self.warnings: list[tuple[str, str, int]] = []
        self.fixed: list[str] = []
        self.text = ""
        self.align = ""                     # spec.align with the number of the last shot
        self.at: dict[str, tuple[int, int]] = {}

    # -- helpers

    def note(self, text: str) -> None:
        if text not in self.fixed:
            self.fixed.append(text)

    def err(self, code: str, text: str, pos: int = -1) -> None:
        self.errors.append((code, text, pos))

    def warn(self, code: str, text: str, pos: int = -1) -> None:
        self.warnings.append((code, text, pos))

    def body(self, name: str) -> str:
        return next((p[1] for p in self.parts if p[0] == name), "")

    def put(self, name: str, body: str) -> None:
        for part in self.parts:
            if part[0] == name:
                part[1] = body
                return

    def each(self, fn: Any, note: str, only: tuple[str, ...] = ()) -> None:
        """Applies a text function to the bodies; `note` is recorded when something changed."""
        for part in self.parts:
            if only and part[0] not in only:
                continue
            new = fn(part[1])
            if new != part[1]:
                part[1] = new
                self.note(note)

    # -- step 1: repairs without the model

    def hide_lines(self, text: str) -> str:
        """Locked lines become {{Ln}}, other spoken text a key, so that no repair touches them."""
        text = re.sub(r"<d>\s*(?:\[[^\]\n]*\]\s*)?(\{\{\s*L\d+\s*\}\})\s*</d>", r"\1", text)
        waiting = [(line["id"], re.sub(r"\s+", "", spoken(line))) for line in self.spec.lines]
        known = {want: id for id, want in waiting}

        def swap(match: re.Match[str]) -> str:
            block = "<d>" + re.sub(r"\s+", " ", match.group(1)).strip() + "</d>"
            plain = re.sub(r"\s+", "", block)
            for i, (id, want) in enumerate(waiting):
                if plain == want:
                    waiting.pop(i)
                    return "{{" + id + "}}"
            if plain in known:                          # a line said twice
                return "{{" + known[plain] + "}}"
            self.spoken.append(block)
            return _KEY % (len(self.spoken) - 1)

        return _SLOT.sub(r"{{\1}}", _SPOKEN.sub(swap, text))

    def show_lines(self, text: str) -> str:
        for line in self.spec.lines:
            text = text.replace("{{" + line["id"] + "}}", spoken(line))
        return re.sub("\x01(\\d+)\x01", lambda m: self.spoken[int(m.group(1))], text)

    def structure(self) -> None:
        found = split_fields(self.raw, self.names)
        for name, body in found:
            self.parts.append([name, body])
        if not self.by_hand and self.parts and self.parts[-1][0] == self.names[-1]:
            body = self.parts[-1][1]
            tail = _AFTER.search(body)
            if tail and body[:tail.start()].strip():
                self.parts[-1][1] = body[:tail.start()].strip()
                self.note("去掉最後多出來的段落")
        order = [p[0] for p in self.parts]
        if len(set(order)) == len(order) and order != [n for n in self.names if n in order]:
            self.parts.sort(key=lambda p: self.names.index(p[0]))
            self.note("段落順序已改正")
        if not self.parts:
            return
        # the two sound fields are the ones a model forgets; their text follows from the settings,
        # except the sounds of a film whose sound is generated: only the model can write those
        for name in self.names[-2:]:
            if name == "overall_soundscape" and not self.body(name) and self.spec.audio in ("generate", "timbre") \
                    and not self.spec.profile.endswith(".remake"):
                continue
            if name not in order:
                self.parts.append([name, ""])
                self.parts.sort(key=lambda p: self.names.index(p[0]))
            if not self.body(name):
                self.put(name, self.sound(name))
                self.note(f"已補上 {name}")
        if self.spec.audio == "none" and self.spec.profile == "frames":
            for name in self.names[-2:]:
                if not re.fullmatch(r"N/A\.?", self.body(name)):
                    self.put(name, "N/A")
                    self.note("沒有聲音，兩個聲音段落改成 N/A")
        if self.spec.defs and self.body("subject_definitions") != self.spec.defs:
            if any(p[0] == "subject_definitions" for p in self.parts):
                self.put("subject_definitions", self.spec.defs)
            else:
                self.parts.insert(0, ["subject_definitions", self.spec.defs])

    def sound(self, name: str) -> str:
        spec = self.spec
        if spec.profile.endswith(".remake"):
            return "The original sound of <Video 1>." if name == "overall_soundscape" else "None."
        if spec.audio == "reuse":
            return "The original sound of <Audio 1>." if english(spec) else "直接使用 <Audio 1>。"
        return "N/A"

    def tidy(self) -> None:
        """Spelling of tags, markers and separators."""
        def tags(text: str) -> str:
            def tag(m: re.Match[str]) -> str:
                kind, number = next((m.group(i), m.group(i + 1)) for i in (1, 3, 5) if m.group(i))
                return f"<{_KINDS[kind.lower()]} {int(number)}>"
            return _LOOSE.sub(tag, text)

        self.each(tags, "標籤寫法已統一")
        if len(self.names) == 6:
            self.each(lambda t: _BARE.sub(r"<\1 \2>", t), "標籤寫法已統一")
        self.each(lambda t: _SHOT_ANY.sub(lambda m: f"[Shot {int(m.group(1) or m.group(2))}]" + (" " if m.group(2) else ""), t), "鏡頭標記已統一")
        self.each(lambda t: re.sub(r"^[ \t]*(?:[-*•]|\d+[.、)])[ \t]+(?=<)", "", t, flags=re.M), "去掉行首符號")
        self.each(lambda t: re.sub(r"^[ \t]*#+[ \t]*", "", t, flags=re.M), "去掉 Markdown 符號")
        self.each(lambda t: re.sub(r"^[ \t]*(?:@[A-Za-z_]+\b[^\n]*|={5,}[^\n]*|\|\|[ \t]*)(?:\n|$)", "", t, flags=re.M).strip(),
                  "去掉 @ 指令和分隔線")
        self.each(lambda t: re.sub(r"[，、；：]\s*(?=[，。；：、])", "", t), "標點已修正")
        self.each(lambda t: re.sub(r"\n{3,}", "\n\n", t), "去掉多餘空行")
        self.each(self.ranges, "時間標記已整理")
        self.each(lambda t: re.sub(r"[ \t]*" + _SX.pattern, "", t), "去掉保留分析裡的說話人編號", ("retention_analysis",))

    def ranges(self, text: str) -> str:
        """[mm:ss-mm:ss] at the start of a line: one spelling when allowed, else removed."""
        if self.spec.timed:
            text = re.sub(rf"(\[Shot \d+\])[ \t]*(?={_RANGE.pattern})", r"\1\n", text)
        out = []
        for line in text.split("\n"):
            m = _RANGE.match(line.strip())
            if m:
                rest = line.strip()[m.end():].lstrip(" ,，:：")
                g = m.groups()
                a, b = _ms(*g[:3]), _ms(*g[3:])
                line = f"[{_clock(a)[:-1]}-{_clock(b)[:-1]}] {rest}" if self.spec.timed else rest
            out.append(line)
        return "\n".join(out)

    def shots(self) -> None:
        """Every [Shot N] starts a line; times as demanded."""
        spec, body = self.spec, self.body(self.main)
        if not body:
            return
        body = re.sub(r"(?<=[。.!！?？”\"」\x01}])[ \t]*(?=\[Shot \d+\])", "\n", body)
        if not re.search(r"^\[Shot \d+\]", body, re.M) and spec.shots in (None, 1) and not _SHOT.search(body):
            body = "[Shot 1] " + body
            self.note("已補上 [Shot 1]")
        body = re.sub(rf"^(\[Shot \d+\])\s*\n\s*(?=[(（]?(?:At\s+)?{_CLOCK})", r"\1 ", body, flags=re.M)
        lines, times = [], False
        for line in body.split("\n"):
            m = _SHOT.match(line.lstrip())
            if m:
                line = line.lstrip()
                number, rest = int(m.group(1)), line[m.end():]
                time = head_time(rest)
                if time:
                    ms, rest = time[0], rest[time[1]:]
                    if number == 1 or spec.time_rule == "none":
                        times = True
                        line = f"[Shot {number}] {rest}"
                    else:
                        line = f"[Shot {number}] At {_clock(ms)}, {rest}"
                else:
                    line = f"[Shot {number}] {rest.lstrip(' ,，:：')}"
            lines.append(line)
        body = "\n".join(lines)
        if spec.time_rule == "none":
            cut = _AT.sub("", body)
            times, body = times or cut != body, cut
        if times:
            self.note("去掉不該有的時間點")
        self.put(self.main, body)

    def relations(self) -> None:
        """Markers of retention_analysis and the task type of summary."""
        spec = self.spec
        for name in ("subject_definitions", "retention_analysis"):      # the skill's own template writes them on one line
            whole = self.body(name)
            # in retention_analysis only a new relation starts a line: "<Subject 1> 是…" may go on with the explanation
            apart = _ONE_LINE.sub(lambda m: m.group(0) if name == "retention_analysis" and not _RETAIN.match(whole[m.end():])
                                  else "\n", whole)
            if apart != self.body(name):
                self.put(name, apart)
                self.note("每個主體已各自成行")
        lines = self.body("retention_analysis").split("\n")
        want = {"Video 1": (video_rel(spec),)} if video_rel(spec) else {}
        for i, line in enumerate(lines):
            line = line.strip()
            m = _RETAIN.match(line)
            if not m:
                lines[i] = line
                continue
            tag, kind, number, scope, marker = m.groups()
            marker = _MARKERS_ZH.get(marker) or re.sub(r"[ \-]+", "_", marker.strip().lower()).replace("copied", "copy")
            if kind == "Audio" and spec.audio in ("reuse", "timbre"):
                allowed = audio_rels(spec)
                marker = marker if marker in allowed else allowed[0]
            elif f"{kind} {number}" in want:
                marker = want[f"{kind} {number}"][0]
            new = f"{tag}{' ' + scope if scope else ''}: {marker} - {line[m.end():].strip()}".rstrip(" -")
            if new != line:
                self.note("關係標記已統一")
            lines[i] = new
        have = {m.group(1) for line in lines if (m := re.match(r"(<(?:Subject|Picture|Video|Audio) \d+>)", line))}
        en = english(spec)
        if video_rel(spec) and "<Video 1>" in spec.tags and "<Video 1>" not in have and not spec.profile.endswith(".remake"):
            why = ("scene, light, camera and timing" if en else "提供场景、光线、镜头和节奏。") if is_swap(spec) else \
                ("motion, timing and camera only" if en else "只取动作、节奏和镜头，原来的人和背景不进画面。")
            lines.append(f"<Video 1>: {video_rel(spec)} - {why}")
            self.note("已補上 <Video 1> 的關係")
        if spec.audio in ("reuse", "timbre"):
            for tag in (t for t in spec.tags if t.startswith("<Audio")):
                if spec.audio == "reuse":
                    use = "the original sound" if en else "直接使用原声。"
                    about = "is the sound track of the target video." if en else "是成片直接使用的声音。"
                else:
                    use = "voice timbre only" if en else "只参考音色。"
                    about = "is a reference for the timbre of the voice." if en else "是说话声音的音色参考。"
                if tag not in have:
                    lines.append(f"{tag}: {audio_rels(spec)[0]} - {use}")
                    self.note(f"已補上 {tag} 的關係")
                if tag not in self.body("subject_definitions") and self.body("subject_definitions") and not spec.defs:
                    self.put("subject_definitions", self.body("subject_definitions") + f"\n{tag} {about}")
                    self.note(f"已補上 {tag} 的說明")
        self.put("retention_analysis", "\n".join(x for x in lines if x.strip()))

        body, prefix = self.body("summary"), task_prefix(spec)
        m = re.match(r"\s*[\[【［]([^\]】］\n]{3,120})[\]】］]\s*", body)
        now = [x.strip().lower() for x in m.group(1).split("+")] if m else []
        need = [x.strip() for x in prefix.strip("[]").split("+")]
        ok = m is not None and set(need) <= set(now) and set(now) <= set(TASKS) \
            and (now == need or (spec.profile == "ref" and not (set(now) - set(need)) & {"audio reuse", "audio reference"}))
        if body and not ok:
            is_task = m is not None and any(x in TASKS or re.fullmatch(r"[a-z ]+", x) for x in now)
            self.put("summary", f"{prefix} {body[m.end():] if is_task else body.strip()}")       # type: ignore[union-attr]
            self.note("任務類型已改正")
        elif body and m and not body.startswith("["):
            self.put("summary", f"[{' + '.join(now)}] {body[m.end():]}")

    def silent(self) -> None:
        """No audio reference is sent: its lines go."""
        if any(t.startswith("<Audio") for t in self.spec.tags):
            return
        for name in ("subject_definitions", "retention_analysis"):
            body = self.body(name)
            if "<Audio" in body:
                self.put(name, "\n".join(x for x in body.split("\n") if not x.lstrip().startswith("<Audio")))
                self.note("沒有送出聲音，去掉 <Audio> 的說明")
        for name in self.names[-2:]:
            if name == "overall_soundscape" and self.spec.audio == "generate":      # it also holds the sounds of the film: S13
                continue
            if "<Audio" in self.body(name):
                self.put(name, self.sound(name))
                self.note("沒有送出聲音，去掉 <Audio> 的說明")

    def speakers(self) -> None:
        """A line needs its speaker id close before it."""
        body = self.body(self.main)
        for line in self.spec.lines:
            slot = "{{" + line["id"] + "}}"
            pos = body.find(slot)
            sx = line.get("sx") or "S1"
            if pos < 0 or re.search(rf"[(（][^)）]*\b{sx}\b", body[max(0, pos - 400):pos]):
                continue
            head = body[:pos]
            tail = re.search(r"[\s：:，,]*$", head)
            cut = tail.start() if tail else pos
            body = f"{head[:cut]} ({sx}){head[cut:]}{body[pos:]}"
            self.note("已補上說話人編號")
        self.put(self.main, body)

    # -- step 2: what is still wrong

    def assemble(self) -> None:
        chunks, pos = [], 0
        if self.spec.align:
            count = len(re.findall(r"^\[Shot \d+\]", self.body(self.main), re.M)) or 1
            self.align = self.spec.align.replace("{N}", str(count))
            chunks.append(self.align)
            pos = len(self.align) + 2
        for name, body in self.parts:
            head = f"{name}:\n"
            self.at.setdefault(name, (pos + len(head), pos + len(head) + len(body)))
            chunks.append(head + body)
            pos += len(head) + len(body) + 2
        self.text = "\n\n".join(chunks)

    def start(self, name: str) -> int:
        return self.at[name][0] if name in self.at else 0

    def check_fields(self) -> bool:
        have = [p[0] for p in self.parts]
        for name in self.names:
            count = have.count(name)
            if not count:
                self.err("S1", f"缺少段落 {name}:")
            elif count > 1:
                self.err("S1", f"段落 {name}: 出現了 {count} 次，只能一次", self.start(name))
            elif not self.body(name).strip():
                self.err("S1", f"段落 {name}: 是空的", self.start(name))
        return all(have.count(n) == 1 for n in self.names)

    def check_tags(self) -> None:
        spec, text = self.spec, self.text
        body_start = len(self.align)
        used: dict[str, int] = {}
        for m in _TAG.finditer(text, body_start):
            used.setdefault(m.group(0), m.start())
        for tag, pos in used.items():
            if tag.startswith("<Subject"):
                if len(self.names) == 3:
                    self.err("S2", f"首尾幀和文生影片不能使用 {tag}，請直接描述", pos)
            elif len(self.names) == 3:
                self.err("S2", f"內文不能寫 {tag}，請直接描述畫面", pos)
            elif tag not in spec.tags:
                code = "S13" if tag.startswith("<Audio") else "S2"
                self.err(code, f"{tag} 沒有送出，不能寫。可用：{' '.join(spec.tags) or '沒有'}", pos)
        for tag in spec.must_tags:
            if tag not in used:
                self.err("S3", f"沒有提到 {tag}，請說明它的用途")
        if len(self.names) == 3:
            return
        defs = self.body("subject_definitions").split("\n")
        defined = {m.group(1) for x in defs if (m := re.match(r"\s*(<Subject \d+>)", x))}
        kept = {m.group(1) for x in self.body("retention_analysis").split("\n") if (m := re.match(r"\s*(<Subject \d+>)", x))}
        for tag, pos in used.items():
            if tag.startswith("<Subject") and tag not in defined:
                self.err("S4", f"{tag} 沒有定義：subject_definitions 要有一行以 {tag} 開頭", pos)
        for tag in sorted(defined - kept):
            self.err("S4", f"retention_analysis 缺少 {tag} 的關係行，格式：{tag}: fully_preserved - 說明",
                     self.start("retention_analysis"))
        if "<Subject 1>" not in used:
            self.err("S4", "沒有定義主體 <Subject 1>", self.start("subject_definitions"))
        pos = self.start("retention_analysis")
        for line in self.body("retention_analysis").split("\n"):
            if re.match(r"<(?:Subject|Picture|Video|Audio) \d+>", line):
                m = _RETAIN.match(line)
                kind = line[1:line.index(" ")]
                legal = AUDIBLE if kind == "Audio" else VISIBLE + (("reference",) if spec.profile.endswith(".remake")
                                                                   and kind == "Picture" else ())
                if not m or m.group(5) not in legal:
                    self.err("S5", f"關係標記不對：{line[:40]}…。可用：{' '.join(legal)}", pos)
            pos += len(line) + 1

    def pieces(self) -> list[tuple[int, int, str, int]]:
        """(number, time in ms or -1, text, position) of every shot."""
        body, base = self.body(self.main), self.start(self.main)
        heads = list(re.finditer(r"^\[Shot (\d+)\] ?(?:At (\d{2}):(\d{2})\.(\d{3}), )?", body, re.M))
        out = []
        for i, m in enumerate(heads):
            end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
            ms = _ms(*m.groups()[1:]) if m.group(2) else -1
            out.append((int(m.group(1)), ms, body[m.end():end].strip(), base + m.start()))
        return out

    def check_shots(self) -> None:
        spec, shots = self.spec, self.pieces()
        length = round(spec.seconds * 1000)
        if [s[0] for s in shots] != list(range(1, len(shots) + 1)) or not shots:
            self.err("S7", "鏡頭要從 [Shot 1] 開始依序編號，每個一次，寫在行首", self.start(self.main))
        elif spec.shots and len(shots) != spec.shots:
            self.err("S7", f"要有 {spec.shots} 個鏡頭，現在有 {len(shots)} 個", self.start(self.main))
        last = 0
        for number, ms, text, pos in shots:
            if not text:
                self.err("S7", f"[Shot {number}] 沒有內容", pos)
            if spec.time_rule != "cuts" or number == 1:
                continue
            if ms < 0:
                self.err("S8", f"[Shot {number}] 後面要寫切換時間：[Shot {number}] At MM:SS.mmm,", pos)
                continue
            if ms <= last:
                self.err("S8", f"[Shot {number}] 的時間要晚於前一個鏡頭", pos)
            if length and ms >= length:
                self.err("S8", f"[Shot {number}] 的時間超過片長 {spec.seconds:.2f} 秒", pos)
            last = max(last, ms)
        if spec.time_rule == "none":
            base, body = self.start(self.main), re.sub(r'"[^"\n]*"', lambda m: " " * len(m.group(0)), self.body(self.main))
            for line in re.finditer(r"[^\n]+", body):
                skip = _TIMED.match(line.group(0)) if spec.timed else None
                m = _LOOSE_TIME.search(line.group(0), skip.end() if skip else 0)
                if m:
                    self.err("S8", f"不能寫時間點：{m.group(0)}", base + line.start() + m.start())
                    break
        if spec.timed:
            self.check_timed()

    def check_timed(self) -> None:
        last, seen, pos = 0.0, False, self.start(self.main)
        for line in self.body(self.main).split("\n"):
            m = _TIMED.match(line)
            if m:
                a, b = int(m.group(1)) * 60 + float(m.group(2)), int(m.group(3)) * 60 + float(m.group(4))
                if b <= a or a < last - 0.05:
                    self.err("S8", f"表情行的時間順序不對：{line[:25]}", pos)
                elif a >= self.spec.seconds:
                    self.err("S8", f"表情行超過片長 {self.spec.seconds:.2f} 秒：{line[:25]}", pos)
                elif seen and a - last > 0.6:
                    self.warn("S8", f"表情行之間有空檔：{last:.1f} 到 {a:.1f} 秒", pos)
                last, seen = b, True
            pos += len(line) + 1

    def check_leftovers(self) -> None:
        text, start = self.text, len(self.align)
        for m in re.finditer(r"<([^<>\n]{1,120})>", text[start:]):
            if not _LEGAL.match(m.group(1)):
                self.err("S9", f"還有沒填的位置：{m.group(0)[:50]}", start + m.start())
        summary = self.at.get("summary", (0, 0))[0]
        for m in re.finditer(r"[\[［]([^\[\]［］\n]{1,120})[\]］]", text[start:]):
            pos = start + m.start()
            if re.fullmatch(r"\[Shot \d+\]", m.group(0)) or (summary and pos == summary) \
                    or (self.spec.timed and _TIMED.match(m.group(0))):
                continue
            if _RANGE.fullmatch(m.group(0)):
                self.err("S10", f"不能寫時間範圍 {m.group(0)}", pos)
            else:
                self.err("S9", f"還有沒填的位置：{m.group(0)[:50]}", pos)
        m = re.search(r"TODO|待填|待补", text)
        if m:
            self.err("S9", f"還有沒填的位置：{m.group(0)}", m.start())
        for mark in ("||", "====="):
            if mark in text:
                self.err("S10", f"提示詞裡不能有 {mark}", text.index(mark))

    def check_lines(self) -> None:
        spec, text = self.spec, self.text
        a, b = self.at.get(self.main, (0, 0))
        order = []
        ids = [line["id"] for line in spec.lines]
        for m in re.finditer(r"\{\{(L\d+)\}\}", text):
            if m.group(1) not in ids:
                self.err("S11", f"沒有台詞 {m.group(0)}", m.start())
            elif not a <= m.start() < b:
                self.err("S11", f"台詞 {m.group(0)} 只能寫在 {self.main}", m.start())
            else:
                order.append(m.group(1))
        for id in ids:
            count = order.count(id)
            if count != 1:
                self.err("S11", f"台詞 {{{{{id}}}}} 要剛好出現一次，現在 {count} 次", a)
        if len(set(order)) == len(order) == len(ids) and order != ids:
            self.err("S11", f"台詞順序不對，應為 {' '.join(ids)}", a)
        for m in re.finditer("\x01(\\d+)\x01", text):
            block = self.spoken[int(m.group(1))]
            if spec.lines:
                self.err("S11", f"台詞和指定的不同：{block[:50]}", m.start())
            elif not spec.free_lines:
                self.err("S12", "沒有指定台詞，不能寫 <d>", m.start())
            elif not a <= m.start() < b:
                self.err("S12", f"台詞只能寫在 {self.main}", m.start())
            elif not re.match(r"<d>\[[A-Za-z][^\]]*\] ?\S", block):
                self.err("S12", "台詞格式要是 <d>[Chinese] 台詞</d>", m.start())
            elif not _SX.search(text[max(a, m.start() - 400):m.start()]):
                self.err("S12", "台詞前面要有說話人編號，例如 (S1)", m.start())
        if re.search(r"</?d>", text):
            self.err("S12", "<d> 和 </d> 沒有成對", re.search(r"</?d>", text).start())       # type: ignore[union-attr]
        said = "".join(line_text(x) for x in spec.lines) if spec.lines else "".join(self.spoken)
        speed = len(_CJK.findall(said)) / spec.seconds if spec.seconds > 0 else 0
        if speed > SPEECH_CPS:
            self.warn("S15", f"台詞太密：每秒約 {speed:.1f} 個字，建議 {SPEECH_CPS:g} 以下", a)

    def check_language(self) -> None:
        start = len(self.align)
        plain = re.sub(r"\x01\d+\x01|\{\{L\d+\}\}|\"[^\"\n]*\"|“[^”\n]*”", " ", self.text[start:])
        plain = re.sub(r"<[^<>\n]*>|\[[^\]\n]*\]|" + "|".join(self.names), " ", plain)
        wide, words = len(_CJK.findall(plain)), len(re.findall(r"[A-Za-z]{2,}", plain))
        if english(self.spec):
            m = _CJK.search(self.text, start) if wide else None
            if m:
                self.err("S14", "這種寫法的內文要用英文，不能有中文", m.start())
        elif wide < 0.6 * (wide + words):
            self.err("S14", "內文要用簡體中文（標籤和運鏡術語除外）")
        else:                                               # a whole sentence in English between Chinese ones
            for line in plain.split("\n"):
                if len(re.findall(r"[A-Za-z]{2,}", line)) >= 5 and len(_CJK.findall(line)) < 4:
                    self.warn("S14", f"有一句是英文，建議改成中文：{' '.join(line.split())[:60]}")
                    break
        size = len(re.findall(r"[A-Za-z']+", self.body(self.main))) if english(self.spec) else \
            len(re.sub(r"\s|\x01\d+\x01", "", self.body(self.main)))
        low, high = length_range(self.spec)
        # the author's swap rules make a full description longer than the skill's own number, and it renders well
        if size and not low * 0.7 <= size <= high * (2.5 if self.spec.profile == "swap.short" else 1.4):
            unit = "字" if not english(self.spec) else "個英文字"
            self.warn("S15", f"{self.main} 有 {size} {unit}，建議 {low}-{high}", self.start(self.main))

    def check_profile(self) -> None:
        spec, body, base = self.spec, self.body(self.main), self.start(self.main)
        en = english(spec)
        if is_swap(spec):
            shots = [s for s in self.pieces() if "<Subject 1>" in s[2] or re.search(r"<Subject \d+>", s[2])]
            if not shots:
                self.err("P1", "鏡頭裡沒有寫誰換成 <Subject 1>", base)
            for number, _, text, pos in shots:
                if not re.search(r"first frame|enters?\b" if en else r"第一帧|首帧(?:起|开始|就)|入画", text, re.I):
                    self.err("P1", f"[Shot {number}] 要寫明從這個鏡頭的第一幀起（或人物入畫起）就是新人物", pos)
                if "<Video 1>" not in text:
                    self.err("P1", f"[Shot {number}] 要寫明換掉 <Video 1> 裡哪個位置、什麼外觀的人", pos)
                if not re.search(r"becom|replac|chang|turn into|instead" if en else r"换成|变成|换为|替换|换上", text, re.I):
                    self.err("P1", f"[Shot {number}] 要有對比：原人物的髮型和衣服換成新人物的什麼", pos)
            m = re.search(r"(?:首帧|第一帧)[^。\n]{0,10}(?:与|和|跟|同)\s*<Video 1>[^。\n]{0,8}(?:相同|一致|一样)", body)
            if m:
                self.err("P1", "不要寫第一幀和 <Video 1> 相同，舊人物會留在開頭", base + m.start())
        if not spec.profile.endswith(".remake") and len(re.findall(r"不要|不能|禁止|不出现", self.text)) >= 2:
            self.warn("P2", "否定句太多；寫出來的東西容易出現在畫面裡，請改成正面描述")
        if spec.profile == "swap.short":
            need = {"皮膚": "skin" if en else "皮肤|肤色|脸色", "頭髮": "hair" if en else "头发|发丝|发色|长发|短发",
                    "衣服": "cloth|shirt|dress|jacket|coat|top" if en else "衣|裙|裤|服装|外套|夹克"}
            lost = [k for k, words in need.items() if not re.search(words, body, re.I)]
            if lost:
                self.err("P3", f"缺少環境色的說明：{'、'.join(lost)}在這個光線下是什麼顏色", base)
        if spec.profile in ("transfer", "transfer.dance") and not en:
            m = re.search(r"转身|抬手|跳起|背对", body)
            if m:
                self.warn("P4", f"動作由 <Video 1> 決定，不必寫「{m.group(0)}」這類動作", base + m.start())
        if spec.profile == "transfer.dance" and not en:
            shots = self.pieces()
            if not re.search(r"始终|不进画面|抠图底色", self.body("subject_definitions")):
                self.err("P5", "subject_definitions 要寫明畫面背景始終是目標場景，人物圖的背景不進畫面",
                         self.start("subject_definitions"))
            if shots and not re.search(r"第一帧", shots[0][2][:160]):
                self.err("P5", "[Shot 1] 一開始要寫明從第一幀起背景就是目標場景", shots[0][3])
        if spec.profile.endswith(".remake"):
            self.check_remake()
        if spec.profile == "film":
            m = _GATE.search(self.text)
            if m:
                self.err("P6", f"故事分鏡技能不允許的說法：{m.group(0)}", m.start())
        if spec.hide_looks:
            m = re.search(r"发型|发色|五官|脸型|身穿|穿着|hairstyle|wearing|wears", self.text)
            if m:
                self.warn("P8", f"已關閉「描述外貌」，但寫了「{m.group(0)}」", m.start())

    def check_remake(self) -> None:
        text, base = self.text, self.start("retention_analysis")
        if not re.search(r"not kept", self.body("retention_analysis"), re.I):
            self.err("P9", "<Video 1> 那一行要有 Not kept 清單，寫出原人物的臉、髮型、每件衣服和配飾", base)
        if "<Video 1>" not in {m.group(1) for x in self.body("retention_analysis").split("\n")
                               if (m := re.match(r"(<Video \d+>)", x))}:
            self.err("P9", "retention_analysis 缺少 <Video 1> 那一行", base)
        grey = re.search(r"gr[ea]y (?:depth )?(?:model|head)", text, re.I)
        if self.spec.white and not grey:
            self.err("P9", "已開白模，要寫明 <Video 1> 裡的頭是 grey depth model")
        elif not self.spec.white and grey:
            self.err("P9", "沒有開白模，不能寫 grey depth model", grey.start())
        if not re.search(r"sharp and clear|clear and sharp", text, re.I):
            self.err("P9", "要寫明臉在每一幀都清楚（sharp and clear）", self.start(self.main))

    def result(self) -> dict[str, Any]:
        self.structure()
        if self.parts:
            self.tidy()
            self.shots()
            if len(self.names) == 6:
                self.relations()
            self.silent()
            self.speakers()
        self.assemble()
        complete = self.check_fields()
        if self.parts:
            self.check_tags()
            if self.body(self.main):
                self.check_shots()
                self.check_leftovers()
                self.check_lines()
                self.check_language()
                if complete:
                    self.check_profile()
        if not self.parts:
            self.text = self.raw

        def rows(found: list[tuple[str, str, int]]) -> list[dict[str, Any]]:
            out, seen = [], set()
            for code, text, pos in found:
                if (code, text) not in seen:
                    seen.add((code, text))
                    out.append({"code": code, "text": text,
                                "line": self.text.count("\n", 0, pos) + 1 if pos >= 0 else None})
            return out

        return {"text": self.show_lines(self.text).strip(), "errors": rows(self.errors), "warnings": rows(self.warnings),
                "fixed": self.fixed}


def length_range(spec: Spec) -> tuple[int, int]:
    """Wanted size of the main field: Chinese characters, or words for English."""
    shots = max(1, spec.shots or 1)
    if spec.profile.endswith(".remake"):
        return 150, 700
    if spec.profile == "swap.short":
        low, high = 200 * shots, 400 * shots
    elif spec.profile == "swap.long":
        low, high = 80 * shots, 200 * shots
    elif spec.profile == "swap.dance":
        low, high = 120 * shots, 350 * shots
    elif spec.profile.startswith("transfer"):
        low, high = 200, 600
    elif spec.profile == "frames":
        low, high = 250, 700
    else:
        low, high = (400, 900) if spec.seconds >= 7 else (250, 700)
    return (low * 6 // 10, high * 6 // 10) if english(spec) else (low, high)


def check(text: str, spec: Spec, *, by_hand: bool = False) -> dict[str, Any]:
    """`{text, errors, warnings, fixed}`: the repaired text with the locked lines inserted, and what is left."""
    run = _Run("", spec)
    run.by_hand = by_hand                        # nothing that the user wrote is cut off
    run.raw = run.hide_lines(clean(text or ""))
    return run.result()


def check_free(text: str, tags: list[str]) -> dict[str, Any]:
    """The few rules for a text in the user's own words."""
    warnings: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for m in _TAG.finditer(text or ""):
        if m.group(1) != "Subject" and m.group(0) not in tags:
            found = {"code": "S2", "text": f"{m.group(0)} 沒有送出", "line": text.count("\n", 0, m.start()) + 1}
            if found not in errors:
                errors.append(found)
    for m in re.finditer(r"<([^<>\n]{1,80})>|［[^］\n]{1,80}］", text or ""):
        if m.group(1) is None or not (_LEGAL.match(m.group(1)) or _LOOSE.fullmatch(m.group(0))):
            warnings.append({"code": "S9", "text": f"可能還有沒填的位置：{m.group(0)[:50]}",
                             "line": text.count("\n", 0, m.start()) + 1})
    return {"text": text, "errors": errors, "warnings": warnings[:20], "fixed": []}
