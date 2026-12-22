"""Token estimates and the room a call has. Pure. PROMPTING.md section 5."""
from __future__ import annotations

import math
import struct

ASSUMED_CTX = 32768
FULL_CTX = 24576
LEAN_CTX = 12288
SPARE = 600                 # list of errors in a repair turn
_IMAGE_AREA = 784           # pixels per token of common vision models


def _wide(char: str) -> bool:
    return char >= "\u2e80"


def text_tokens(text: str) -> int:
    """0.91 per CJK character and 0.26 per other one, fitted on the skill texts, plus 5 %."""
    if not text:
        return 0
    wide = sum(1 for c in text if _wide(c))
    return math.ceil((wide * 0.91 + (len(text) - wide) * 0.26) * 1.05)


def jpeg_size(data: bytes) -> tuple[int, int]:
    """(width, height) from the frame header of a JPEG; (0, 0) when it is none."""
    if data[:2] != b"\xff\xd8":
        return 0, 0
    pos = 2
    while pos + 9 < len(data):
        if data[pos] != 0xFF:
            return 0, 0
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in (0x01, *range(0xD0, 0xD9)):
            pos += 2
            continue
        size = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            high, wide = struct.unpack(">HH", data[pos + 5:pos + 9])
            return wide, high
        if marker == 0xDA or size < 2:
            return 0, 0
        pos += 2 + size
    return 0, 0


def image_tokens(data: bytes, factor: float = 1.0) -> int:
    wide, high = jpeg_size(data)
    area = wide * high or 1024 * 768
    return max(64, math.ceil(area / _IMAGE_AREA * factor))


def tier(n_ctx: int) -> str:
    return "full" if n_ctx >= FULL_CTX else "lean" if n_ctx >= LEAN_CTX else "too_small"


def answer_tokens(wanted: int, n_ctx: int) -> int:
    """Length of the answer to ask for; smaller contexts get shorter answers."""
    return wanted if n_ctx >= FULL_CTX else min(wanted, 2500 if n_ctx >= 16000 else 2000)


def room(n_ctx: int, max_tokens: int, repair: bool = True) -> int:
    """Input tokens that fit beside the answer and, with `repair`, one repair turn; 5 % stay free."""
    again = max_tokens + SPARE if repair else 0
    return max(0, n_ctx - max_tokens - again - math.ceil(n_ctx * 0.05))


def parts_tokens(parts: list, factor: float = 1.0) -> int:
    """Estimate for a list of str | (label, jpeg)."""
    total = 0
    for part in parts:
        if isinstance(part, str):
            total += text_tokens(part) + 4
        else:
            total += text_tokens(part[0]) + image_tokens(part[1], factor) + 8
    return total
