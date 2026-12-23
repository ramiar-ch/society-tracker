from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .models import Msg


@dataclass
class State:
    groups: dict[str, datetime] = field(default_factory=dict)
    beeper: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)


def load_tracker(path: Path) -> State:
    path = Path(path)
    if not path.exists():
        return State()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("groups"), dict):
        raise ValueError("Invalid tracker state")
    beeper = data.get("beeper", {})
    if not isinstance(beeper, dict) or not all(isinstance(chats, dict) for chats in beeper.values()):
        raise ValueError("Invalid Beeper state")
    return State({group: datetime.fromisoformat(ts) for group, ts in data["groups"].items()}, beeper)


def load_state(path: Path) -> dict[str, datetime]:
    return load_tracker(path).groups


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
    save_tracker(path, State(state, load_tracker(path).beeper))


def save_tracker(path: Path, state: State) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = {"groups": {group: ts.isoformat() for group, ts in sorted(state.groups.items())}}
    if state.beeper:
        payload["beeper"] = state.beeper
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
