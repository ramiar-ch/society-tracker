from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass
class Msg:
    group: str            # from file name
    ts: datetime          # local time as written in the export
    sender: str           # kept in memory only; never written to Notion or logs
    text: str


@dataclass
class Opportunity:
    title: str
    organisation: str
    type: str                      # LLM label, mapped to tracker Type later
    deadline: date | None
    link: str | None
    eligibility: str | None
    source_group: str
    source_message: str | None      # short excerpt, no sender name; goes in Notes
    date_found: date
    restricted_to: str = "unknown"  # LLM eligibility class; used by validation only
    message_date: date | None = None  # date of the source message; used by validation only
