from dataclasses import dataclass
from typing import Protocol

from ..models import Msg
from ..state import State


@dataclass
class ReadResult:
    messages: list[Msg]
    groups: int
    messages_read: int
    unparseable: int = 0
    initializing: int = 0


class MessageReader(Protocol):
    def read_new(self, state: State) -> ReadResult: ...

    def next_state(self, failed_groups: set[str]) -> State: ...
