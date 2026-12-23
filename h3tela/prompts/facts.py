"""Everything the server knows or measures about a single prompt, and the choice of the writing profile.

No language model is used here. PROMPTING.md sections 2.2 and 6.3.
"""
from __future__ import annotations

import math
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import forms, numbers
from ..errors import ApiError
from .hans import to_hans
from .stamp import written
from .validate import Spec, has_fields
from .windows_text import align_line

FPS = numbers.FPS
CUT_LIMIT_S = 120.0                 # longer ranges are not searched for cuts in a single prompt
WINDOW = (141, 39)
REMAKE_WINDOW = (192, 39)
MAX_SWAP_SHOTS = 6                  # more shots than this in one render get one general text
_DANCE = re.compile(r"舞蹈|跳舞|舞步|热舞|dance", re.I)
_SWAP = re.compile(r"替换|换成|换人|换掉|replace|swap", re.I)
_SWAP_LORA = re.compile(r"(?:char(?:acter)?|person)[ _\-]*swap|swap[ _\-]*char", re.I)
# without these a prompt cannot be written at all
_NEEDED = {"video1_missing", "media_missing", "file_gone", "first_missing", "last_missing", "remake_media_missing",
           "number_invalid", "trim_invalid", "video1_reserved"}
ROLE_NAMES = {"person": "人物", "face": "脸部特写", "sheet": "人物多角度拼图", "scene": "场景", "object": "物件", "style": "风格",
              "storyboard": "分镜图", "other": "其他"}

_cuts: "OrderedDict[tuple, list[dict]]" = OrderedDict()
_cuts_lock = threading.Lock()


@dataclass
class Facts:
    draft: dict[str, Any]
    check: dict[str, Any]
    mode: str
    frames: int
    seconds: float
    windows: list[dict[str, Any]]           # more than one = windows are used
    window: tuple[int, int]
    ratio: str
    audio: str                              # effective: forced | generate | none
    sound: str                              # Spec.audio
    remake: bool
    white: bool
    pictures: list[str]                     # card keys the model may name
    videos: list[str]
    audios: list[str]                       # tags, e.g. "<Audio 1>"
    source: tuple[Path, float, float] | None = None         # video 1 and its range
    cuts: list[float] | None = None         # seconds from the start of the range; None = not measured
    warnings: list[str] = field(default_factory=list)

    @property
    def windowed(self) -> bool:
        return len(self.windows) > 1

    @property
    def tags(self) -> list[str]:
        return [forms.tag_of(k) for k in self.pictures + self.videos] + self.audios

    def card(self, key: str) -> dict[str, Any]:
        return self.draft["cards"][key]


def _file_key(path: Path, start: float, end: float) -> tuple:
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns, round(start, 3), round(end, 3)


def find_cuts(app: Any, path: Path, start: float, end: float, *, only_known: bool = False,
              cancelled: Callable[[], bool] | None = None) -> list[dict] | None:
    """Cuts of a range (absolute seconds), measured once per file and range."""
    key = _file_key(path, start, end)
    with _cuts_lock:
        if key in _cuts:
            _cuts.move_to_end(key)
            return _cuts[key]
    if only_known:
        return None
    from .. import video
    found = video.cuts(app, path, start, end, cancelled=cancelled)
    with _cuts_lock:
        _cuts[key] = found
        while len(_cuts) > 64:
            _cuts.popitem(last=False)
    return found


def collect(app: Any, draft: dict[str, Any], *, cuts: str = "measure", strict: bool = True,
            cancelled: Callable[[], bool] | None = None, check: dict[str, Any] | None = None) -> Facts:
    """Facts of a draft of a generate workspace. cuts: "measure" | "known" | "no".

    strict = raise ApiError preflight_failed when media are missing.
    """
    from .. import preflight
    check = check if check is not None else preflight.run(app, draft, prompt=False)
    issues = [i for i in check["issues"] if i["level"] == "block" and i["code"] in _NEEDED]
    if strict and issues:
        raise ApiError(422, "preflight_failed", "還不能寫提示詞：" + issues[0]["text"], {"issues": issues})
    form, effective, sizes = draft["form"], check["effective"], check["numbers"]
    mode = form["mode"]
    ref = mode in forms.REF_MODES
    sent = list(check["cards"]["sent"])
    frames = int(sizes["frames"] or 0) or numbers.frames_for(form["seconds"])
    remake = bool(effective["remake"])
    warnings: list[str] = []

    window = REMAKE_WINDOW if remake else WINDOW
    windows = [{"start": 0, "end": frames, "new_start": 0, "new_end": frames}]
    if remake:
        windows = numbers.window_table(frames, *window)
    elif form["window"]["on"] or frames > int(app.cfg.max_frames):
        if form["window"]["on"]:
            window = (form["window"]["frames"], form["window"]["overlap"])
        else:
            warnings.append(f"長度 {frames / FPS:.1f} 秒超過一次可算的 {int(app.cfg.max_frames) / FPS:.0f} 秒，會開啟「分窗口」（分段計算）")
        windows = numbers.window_table(frames, *window)
    if len(windows) > 1 and form["cn"]["on"] and not form["window"]["on"]:
        warnings.append("分窗口時不能使用 ControlNet")

    audio = str(effective["audio"] or form["audio"])
    if effective.get("audio_reason"):
        warnings.append(effective["audio_reason"])
    cards = [k for k in sent if k.startswith("audio")]
    audios: list[str] = []
    sound = "none" if audio == "none" or remake else "generate"
    if ref and not remake and audio == "forced":
        audios, sound = [forms.tag_of(cards[0]) if cards else "<Audio 1>"], "reuse"
    elif ref and not remake and audio == "generate" and cards:
        audios, sound = [forms.tag_of(k) for k in cards], "timbre"

    out = Facts(draft=draft, check=check, mode=mode, frames=frames, seconds=frames / FPS, windows=windows, window=window,
                ratio=_ratio(form, sizes, draft), audio=audio, sound=sound, remake=remake,
                white=effective["face"] == "white", pictures=[k for k in sent if k.startswith("image")] if mode != "t2v" else [],
                videos=[k for k in sent if k.startswith("video")] if ref else [], audios=audios, warnings=warnings)
    if "video:1" in out.videos:
        card = out.card("video:1")
        try:
            path = Path(app.media.resolve(card["file"]))
            card = {**card, "info": app.media.info(card["file"])}
        except ApiError:
            if strict:
                raise
            return out
        start, end = forms.range_of(card)
        end = min(end, start + frames / FPS) if form["follow"] else end
        out.source = (path, start, max(end, start + 0.1))
        if cuts != "no" and end - start <= CUT_LIMIT_S:
            found = find_cuts(app, path, start, end, only_known=cuts == "known", cancelled=cancelled)
            if found is not None:
                set_cuts(out, found)
        elif cuts == "measure":
            warnings.append(f"影片 1 的範圍超過 {CUT_LIMIT_S:.0f} 秒，沒有偵測切鏡；長片建議用「影片換人」工作區")
    return out


def set_cuts(facts: Facts, found: list[dict]) -> None:
    """Takes measured cuts (absolute seconds) as times from the start of the range."""
    assert facts.source is not None
    _, start, end = facts.source
    facts.cuts = [round(c["t"] - start, 3) for c in found if c["kind"] == "cut" and start < c["t"] < end]


def _ratio(form: dict[str, Any], sizes: dict[str, Any], draft: dict[str, Any]) -> str:
    if form["ratio"] not in ("auto", "custom"):
        return form["ratio"]
    if form["ratio"] == "custom":
        return numbers.nearest_ratio(form["cw"], form["ch"])
    if sizes.get("w") and sizes.get("h"):
        return numbers.nearest_ratio(sizes["w"], sizes["h"])
    for key in ("video:1", f"image:{form['first'] or form['last']}", "image:1"):
        card = draft["cards"].get(key)
        if card and card["info"].get("ratio"):
            return card["info"]["ratio"]
    return "16:9"


# ---------------------------------------------------------------- who is on the cards

def role_of(facts: Facts, key: str, seen: dict[str, dict] | None = None) -> str:
    """Role of a picture card: the user's choice, else what the model saw, else the first picture is the person."""
    role = facts.card(key)["role"]
    if role:
        return role
    kind = ((seen or {}).get(key) or {}).get("kind", "")
    if kind in ("face", "sheet", "scene", "object"):
        if kind == "face" and not any(k != key and facts.card(k)["role"] in ("person", "sheet") for k in facts.pictures) \
                and key == next(iter(facts.pictures), ""):
            return "person"                 # the only picture of the person is a portrait
        return kind
    if kind == "full_body":
        return "person"
    look = facts.draft["form"]["looks"].get(key.split(":")[1]) or {}
    if look.get("scene"):
        return "scene"
    return "person" if key == next(iter(facts.pictures), "") else ""


def persons(facts: Facts, seen: dict[str, dict] | None = None) -> list[list[str]]:
    """Cards per person, in card order. Same letter = same person; a face without letter joins the only person."""
    groups: list[list[str]] = []
    letters: dict[str, list[str]] = {}
    faces = []
    for key in facts.pictures:
        role = role_of(facts, key, seen)
        if role not in ("person", "face", "sheet"):
            continue
        letter = facts.card(key)["person"]
        if letter:
            if letter not in letters:
                letters[letter] = []
                groups.append(letters[letter])
            letters[letter].append(key)
        elif role == "face":
            faces.append(key)
        else:
            groups.append([key])
    for key in faces:
        if len(groups) == 1:
            groups[0].append(key)
        else:
            groups.append([key])
    return groups


# ---------------------------------------------------------------- profile

def wish_of(draft: dict[str, Any]) -> str:
    """What the user wants: the wish field, or a prompt box with a plain sentence."""
    wish = draft["ai"]["wish"].strip()
    text = draft["form"]["prompt"].strip()
    if not wish and text and not has_fields(text) and not written(draft):
        wish = text
    return to_hans(wish)[:4000]


def choose(registry: Any, facts: Facts, seen: dict[str, dict] | None = None) -> dict[str, Any]:
    """`{profile, reason, mode_hint, lora_hint, warnings}`. Raises ApiError when the user's choice does not fit."""
    draft, mode = facts.draft, facts.mode
    wish = wish_of(draft)
    dance = draft["ai"]["dance"] or bool(_DANCE.search(wish))
    groups = persons(facts, seen)
    cuts = len(facts.cuts or [])
    hint, warnings = "", []
    wanted = draft["ai"]["profile"]
    if mode == "replace":
        if facts.remake:
            pick, why = "swap.remake", "使用 Remake 模型"
        elif dance:
            pick, why = "swap.dance", "舞蹈影片"
        elif len(groups) > 1:
            pick, why = "swap.long", f"要換 {len(groups)} 個人"
        elif cuts >= max(4.0, facts.seconds / 4):
            pick, why = "swap.long", f"{cuts + 1} 個鏡頭"
        else:
            pick, why = "swap.short", f"{cuts + 1} 個鏡頭" if facts.cuts is not None else "單人替換"
    elif mode == "multi":
        role = facts.card("video:1")["role"] if "video:1" in facts.videos else "other"
        if facts.remake:
            pick, why = "transfer.remake", "使用 Remake 模型"
            hint = "Remake 模型要用人物替換模式：改用人物替換模式"
        elif role in ("", "motion") and len(groups) == 1 and len(facts.videos) == 1:
            pick, why = ("transfer.dance", "影片 1 是舞蹈動作") if dance else ("transfer", "影片 1 是動作來源，一個人物")
        else:
            pick = "ref"
            why = "沒有影片" if not facts.videos else f"{len(groups)} 個人物" if len(groups) != 1 else "多個影片" \
                if len(facts.videos) > 1 else "影片 1 不是動作來源"
        if not hint and "video:1" in facts.videos and _SWAP.search(wish):
            hint = "看起來是要把影片裡的人換掉：建議改用人物替換模式"
    else:
        pick, why = "frames", "首尾幀" if mode == "fl" else "文生影片"
    profile, reason = pick, "自動：" + why
    if wanted != "auto":
        chosen = registry.profile(wanted)
        if mode not in chosen["modes"]:
            raise ApiError(400, "bad_field", f"寫法「{chosen['name']}」不能用在這個模式", {"field": "ai.profile"})
        profile, reason = wanted, "你選的寫法"
        if facts.remake and wanted != "swap.remake" and mode == "replace":
            warnings.append("現在是 Remake 模型，建議用 Remake 的寫法")
        elif wanted == "swap.remake" and not facts.remake:
            warnings.append("Remake 的寫法要搭配 Remake 模型，現在選的不是")
    return {"profile": profile, "reason": reason, "mode_hint": hint, "lora_hint": _lora_hint(facts, profile), "warnings": warnings}


def _lora_hint(facts: Facts, profile: str) -> str:
    on = any(_SWAP_LORA.search(str(r.get("lora", ""))) for r in facts.check.get("loras") or [])
    if profile in ("swap.long", "swap.dance") and not on:
        return "這種寫法建議加上 Character Swap LoRA，換人比較完整（換 LoRA 會重新載入模型）"
    if profile == "swap.short" and on:
        return "這種寫法建議關掉 Character Swap LoRA，比較能配合環境色，臉也比較像"
    return ""


# ---------------------------------------------------------------- spec and fact lines

def speaker_lines(facts: Facts, warnings: list[str] | None = None) -> tuple[list[dict[str, Any]], bool]:
    """(locked lines with ids, may the model invent lines)."""
    ai = facts.draft["ai"]
    rows = [r for r in ai["lines"] if r["text"].strip()]
    if ai["dialogue"] == "none" or not (rows or ai["dialogue"] == "free"):
        return [], False
    if facts.sound == "reuse" or facts.remake or facts.audio == "none":
        if warnings is not None:
            warnings.append("使用原聲時台詞來自原片，沒有寫入指定的台詞" if facts.audio != "none" else "選了無聲，沒有寫入台詞")
        return [], False
    if ai["dialogue"] == "free":
        return [], True
    names: list[str] = []
    out = []
    for i, row in enumerate(rows, 1):
        name = to_hans(row["speaker"].strip()) or "说话人"
        if name not in names:
            names.append(name)
        lang = re.sub(r"[^A-Za-z \-]", "", row["lang"]).strip() or "Chinese"
        out.append({"id": f"L{i}", "sx": f"S{names.index(name) + 1}", "lang": lang, "text": row["text"].strip(), "speaker": name})
    return out, False


def base_spec(facts: Facts, profile: str, *, part: int = 0) -> Spec:
    """The rules for a prompt of this draft without facts and pictures. part = 1.. for a text of one window."""
    draft, ai = facts.draft, facts.draft["ai"]
    three = profile == "frames"
    lines, free = speaker_lines(facts)
    must = [] if three else [forms.tag_of(k) for k in facts.pictures
                             if facts.card(k)["role"] not in ("style", "storyboard", "other")]
    if not three and "video:1" in facts.videos:
        must.append("<Video 1>")
    guided = "video:1" in facts.videos
    whole = facts.windowed and guided and profile != "swap.remake"
    shots: int | None = None
    if profile.startswith(("swap.", "transfer")):
        count = len(facts.cuts) + 1 if facts.cuts is not None else 0
        shots = 1 if whole or profile == "swap.remake" else count if 0 < count <= MAX_SWAP_SHOTS else 1 if count else None
        whole = whole or count > MAX_SWAP_SHOTS and profile == "swap.short"
    elif whole:
        shots = 1
    spec = Spec(unit=1, profile=profile, seconds=facts.seconds, tags=[] if three else facts.tags, must_tags=must, lines=lines,
                shots=shots, time_rule="none" if guided else "cuts", audio=facts.sound,
                lang="en" if profile.endswith(".remake") else ai["lang"], whole=whole, white=facts.white and guided,
                timed=profile == "swap.remake", free_lines=free, hide_looks=not ai["looks_in_text"] and profile == "ref")
    if facts.mode == "fl":
        first, last = bool(draft["form"]["first"]), bool(draft["form"]["last"])
        spec.align = align_line(first, last, facts.seconds, "{N}")
    if part and facts.windowed and not guided:
        window = facts.windows[min(part, len(facts.windows)) - 1]
        spec.seconds = (window["end"] - window["start"]) / FPS
        if facts.mode == "fl":
            first, last = first and part == 1, last and part == len(facts.windows)
            both = bool(draft["form"]["first"]) and bool(draft["form"]["last"])
            spec.align = align_line(first, last, spec.seconds, "{N}", both=both)
    return spec


def look_text(look: dict[str, Any]) -> str:
    """A 人物／環境 card as one phrase."""
    out = []
    who, hair = look.get("who", ""), (look.get("hairColor", "") + look.get("hair", ""))
    out += [who, hair]
    out += [f"上身穿{look['top']}"] if look.get("top") else []
    out += [f"下身穿{look['bottom']}"] if look.get("bottom") else []
    out += [f"配饰有{look['acc']}"] if look.get("acc") else []
    out += [look.get(k, "") for k in ("other", "place", "time", "weather", "light", "mood", "envOther")]
    return to_hans("，".join(x for x in out if x))


def _person(p: dict[str, Any]) -> str:
    parts = [p.get("position", ""), p.get("hair", ""), p.get("top", ""), p.get("bottom", ""), p.get("shoes", ""),
             "、".join(str(x) for x in p.get("accessories") or [])]
    return "、".join(x for x in parts if x)


def fact_lines(facts: Facts, profile: str, *, seen: dict[str, dict] | None = None, view: dict[str, Any] | None = None,
               target: str = "", tones: list[dict] | None = None, lines: list[dict[str, Any]] | None = None) -> list[str]:
    """FACTS for the writer. seen = answers of call P per card, view = answer of call V, target = id of a person in it."""
    draft, form, ai, seen = facts.draft, facts.draft["form"], facts.draft["ai"], seen or {}
    task = {"replace": "人物替换", "multi": "参考图生成", "fl": "首尾帧", "t2v": "文生视频"}[facts.mode]
    if profile.startswith("transfer"):
        task = "动作迁移"
    out = [f"任务: {task}   画幅: {facts.ratio}   时长: {facts.seconds:.2f} 秒（{facts.frames} 帧，24 fps）"]
    media = []
    groups = persons(facts, seen)
    letter = {key: chr(65 + i) for i, group in enumerate(groups) for key in group}
    if profile != "frames":
        for key in facts.pictures:
            role = role_of(facts, key, seen)
            text = ROLE_NAMES.get(role, "参考图")
            if key in letter:
                text = f"人物 {letter[key]} 的{'脸部特写' if role == 'face' else '多角度拼图' if role == 'sheet' else '照片'}"
            card = facts.card(key)
            if card["desc"].strip():
                text += f"（{to_hans(card['desc'].strip())[:300]}）"
            if card["no_bg"]:
                text += "，不用它的背景"
            media.append(f"{forms.tag_of(key)} = {text}")
        for key in facts.videos:
            role = facts.card(key)["role"]
            text = "要修改的影片" if facts.mode == "replace" and key == "video:1" else \
                {"motion": "动作来源", "source": "来源影片"}.get(role, "动作来源" if profile.startswith("transfer") else "参考影片")
            desc = facts.card(key)["desc"].strip()
            media.append(f"{forms.tag_of(key)} = {text}" + (f"（{to_hans(desc)[:300]}）" if desc else ""))
        cards = [k for k in facts.check["cards"]["sent"] if k.startswith("audio")]
        for i, tag in enumerate(facts.audios):
            card = facts.card(cards[i]) if i < len(cards) else None
            if card is None:
                media.append(f"{tag} = <Video 1> 的原声")
                continue
            text = {"song": "歌曲", "speech": "说话录音", "timbre": "音色参考"}.get(card["role"], "声音")
            media.append(f"{tag} = {text}" + (f"（{to_hans(card['desc'].strip())[:500]}）" if card["desc"].strip() else "（没有说明，不要猜内容）"))
    else:
        if facts.mode == "fl":
            media.append("图片 = " + "和".join(name for name, on in (("第一帧", form["first"]), ("最后一帧", form["last"])) if on)
                         + "；内文直接描述画面，不写图片标签")
    if media:
        out.append("素材: " + "; ".join(media))
    people = {p.get("id"): p for p in (view or {}).get("people") or []}
    if facts.mode == "replace":
        old = people.get(target)
        if old:
            out.append(f"替换: {_person(old)} -> A")
            if old.get("face_traits"):
                out.append("原人物的五官特征: " + "、".join(str(x) for x in old["face_traits"][:5]))
            others = [_person(p) for id, p in people.items() if id != target]
            if others:
                out.append("同框其他人（保留）: " + "；".join(others[:6]))
        elif people:
            out.append("片中的人: " + "；".join(_person(p) for p in people.values()))
        if len(groups) > 1:
            out.append(f"新人物有 {len(groups)} 个：" + "、".join(chr(65 + i) for i in range(len(groups))) + "，对应关系按用户要求")
    for key in facts.pictures:
        look = look_text(form["looks"].get(key.split(":")[1]) or {})
        name = f"人物 {letter[key]}" if key in letter else "图片" if profile == "frames" else forms.tag_of(key)
        if look and (ai["looks_in_text"] or key not in letter):
            out.append(f"{name} 的外观（用户已确认）: {look}")
        found = seen.get(key)
        if found and (ai["looks_in_text"] or key not in letter):
            text = seen_text(found)
            if text:
                out.append(f"{forms.tag_of(key)} 看到的: {text}")
    if not ai["looks_in_text"] and profile != "frames":
        out.append("描述人物外貌: 否，只写身份和动作")
    if view:
        background = "、".join(str(x) for x in view.get("background") or [])
        for name, value in (("<Video 1> 的场景", background), ("光线", view.get("light")), ("镜头", view.get("camera")),
                            ("动作", view.get("action")), ("最后一帧朝向", view.get("last_frame_facing"))):
            if value:
                out.append(f"{name}: {value}")
        marks = "；".join(f"{t.get('what', '')}（{t.get('where', '')}）" for t in view.get("overlay_text") or [] if t.get("what"))
        if marks:
            out.append(f"画面上叠加的字幕或文字: {marks}")
        talking = people.get(target, {}).get("speaking") or next((p.get("speaking") for p in people.values()), "")
        if talking in ("yes", "no"):
            out.append("原人物" + ("在说话或唱歌" if talking == "yes" else "没有说话"))
        if profile == "swap.remake" and view.get("expressions"):
            out.append("表情时间表（秒，从本段开头算起）:")
            for e in view["expressions"]:
                out.append(f"  {e['from']:.2f}-{e['to']:.2f}: {e.get('doing', '')}；"
                           + ("看不到脸" if e.get("face_hidden") else f"{e.get('face', '')}；嘴: {e.get('mouth', '')}"))
    if "video:1" in facts.videos and facts.cuts:
        out.append("切镜时间（只供对照，不写进提示词）: " + "、".join(f"{t:.2f}" for t in facts.cuts))
    if ai["background"].strip() and profile != "swap.remake":
        out.append("背景（用户指定）: " + to_hans(ai["background"].strip()))
    sound = "无声" if facts.audio == "none" else "成片的声音由程序处理，提示词不写声音来源" if facts.remake else "使用原声" if facts.audio == "forced" else \
        "生成声音" + ("，参考声音卡的音色" if facts.sound == "timbre" else "")
    line = f"声音: {sound}"
    if facts.mode == "replace":
        line += f"   嘴型: {'闭嘴，不对口型' if ai['mouth'] == 'closed' else '跟随原片'}   头部处理: {'灰色白模' if facts.white else '原片'}"
    elif "video:1" in facts.videos and ai["mouth"] == "closed":
        line += "   嘴型: 闭嘴，不说话"
    out.append(line)
    for tone in tones or []:
        def part(name: str, key: str) -> str:
            c = tone[key]
            return f"{name} 色相 {c['hue']} 饱和 {c['sat']:.2f} rgb{tuple(c['rgb'])}"
        out.append(f"色调读数: {tone['at']:.1f} 秒 中位亮度 {tone['median']}; {part('暗部', 'dark')}; {part('中间调', 'mid')}; {part('亮部', 'bright')}")
    out += line_facts(lines or [])
    return out


def line_facts(lines: list[dict[str, Any]]) -> list[str]:
    out = []
    for line in lines:
        seconds = max(0.6, math.ceil(len(re.sub(r"\s", "", line["text"])) / 4 * 10) / 10) if line["lang"] == "Chinese" else 0
        out.append(f"台词: {{{{{line['id']}}}}} = {line.get('speaker', '说话人')} ({line['sx']})：「{to_hans(line['text']) if line['lang'] == 'Chinese' else line['text']}」"
                   + (f"（约 {seconds:.1f} 秒）" if seconds else ""))
    return out


def seen_text(found: dict[str, Any]) -> str:
    """The answer of call P as one line."""
    face = found.get("face") or {}
    items = [found.get("who", ""), (found.get("hair_colour", "") + found.get("hair", "")), found.get("hair_ornament", "")]
    traits = "、".join(str(face.get(k)) for k in ("eyes", "brows", "nose", "mouth", "shape", "skin") if face.get(k))
    items += [f"五官: {traits}"] if traits else []
    items += [found.get(k, "") for k in ("top", "bottom", "shoes")]
    sides = {"left": "左侧", "right": "右侧"}
    items += [sides.get(a.get("side"), "") + str(a.get("item", "")) + (f"（{a['how_worn']}）" if a.get("how_worn") else "")
              for a in found.get("accessories") or [] if a.get("item")]
    if found.get("kind") == "sheet" and found.get("panels"):
        items.append("拼图各栏: " + "；".join(f"{p.get('where', '')} {p.get('view', '')}" for p in found["panels"]))
    scene = found.get("scene") or {}
    items += [str(scene.get("place", "")), "、".join(str(x) for x in scene.get("objects") or []), str(scene.get("light", ""))]
    items += [f"背景: {found['backdrop']}"] if found.get("backdrop") else []
    return to_hans("；".join(x for x in items if x))[:900]
