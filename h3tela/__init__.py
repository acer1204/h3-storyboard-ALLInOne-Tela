"""H3 Storyboard Tela: a standalone web UI for the FeiHou Easy H3 tela Studio workflow."""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NAME = "H3 Storyboard Tela"


def read_version() -> str:
    """The file VERSION is the single source of truth (vA.BB.CC)."""
    return (REPO / "VERSION").read_text(encoding="utf-8").strip()


VERSION = read_version()
