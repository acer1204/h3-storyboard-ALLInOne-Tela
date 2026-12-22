"""Prompts for long renders with context windows: split by shot, by time tags, and the brief for another AI. Pure."""
from __future__ import annotations

import re
from typing import Any

from .validate import SIX, THREE, join_fields, split_fields

FPS = 24
SEP = "\n\n||\n\n"
NEAR_S = 0.05               # a shot this close to a border belongs to the later window
SHORT_S = 0.3               # a repeat shorter than this needs no carry-on shot

_PART = re.compile(r"\s\|\|\s")
_HEAD = re.compile(r"\[Shot\s*(\d+)\]", re.I)
_AT = re.compile(r"\s*[,，]?\s*(?:At|在)?\s*(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\s*(?:秒|时)?\s*[,，、:：]?\s*", re.I)
_FROM_TO = re.compile(r"\s*[(（]?\s*(\d+(?:\.\d+)?)\s*[-–—~至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s\b|seconds?\b)\s*[)）]?\s*[,，、:：]?\s*", re.I)
_TIMED = re.compile(r"^[ \t]*\[(\d{1,2}):(\d{2}(?:[.:]\d{1,3})?)\s*[-–—~]\s*(\d{1,2}):(\d{2}(?:[.:]\d{1,3})?)\][ \t]*")
_APPEARS = re.compile(r"\s*[(（]appears in ([^)）\n]*)[)）]", re.I)


def seconds_of(window: dict[str, Any]) -> tuple[float, float, float]:
    """(start, end, start of the new part) of a Window dict in seconds."""
    return window["start"] / FPS, window["end"] / FPS, window["new_start"] / FPS


def clock(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def align_line(first: bool, last: bool, seconds: float, shots: int | str = 1, *, both: bool | None = None) -> str:
    """First line of a prompt with key frames; "" without any.

    `shots` = number of the last shot, or "{N}" when `validate.check` shall fill it in.
    `both` = two pictures are sent with the render."""
    end = f"{int(seconds * 100 + 1e-6) / 100:.2f}"
    both = first and last if both is None else both
    if first and last:
        return ("How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the "
                f"0.00-second mark of the target video; Picture 2 (from Shot {shots}) aligns with the {end}-second mark "
                "of the target video.")
    if first:
        return ("For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully "
                "referenced.")
    if last:
        return ("How the reference pictures align with the target video — "
                f"<Picture {2 if both else 1}> (from [Shot {shots}]) aligns with the {end}-second mark of the target video.")
    return ""


def _fields(text: str) -> tuple[str, list[tuple[str, str]], int]:
    """(text before the first field, fields, index of the main field or -1)."""
    for names, main in ((SIX, "detailed_description"), (THREE, THREE[0])):
        parts = split_fields(text, names)
        order = [p[0] for p in parts]
        if main in order:
            head = re.search(rf"^[ \t]*{order[0]}[ \t]*[:：]", text, re.M | re.I)
            return text[:head.start()].strip() if head else "", parts, order.index(main)
    return "", [("", text.strip())], -1


def _shots(body: str, total: float) -> tuple[str, list[dict[str, Any]], bool]:
    """(text before the first shot, shots with a start time, True when times had to be guessed)."""
    heads = list(_HEAD.finditer(body))
    shots: list[dict[str, Any]] = []
    for i, m in enumerate(heads):
        text = body[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(body)]
        at = None
        t = _FROM_TO.match(text)
        if t:
            at = float(t.group(1))
        else:
            t = _AT.match(text)
            if t:
                at = int(t.group(1)) * 60 + int(t.group(2)) + int(((t.group(3) or "") + "000")[:3]) / 1000
        shots.append({"number": int(m.group(1)), "at": at, "text": (text[t.end():] if t else text).strip(" \t,，\n")})
    guessed = False
    if shots:
        shots[0]["at"] = 0.0
    i = 1
    while i < len(shots):
        if shots[i]["at"] is not None:
            i += 1
            continue
        guessed = True
        j = i
        while j < len(shots) and shots[j]["at"] is None:
            j += 1
        a, b = shots[i - 1]["at"], shots[j]["at"] if j < len(shots) else total
        for k in range(i, j):
            shots[k]["at"] = a + (b - a) * (k - i + 1) / (j - i + 1)
        i = j
    return body[:heads[0].start()].strip() if heads else body.strip(), shots, guessed


def _renumber(text: str, numbers: dict[int, int]) -> str:
    """`(appears in [Shot 2], [Shot 3])` with the numbers of this part."""
    def swap(m: re.Match[str]) -> str:
        found = sorted({numbers[int(n)] for n in re.findall(r"\d+", m.group(1)) if int(n) in numbers})
        return f" (appears in {', '.join(f'[Shot {n}]' for n in found)})" if found else ""
    return _APPEARS.sub(swap, text)


def split_shots(text: str, windows: list[dict[str, Any]]) -> dict[str, Any]:
    """One prompt part per window; every shot goes to the window in which it starts."""
    text = str(text or "").replace("\r\n", "\n").strip()
    if len(windows) <= 1:
        return {"text": text, "parts": 1, "warnings": ["這個長度只有一個窗口，不必分割"]}
    if _PART.search(text):
        return {"text": text, "parts": len(_PART.split(text)), "warnings": ["提示詞已經分段，沒有再分割"]}
    lead, parts, main = _fields(text)
    index = max(main, 0)
    total = windows[-1]["end"] / FPS
    style, shots, guessed = _shots(parts[index][1], total)
    warnings: list[str] = []
    if not shots:
        return {"text": text, "parts": 1, "warnings": ["找不到 [Shot 1] 這類鏡頭標記，無法按鏡頭分割"]}
    if guessed:
        warnings.append("有些鏡頭沒有寫時間，已平均分配")
    if any(b["at"] <= a["at"] for a, b in zip(shots, shots[1:])):
        shots.sort(key=lambda s: s["at"])
        warnings.append("鏡頭時間沒有遞增，已依時間排序")
    late = [s["number"] for s in shots if s["at"] >= total]
    if late:
        warnings.append(f"鏡頭 {'、'.join(map(str, late))} 的時間超過片長，放進最後一段")
    english = len(re.findall(r"[\u4e00-\u9fff]", parts[index][1])) < len(re.findall(r"[A-Za-z]{2,}", parts[index][1]))
    groups: list[list[dict[str, Any]]] = [[] for _ in windows]
    for shot in shots:
        k = next((i for i, w in enumerate(windows) if shot["at"] < w["new_end"] / FPS - NEAR_S), len(windows) - 1)
        groups[k].append(shot)
    out: list[str] = []
    last = shots[0]["number"]
    for k, group in enumerate(groups):
        start, end, _ = seconds_of(windows[k])
        chunks = [style] if style else []
        number, numbers = 0, {}
        if k and not (group and group[0]["at"] - start < SHORT_S):
            number = 1
            numbers[last] = 1
            if group:
                carry = ("The picture continues from where it was, with the same place, people and camera; no new action "
                         "starts and nobody speaks.") if english else \
                    "画面接着之前的样子继续：同一个地点、同样的人物和机位，没有新的动作开始，也没有人说话。"
            else:
                carry = ("The same shot goes on: the movement that has begun continues slowly and naturally, and nobody "
                         "speaks.") if english else "同一个镜头继续：已经开始的动作自然、缓慢地延续下去，没有人说话。"
                warnings.append(f"第 {k + 1} 段沒有新的鏡頭，寫成延續畫面")
            chunks.append(f"[Shot 1] {carry}")
        for shot in group:
            number += 1
            numbers[shot["number"]] = number
            local = min(max(0.0, shot["at"] - start), max(0.0, end - start - SHORT_S))
            chunks.append(f"[Shot {number}] " + (f"At {clock(local)}, " if number > 1 else "") + shot["text"])
        if group:
            last = group[-1]["number"]
        body = "\n".join(chunks)
        if main < 0:
            out.append(body)
            continue
        fields = []
        for i, (name, value) in enumerate(parts):
            if i == index:
                value = body
            elif name == "retention_analysis":
                value = _renumber(value, numbers)
            elif name == "summary":
                shown = "、".join(str(s["number"]) for s in group)
                if english:
                    value += f" This part only shows {'shot ' + shown.replace('、', ', ') if group else 'the same shot going on'}" \
                             " of the whole film."
                else:
                    value += f"本段只演{'全片的第 ' + shown + ' 个镜头' if group else '同一个镜头的延续'}。"
            fields.append((name, value))
        text_k = join_fields(fields)
        if lead:
            text_k = _lead(lead, k, len(windows), end - start, number, text_k)
        out.append(text_k)
    return {"text": SEP.join(out), "parts": len(out), "warnings": warnings}


def _lead(lead: str, k: int, count: int, seconds: float, shots: int, body: str) -> str:
    """The line about key frames: the first picture only in part 1, the last one only in the last part."""
    if "0.00" in lead and "Picture 2" in lead:
        line = align_line(True, False, seconds) if k == 0 else \
            align_line(False, True, seconds, shots, both=True) if k == count - 1 else ""
    elif "at 0.00 seconds" in lead:
        line = lead if k == 0 else ""
    elif "aligns with the" in lead:
        line = align_line(False, True, seconds, shots) if k == count - 1 else ""
    else:
        line = lead
    return f"{line}\n\n{body}" if line else body


def _seconds(minutes: str, seconds: str) -> float:
    return int(minutes) * 60 + float(seconds.replace(":", "."))


def split_timed(text: str, windows: list[dict[str, Any]]) -> list[str]:
    """One text per window: lines `[mm:ss.xx-mm:ss.xx] …` only where they overlap, and without their tags."""
    out = []
    for window in windows or [{"start": 0, "end": 1 << 30, "new_start": 0}]:
        start, end, _ = seconds_of(window)
        keep = []
        for line in text.split("\n"):
            m = _TIMED.match(line)
            if m:
                a, b = _seconds(m.group(1), m.group(2)), _seconds(m.group(3), m.group(4))
                shared, length = min(b, end) - max(a, start), max(0.0, b - a)
                need = length / 2 if "<d>" in line else min(0.5, length)
                if len(windows) > 1 and (shared <= 0 or shared < need - 1e-6):
                    continue
                line = line[m.end():]
            keep.append(line)
        out.append("\n".join(keep).strip())
    return out


def brief(windows: list[dict[str, Any]], *, mode: str, ratio: str, sound: bool, wish: str = "", prompt: str = "") -> str:
    """A request for an AI outside this program: the parts with their times and the rules."""
    total = windows[-1]["end"] / FPS if windows else 0
    names = THREE if mode in ("fl", "t2v") else SIX
    rows = []
    for k, window in enumerate(windows):
        start, end, new = seconds_of(window)
        row = f"第 {k + 1} 段：全片 {start:.2f}-{end:.2f} 秒，本段长 {end - start:.2f} 秒"
        if k:
            row += f"；本段的 0.00-{new - start:.2f} 秒重复上一段，新内容从 {new - start:.2f} 秒开始"
        rows.append(row)
    rules = [
        f"按顺序写 {len(windows)} 段提示词，段与段之间单独一行写 ||，前后各空一行。" if len(windows) > 1 else "写一段提示词。",
        "每段都是完整的提示词，段落名称照抄并各出现一次：" + " / ".join(f"{n}:" for n in names),
        "正文用简体中文，段落名称、标签、镜头标记和运镜术语用英文。",
        "镜头写 [Shot 1]、[Shot 2] At MM:SS.mmm,；时间从本段的 0 秒算起，[Shot 1] 不写时间。",
        "人物、场景的定义每段都要完整重复，文字相同；不要写“上一段”“刚才”。",
    ]
    if len(windows) > 1:
        rules.append("第 2 段起，[Shot 1] 只写同一画面继续，没有新动作，也没有人说话；每句台词只出现在一段里。")
    if not sound:
        rules.append("影片没有声音：overall_soundscape 和 non_diegetic_music 写 N/A，不写台词。")
    text = [f"请为 MiniMax H3 写视频提示词。总长 {total:.2f} 秒" + (f"，画幅 {ratio}" if ratio and ratio != 'auto' else "") + "。",
            "", "分段时间：", *rows, "", "规则：", *(f"{i}. {rule}" for i, rule in enumerate(rules, 1))]
    if wish.strip():
        text += ["", "我的要求：", wish.strip()]
    if prompt.strip():
        text += ["", "请改写这份提示词，保留内容：", prompt.strip()]
    return "\n".join(text)
