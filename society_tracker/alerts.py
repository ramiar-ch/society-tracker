from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from . import config
from .dedupe import ExistingKeys
from .models import Opportunity


class AlertError(Exception):
    pass


def send(payload: dict) -> None:
    """POST to the Grok Bot routine. Errors never include the URL or key."""
    url = config.require_env("GROK_WEBHOOK_URL")
    header = config.require_env("GROK_WEBHOOK_HEADER")
    if header.lower().startswith("authorization:"):
        header = header.split(":", 1)[1].strip()
    if not header.lower().startswith("bearer "):
        header = f"Bearer {header}"
    if not url.startswith("https://"):
        raise config.ConfigError("GROK_WEBHOOK_URL must start with https://.")
    try:
        response = httpx.post(url, headers={"Authorization": header}, json=payload, timeout=20)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise AlertError(f"Could not reach Grok Bot ({type(exc).__name__}).") from None
    if response.status_code != 200:
        raise AlertError(f"Grok Bot refused the alert (HTTP {response.status_code}). Check the URL, header and routine.")


def is_quiet(now: datetime) -> bool:
    start, end = config.ALERT_QUIET_HOURS
    return now.hour >= start or now.hour < end


def _line(item: dict, today: date) -> str:
    if item["deadline"]:
        days = (date.fromisoformat(item["deadline"]) - today).days
        left = "deadline passed" if days < 0 else "closes today" if days == 0 else f"{days} day(s) left"
        due = f"closes {item['deadline']} ({left})"
    else:
        due = "no deadline given"
    return " - ".join(filter(None, [f"{item['organisation']}: {item['title']}", due, item["link"]]))


class AlertQueue:
    """Alerts waiting to be sent, kept on disk so a failed or overnight alert is not lost."""

    def __init__(self, path: Path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.seen, self.pending, self.error = data["seen"], data["pending"], data["error"]
        except (OSError, ValueError, KeyError, TypeError):
            self.seen, self.pending, self.error = [], [], None

    def save(self) -> None:
        tmp = self.path.with_suffix(".json.tmp")
        data = {"seen": self.seen, "pending": self.pending, "error": self.error}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, opps: list[Opportunity], *, preview: bool) -> None:
        """Queue opportunities. Previews repeat on every dry run, so each is queued once."""
        known = ExistingKeys()
        for row in self.seen:
            known.add_row(*row)
        for opp in opps:
            if preview and known.contains(opp):
                continue
            row = [opp.title, opp.organisation, opp.link]
            known.add_row(*row)
            self.seen.append(row)
            self.pending.append({
                "title": opp.title, "organisation": opp.organisation, "link": opp.link,
                "deadline": opp.deadline.isoformat() if opp.deadline else None, "preview": preview,
            })

    def set_error(self, text: str | None, now: datetime) -> None:
        """Track the current failure. It is sent once, then daily while it lasts; success clears it."""
        if text is None:
            self.error = None
        elif not self.error or self.error["text"] != text:
            self.error = {"text": text, "sent_at": None}
        elif self.error["sent_at"] and now - datetime.fromisoformat(self.error["sent_at"]) >= timedelta(days=1):
            self.error["sent_at"] = None

    def flush(self, now: datetime) -> None:
        if is_quiet(now):
            return
        if self.pending:
            preview = any(item["preview"] for item in self.pending)
            title = f"{len(self.pending)} new opportunity(ies)" + (" (preview, not in Notion yet)" if preview else " added to Notion")
            lines = [_line(item, now.date()) for item in self.pending]
            send({"kind": "opportunities", "preview": preview, "message": "\n".join([title, *lines])})
            self.pending = []
            self.save()
        if self.error and not self.error["sent_at"]:
            send({"kind": "error", "message": f"Society tracker problem: {self.error['text']}"})
            self.error["sent_at"] = now.isoformat()
            self.save()
