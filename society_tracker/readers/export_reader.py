from __future__ import annotations

from pathlib import Path

from ..models import Msg
from ..parse import parse_export_with_stats


def read_exports(folder: Path) -> tuple[list[Msg], int]:
    """Read every .txt export in the folder. Returns (messages, unparseable line count)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Chats folder not found: {folder}")
    msgs: list[Msg] = []
    skipped = 0
    for path in sorted(folder.glob("*.txt")):
        parsed, bad = parse_export_with_stats(path)
        msgs.extend(parsed)
        skipped += bad
    return msgs, skipped


def read_all_exports(folder: Path) -> list[Msg]:
    return read_exports(folder)[0]
