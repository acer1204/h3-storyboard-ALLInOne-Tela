"""LoRA rows of a draft (own rows, recipe, always-on set) and trigger words in prompts."""
from __future__ import annotations

import re
from typing import Any

from . import forms

MAX_ROWS = 50
_SECTIONS = ("subject_definitions", "summary", "retention_analysis", "detailed_description",
             "integrated_multimodal_description", "overall_soundscape", "non_diegetic_music")
# "[Shot 2] At 00:03.000, " stays together; the words go behind the time
_SHOT = re.compile(r"\[Shot\s*\d+\]\s*(At\s+\d{1,2}:\d{2}(?:\.\d+)?\s*,\s*)?", re.I)
_WEIGHT = re.compile(r"\([^()\n]{1,80}:\s*\d+(?:\.\d+)?\)")


def file_key(name: str) -> str:
    """Same file, whatever slashes or letter case the name is written with."""
    return str(name or "").replace("\\", "/").strip("/").casefold()


def join_words(*texts: str) -> str:
    """One line of trigger words, each once, in order."""
    seen: set[str] = set()
    out: list[str] = []
    for text in texts:
        # "||" would split the prompt; a leading @ = # would change the structure of an md
        for word in re.split(r"[,，\r\n]+", str(text or "").replace("||", " ")):
            word = " ".join(word.split()).lstrip("@=# ")
            if word and word.casefold() not in seen:
                seen.add(word.casefold())
                out.append(word)
    return ", ".join(out)


def _setting(app: Any, key: str, default: Any) -> Any:
    service = getattr(app, "settings", None)
    if service is None:
        return default
    value = service.get(key)
    return default if value is None else value


def find_recipe(app: Any, recipe_id: str) -> dict[str, Any] | None:
    if not recipe_id:
        return None
    for row in _setting(app, "lora_recipes", []) or []:
        if isinstance(row, dict) and row.get("id") == recipe_id:
            return row
    return None


def expand(app: Any, draft: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Rows for the LoRA stack node with their origin, and the trigger words.

    One file is used once: own row before recipe before always-on set. Strength 0 switches a file off.
    """
    recipe = find_recipe(app, draft.get("recipe") or "") or {}
    must = (_setting(app, "lora_must", {}) or {}) if draft.get("must") else {}
    sources = [("stack", [r for r in draft.get("loras") or [] if r.get("on")]),
               ("recipe", recipe.get("loras") or []), ("must", must.get("loras") or [])]
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for origin, items in sources:
        for item in items:
            name = str(item.get("lora") or "").strip()
            if not name or name in ("None", "none") or file_key(name) in seen:
                continue
            seen.add(file_key(name))
            try:
                strength = float(item.get("strength", 1))
            except (TypeError, ValueError):
                strength = 1.0
            strength = max(-10.0, min(10.0, strength))
            if strength:
                value = int(strength) if strength == int(strength) else round(strength, 4)
                rows.append({"lora": name, "strength": value, "from": origin})
    words = join_words(must.get("words") or "", recipe.get("words") or "") if draft.get("triggers") else ""
    return rows[:MAX_ROWS], words


def has_weight_syntax(text: str) -> bool:
    """`(word:1.2)` is read as plain text by the H3 encoder."""
    return bool(_WEIGHT.search(str(text or "")))


def insert_words(prompt: str, words: str) -> str:
    """Puts the trigger words unchanged at the start of every shot of the main section, else of the text.

    Works on every `||` part. A place that already starts with the words is left alone.
    """
    words = " ".join(str(words or "").split())
    text = str(prompt or "")
    if not words or not text.strip():
        return text
    parts = forms.split_parts(text)
    if len(parts) > 1:
        return forms.join_parts([_insert(part, words) for part in parts])
    return _insert(text, words)


def _insert(text: str, words: str) -> str:
    piece = words + (" " if words[-1] in ",.;:!?，。；：！？" else ", ")
    heads = [(m.start(), m.end(), m.group(1).lower())
             for m in re.finditer(r"(?mi)^[ \t]*(" + "|".join(_SECTIONS) + r")[ \t]*[:：][ \t]*", text)]
    main = next((h for name in ("detailed_description", "integrated_multimodal_description")
                 for h in heads if h[2] == name), None)
    if main is None:
        lead = len(text) - len(text.lstrip())
        return text if text[lead:].startswith(words) else text[:lead] + piece + text[lead:]
    start = main[1]
    end = min((h[0] for h in heads if h[0] >= start), default=len(text))
    body = text[start:end]
    spots: list[int] = []
    for found in _SHOT.finditer(body):
        before = body[:found.start()].rstrip(" \t")
        # with a time it always opens a shot; without one it may be a mention inside a sentence
        if not found.group(1) and before and before[-1] not in ".!?。！？:：\n)]>\"'”’」』":
            continue
        spots.append(found.end())
    if not spots:
        spots = [len(body) - len(body.lstrip())]
    for spot in reversed(spots):
        if not body[spot:].startswith(words):
            body = body[:spot] + piece + body[spot:]
    return text[:start] + body + text[end:]
