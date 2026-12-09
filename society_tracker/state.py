from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .models import Msg


def load_state(path: Path) -> dict[str, datetime]:
    path = Path(path)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {group: datetime.fromisoformat(ts) for group, ts in data.get("groups", {}).items()}


def filter_new(msgs: list[Msg], state: dict[str, datetime]) -> list[Msg]:
    return [m for m in msgs if m.group not in state or m.ts > state[m.group]]


def advance(state: dict[str, datetime], msgs: list[Msg], skip_groups: set[str] = frozenset()) -> dict[str, datetime]:
    """Return a copy of state moved forward to the latest message per group (never backwards)."""
    new = dict(state)
    for m in msgs:
        if m.group not in skip_groups and (m.group not in new or m.ts > new[m.group]):
            new[m.group] = m.ts
    return new


def save_state(path: Path, state: dict[str, datetime]) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = {"groups": {group: ts.isoformat() for group, ts in sorted(state.items())}}
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
