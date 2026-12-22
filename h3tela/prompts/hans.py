"""Traditional to Simplified Chinese by a character table with phrase exceptions. Pure."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_FILE = Path(__file__).resolve().parent.parent / "data" / "t2s.txt"
_SPOKEN = re.compile(r"(<d>\s*\[)([^\]\r\n]{1,40})(\])(.*?)(</d>|\Z)", re.S)
_CHINESE = re.compile(r"chinese|mandarin|cantonese|中文|普通|粤|粵|国语|國語", re.I)


@lru_cache(maxsize=1)
def _table() -> tuple[dict[int, str], dict[str, str], re.Pattern[str]]:
    chars: dict[int, str] = {}
    phrases: dict[str, str] = {}
    mode = ""
    for line in _FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            mode = line
        elif mode == "[chars]":
            for pair in line.split():
                chars[ord(pair[0])] = pair[1:]
        elif mode == "[phrases]":
            for item in line.split():
                src, _, dst = item.partition("=")
                phrases[src] = dst
    words = sorted(phrases, key=len, reverse=True)
    return chars, phrases, re.compile("|".join(map(re.escape, words)))


def _convert(text: str) -> str:
    chars, phrases, pattern = _table()
    out: list[str] = []
    pos = 0
    for m in pattern.finditer(text):
        out.append(text[pos:m.start()].translate(chars))
        out.append(phrases[m.group(0)])
        pos = m.end()
    out.append(text[pos:].translate(chars))
    return "".join(out)


def to_hans(text: str) -> str:
    """Converts everything except spoken text whose language tag is not Chinese."""
    if not text or text.isascii():
        return text
    out: list[str] = []
    pos = 0
    for m in _SPOKEN.finditer(text):
        if _CHINESE.search(m.group(2)):
            continue
        out.append(_convert(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_convert(text[pos:]))
    return "".join(out)
