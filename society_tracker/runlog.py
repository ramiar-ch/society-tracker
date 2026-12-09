from __future__ import annotations

import csv
from pathlib import Path

COLUMNS = [
    "run_at",
    "mode",
    "groups",
    "messages_read",
    "new_messages",
    "candidates",
    "extracted",
    "dropped_invalid",
    "duplicates",
    "added",
    "errors",
]


def append_run(path: Path, row: dict) -> None:
    """Append one row of counts for this run (never message text)."""
    path = Path(path)
    is_new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if is_new:
            writer.writeheader()
        writer.writerow({column: row.get(column, 0) for column in COLUMNS})
