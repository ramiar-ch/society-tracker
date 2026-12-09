from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .models import Msg

_INVISIBLE = re.compile("[\u200e\u200f\u202a-\u202e\ufeff]")
_STAMP = (
    r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2}),?\s+"
    r"(\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?(?:\s*([AaPp])\.?\s?[Mm]\.?)?"
)
# Android: "09/12/2026, 21:05 - Name: text"   iPhone: "[09/12/2026, 21:05:12] Name: text"
_LINE = re.compile(rf"^(?:\[{_STAMP}\]\s?|{_STAMP}\s-\s)(.*)$")
_SENDER = re.compile(r"^([^:]{1,80}?):\s?(.*)$", re.DOTALL)
# System notices that iPhone exports attribute to the group name or a member.
_SYSTEM_TEXT = re.compile(
    r"^(messages and calls are end-to-end encrypted"
    r"|.{0,80}joined using this group[’']s invite link\.?$"
    r"|.{0,80}changed the (group description|subject|group name)( (to|from) .*)?\.?$"
    r"|.{0,80}changed this group[’']s (icon|settings).{0,80}$"
    r"|.{0,80}created (this )?group( [\"“].*)?\.?$"
    r"|this message was deleted\.?$"
    r"|you deleted this message\.?$)",
    re.IGNORECASE,
)


def _clean(line: str) -> str:
    return _INVISIBLE.sub("", line).replace("\u202f", " ").replace("\xa0", " ")


def _timestamp(parts: tuple[str | None, ...]) -> datetime | None:
    day, month, year, hour, minute, second, ampm = parts
    d, m, y, h = int(day), int(month), int(year), int(hour)
    if y < 100:
        y += 2000
    if m > 12 and d <= 12:  # unambiguous month-first export; otherwise assume dd/mm
        d, m = m, d
    if ampm:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ampm.lower() == "p" else 0)
    try:
        return datetime(y, m, d, h, int(minute), int(second or 0))
    except ValueError:
        return None


def parse_lines(lines: list[str], group: str) -> tuple[list[Msg], int]:
    """Parse export lines. Returns (messages, number of unparseable lines skipped)."""
    msgs: list[Msg] = []
    skipped = 0
    current: Msg | None = None  # message that continuation lines attach to

    def flush() -> None:
        if current is not None:
            current.text = current.text.strip()
            if current.text and not _SYSTEM_TEXT.match(current.text):
                msgs.append(current)

    for raw in lines:
        line = _clean(raw.rstrip("\r\n"))
        m = _LINE.match(line)
        if not m:
            if current is not None:
                current.text += "\n" + line
            elif line.strip():
                skipped += 1
            continue
        flush()
        current = None
        g = m.groups()
        stamp = g[0:7] if g[0] is not None else g[7:14]
        ts = _timestamp(stamp)
        if ts is None:
            skipped += 1
            continue
        sender = _SENDER.match(g[14])
        if not sender:  # system message: no "Name:" part
            continue
        current = Msg(group=group, ts=ts, sender=sender.group(1).strip(), text=sender.group(2))
    flush()
    return msgs, skipped


def parse_export_with_stats(path: Path, group: str | None = None) -> tuple[list[Msg], int]:
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    return parse_lines(text.splitlines(), group or Path(path).stem)


def parse_export(path: Path, group: str | None = None) -> list[Msg]:
    return parse_export_with_stats(path, group)[0]
