from __future__ import annotations

from datetime import date
from pathlib import Path

from ..models import Msg
from ..parse import parse_export_with_stats
from ..state import State, advance, filter_new
from .base import ReadResult


class ExportReader:
    def __init__(self, folder: Path, group: str | None, since: date | None):
        self.folder, self.group, self.since = folder, group, since

    def read_new(self, state: State) -> ReadResult:
        self.state = state
        msgs, skipped = read_exports(self.folder)
        if self.group:
            msgs = [m for m in msgs if m.group == self.group]
        if self.since:
            self.new = [m for m in msgs if m.ts.date() >= self.since]
        else:
            self.new = filter_new(msgs, state.groups)
        return ReadResult(self.new, len({m.group for m in msgs}), len(msgs), skipped)

    def next_state(self, failed_groups: set[str]) -> State:
        return State(advance(self.state.groups, self.new, failed_groups), self.state.beeper)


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
