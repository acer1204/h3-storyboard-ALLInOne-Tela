"""What a prompt was written for, and whether that still holds. Pure. ARCHITECTURE.md section 7.6."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .validate import any_field

MODE_NAMES = {"multi": "多圖參考", "replace": "人物替換", "fl": "首尾幀", "t2v": "文生影片"}
AUDIO_NAMES = {"forced": "使用原聲", "generate": "生成聲音", "none": "無聲"}


def sha(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", "replace")).hexdigest()


def is_remake(draft: dict[str, Any]) -> bool:
    """Remake by preset or by the name of the model or a LoRA; used when no preflight is at hand."""
    names = [draft["models"].get("checkpoint", "")] + [r["lora"] for r in draft["loras"] if r.get("on")]
    return draft["form"]["preset"] == "remake" or any("remake" in str(n).lower() for n in names)


def card_marks(draft: dict[str, Any]) -> list[str]:
    """`image:1:<first 16 of the hash>:<role>` of the cards a prompt can talk about."""
    form, cards = draft["form"], draft["cards"]
    if form["mode"] == "t2v":
        keys: list[str] = []
    elif form["mode"] == "fl":
        keys = [k for k in dict.fromkeys(f"image:{n}" for n in (form["first"], form["last"]) if n) if k in cards]
    else:
        skip = {form["inpaint"]["mask"] if form["inpaint"]["on"] else "", form["cn"]["src"] if form["cn"]["on"] else ""}
        keys = [k for k in cards if k not in skip]
    out = []
    for key in keys:
        file = cards[key]["file"]
        ident = file["path"].split(".")[0] if file["src"] == "asset" else sha(file["path"])
        out.append(f"{key}:{ident[:16]}:{cards[key]['role']}")
    return out


def _trim(draft: dict[str, Any]) -> list[float]:
    card = draft["cards"].get("video:1") if draft["form"]["mode"] in ("multi", "replace") else None
    return list(card["trim"]) if card else [0, 0]


def make(draft: dict[str, Any], profile: str, version: str, windows: Any, audio: str, *, job: str = "", skill: str = "",
         remake: bool | None = None, text: str | None = None) -> dict[str, Any]:
    """`draft` = the draft with the patch applied. `windows` = Window list of the preflight, or their number."""
    film = draft["ws"] == "md"
    frames = 0 if film or not isinstance(windows, list) or not windows else int(windows[-1]["end"])
    count = len(windows) if isinstance(windows, list) else int(windows or 1)
    wish = "" if film else str(draft["ai"].get("wish") or "").strip()
    if text is None:
        text = draft["form"]["md"]["text"] if film else draft["form"]["prompt"]
    return {"job": job, "profile": profile, "skill": skill, "version": version, "mode": draft["form"]["mode"],
            "remake": is_remake(draft) if remake is None else remake, "cards": card_marks(draft), "trim": _trim(draft),
            "frames": frames, "windows": 1 if film else max(1, count), "audio": audio, "ratio": draft["form"]["ratio"],
            "prompt_sha": sha(text), "wish_sha": "" if film else sha(wish), "ask_sha": "" if film else ask_sha(draft)}


def ask_sha(draft: dict[str, Any]) -> str:
    """Of the options in the AI panel that decide what the prompt says: 32 digits, and 32 more of the look cards."""
    ai = draft["ai"]
    lines = [[x["speaker"], x["text"], x["lang"]] for x in ai["lines"]] if ai["dialogue"] == "locked" else []
    looks = draft["form"]["looks"] if ai["looks_in_text"] else {}
    both = ([ai["dialogue"], lines, ai["mouth"], ai["background"].strip(), ai["dance"], ai["looks_in_text"]], looks)
    return "".join(sha(json.dumps(x, ensure_ascii=False, sort_keys=True))[:32] for x in both)


def written(draft: dict[str, Any]) -> bool:
    """The text is still the one of the stamp, also when it was changed by hand; False when the user typed another one."""
    old = draft.get("stamp")
    if not old:
        return False
    if draft["ws"] == "md":
        return bool(draft["form"]["md"]["text"].strip())
    text = draft["form"]["prompt"]
    return bool(text.strip()) and (any_field(text) or old.get("prompt_sha") in (sha(text), sha(text.strip())))


def wish_changed(draft: dict[str, Any]) -> bool:
    """The sentence 想拍什麼 is another one than the AI wrote the present prompt for, also when that was changed by hand."""
    old, wish = draft.get("stamp") or {}, str(draft["ai"].get("wish") or "").strip()
    return bool(old.get("wish_sha") and wish and draft["ws"] != "md" and old["wish_sha"] != sha(wish) and written(draft))


def options_changed(draft: dict[str, Any]) -> bool:
    old = (draft.get("stamp") or {}).get("ask_sha")
    if not old or draft["ws"] == "md" or not written(draft):
        return False
    now = ask_sha(draft)
    # the page empties the second half when it has written the look cards into the prompt
    return old[:32] != now[:32] or (len(old) == 64 and old[32:] != now[32:])


def swapped(draft: dict[str, Any]) -> list[str]:
    """Cards with another file than the one the present prompt was written for, also when the text was changed by hand."""
    old, form = draft.get("stamp") or {}, draft["form"]
    if not written(draft):
        return []

    def files(marks: list[str]) -> list[tuple[str, str]]:
        return [(x.rsplit(":", 2)[0], x.rsplit(":", 2)[1]) for x in marks]

    before, now = files(old.get("cards") or []), files(card_marks(draft))
    if form["mode"] == "fl" and old.get("mode") == "fl":            # the place counts here, not the number of the card
        return [] if [x for _, x in before] == [x for _, x in now] else [key for key, _ in now]
    was = dict(before)
    return [key for key, ident in now if was.get(key, ident) != ident]


def moved(draft: dict[str, Any]) -> bool:
    """Video 1 begins at another moment than the prompt was written for."""
    old, trim = draft.get("stamp") or {}, _trim(draft)
    return written(draft) and "video:1" in {x.rsplit(":", 2)[0] for x in old.get("cards") or []} and "video:1" in draft["cards"] \
        and abs((old.get("trim") or trim)[0] - trim[0]) > 0.5


def renew(draft: dict[str, Any], check: dict[str, Any]) -> dict[str, Any] | None:
    """The stamp when the user keeps the text for the present settings: a later change is noticed again."""
    old, effective, numbers = draft.get("stamp"), check.get("effective") or {}, check.get("numbers") or {}
    if not old:
        return None
    new = make(draft, old["profile"], old["version"], len(numbers.get("windows") or [1]), effective.get("audio") or old["audio"],
               job=old["job"], skill=old["skill"], remake=bool(effective.get("remake", is_remake(draft))))
    return {**new, "prompt_sha": old["prompt_sha"], "frames": 0 if draft["ws"] == "md" else int(numbers.get("frames") or 0) or old["frames"]}


def stale(draft: dict[str, Any], check: dict[str, Any]) -> list[str]:
    """Texts for everything that changed since the prompt was written; [] without a stamp."""
    old = draft.get("stamp")
    if not written(draft):
        return []
    out: list[str] = []
    form, effective, numbers = draft["form"], check.get("effective") or {}, check.get("numbers") or {}
    if old["mode"] and old["mode"] != form["mode"]:
        out.append(f"模式從「{MODE_NAMES.get(old['mode'], old['mode'])}」改成「{MODE_NAMES.get(form['mode'], form['mode'])}」")
    remake = bool(effective.get("remake", is_remake(draft)))
    if bool(old["remake"]) != remake:
        out.append("提示詞是為 Remake 模型寫的，現在不是" if old["remake"] else "現在是 Remake 模型，要用另一種寫法")
    now, before = card_marks(draft), list(old["cards"])
    if now != before:
        a, b = {x.rsplit(":", 2)[0]: x for x in before}, {x.rsplit(":", 2)[0]: x for x in now}
        names = []
        for key in sorted(set(a) | set(b)):
            if a.get(key) != b.get(key):
                kind, number = key.split(":")
                label = {"image": "圖片", "video": "影片", "audio": "音訊"}[kind] + " " + number
                names.append(label + ("（新增）" if key not in a else "（已移除）" if key not in b else "（已更換）"))
        out.append("素材改變：" + "、".join(names) if names else "首幀和尾幀互換")
    if any(abs(x - y) > 0.02 for x, y in zip(old["trim"], _trim(draft))):
        out.append("影片 1 的截取範圍改變")
    if draft["ws"] != "md":
        frames = int(numbers.get("frames") or 0)
        if old["frames"] and frames and frames != old["frames"]:
            out.append(f"長度從 {old['frames'] / 24:.2f} 秒改成 {frames / 24:.2f} 秒")
        count = len(numbers.get("windows") or [1])
        if frames and count != old["windows"]:
            out.append(f"窗口從 {old['windows']} 個改成 {count} 個")
        audio = effective.get("audio", "")
        if old["audio"] and audio and audio != old["audio"]:
            out.append(f"聲音從「{AUDIO_NAMES.get(old['audio'], old['audio'])}」改成「{AUDIO_NAMES.get(audio, audio)}」")
    if old["ratio"] and old["ratio"] != form["ratio"]:
        out.append(f"畫幅從 {old['ratio']} 改成 {form['ratio']}")
    return out
