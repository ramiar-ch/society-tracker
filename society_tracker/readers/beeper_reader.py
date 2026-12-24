from datetime import datetime, timedelta, timezone

import httpx
from beeper_desktop_api import BeeperDesktop

from ..config import ConfigError, require_env
from ..models import Msg
from ..state import State
from .base import ReadResult


class BeeperError(Exception):
    pass


def local_client() -> BeeperDesktop:
    return BeeperDesktop(
        access_token=require_env("BEEPER_TOKEN"),
        base_url="http://localhost:23373",
        http_client=httpx.Client(trust_env=False, follow_redirects=False, timeout=10),
        max_retries=0,
    )


def accounts(client: BeeperDesktop) -> dict[str, str]:
    return {a.account_id: a.status for a in client.accounts.list() if a.bridge.type == "whatsapp"}


def _pages(fetch):
    """Yield pages from newest to oldest."""
    cursor, seen = None, set()
    while True:
        page = fetch(**({"cursor": cursor, "direction": "before"} if cursor else {}))
        if not isinstance(page.has_more, bool) or not isinstance(page.items, list):
            raise BeeperError("Incomplete Beeper response.")
        yield page
        cursor = page.oldest_cursor
        # Beeper can report hasMore with no cursor when older history is not loaded.
        if not page.has_more or not cursor:
            return
        if cursor in seen:
            raise BeeperError("Beeper pagination stalled; retry after checking sync.")
        seen.add(cursor)


def _resolve(groups: dict[str, str], key: str) -> str:
    matches = [cid for cid, title in groups.items() if key in (cid, title)]
    if len(matches) != 1:
        raise ConfigError("Missing or ambiguous group. Check --list-groups and use an allowed ID.")
    return matches[0]


class BeeperReader:
    def __init__(self, client: BeeperDesktop, account: str, allowed: list[str], group: str | None = None):
        self.client, self.account = client, account
        self.allowed, self.group = allowed, group

    def groups(self) -> dict[str, str]:
        if accounts(self.client).get(self.account) != "connected":
            raise ConfigError("Check account_id and wait for the dedicated WhatsApp account to connect.")

        def fetch(**params):
            return self.client.chats.list(account_ids=[self.account], **params)

        return {
            chat.id: chat.title
            for page in _pages(fetch) for chat in page.items
            if chat.account_id == self.account and chat.type == "group" and chat.id and chat.title
        }

    def read_new(self, state: State) -> ReadResult:
        groups = self.groups()
        selected = {_resolve(groups, key) for key in self.allowed}
        if not selected:
            raise ConfigError("No groups selected.")
        if self.group is not None:
            cid = _resolve(groups, self.group)
            if cid not in selected:
                raise ConfigError("Group not in the allow-list.")
            selected = {cid}
        self.state = state
        self.pending = {}
        saved = state.beeper.get(self.account, {})
        result = ReadResult([], len(selected), 0)
        for cid in sorted(selected):
            title = groups[cid]
            if cid in saved and not saved[cid]:
                raise BeeperError("Missing Beeper checkpoint. Restore state.json.")
            checkpoint = self._read_chat(cid, title, saved.get(cid), result)
            self.pending[cid] = (title, checkpoint)
        result.messages.sort(key=lambda m: m.ts)
        return result

    def _read_chat(self, cid: str, title: str, saved: dict[str, str] | None, result: ReadResult) -> dict[str, str]:
        cursor = since = None
        if saved is not None:
            if not isinstance(saved, dict):
                raise BeeperError("Invalid Beeper checkpoint.")
            cursor = saved.get("cursor")
            if "activated" not in saved and (not isinstance(cursor, str) or not cursor):
                raise BeeperError("Invalid Beeper cursor.")
            if time := saved.get("activated") or saved.get("at"):
                since = datetime.fromisoformat(time)
                if since.tzinfo is None:
                    raise BeeperError("Invalid Beeper checkpoint time.")

        def fetch(**params):
            return self.client.messages.list(cid, **params)

        checkpoint = saved or {"activated": datetime.now(timezone.utc).isoformat()}
        new, found, passed = {}, False, False
        for number, page in enumerate(_pages(fetch)):
            if any(m.account_id != self.account or m.chat_id != cid for m in page.items):
                raise BeeperError("Beeper returned messages outside the requested group.")
            if any(not m.id or not m.sort_key for m in page.items):
                raise BeeperError("Incomplete Beeper message.")
            if number == 0 and page.items:
                checkpoint = {"cursor": page.items[0].sort_key, "at": page.items[0].timestamp.isoformat()}
            if saved is None:
                result.initializing += 1
                return checkpoint
            for m in page.items:
                if cursor and m.sort_key == cursor:
                    found = True
                    break
                new.setdefault(m.id, m)
            # Late-synced messages can be out of time order, so look a day past the checkpoint before giving up on it.
            passed = bool(since and page.items) and all(m.timestamp < since - timedelta(days=1) for m in page.items)
            if found or passed:
                break
        if cursor and not found and not passed:
            raise BeeperError("Saved position not found in Beeper. Open the group in Beeper, let it sync, then retry.")
        for m in new.values():
            if not found and m.timestamp < since:
                continue
            result.messages_read += 1
            if m.is_deleted or m.is_hidden or m.type not in (None, "TEXT", "IMAGE", "VIDEO", "FILE"):
                continue
            if m.text and m.text.strip():
                result.messages.append(Msg(title, m.timestamp.astimezone().replace(tzinfo=None), "", m.text))
        return checkpoint

    def next_state(self, failed_groups: set[str]) -> State:
        updated = self.state.beeper.get(self.account, {}).copy()
        for cid, (title, checkpoint) in self.pending.items():
            if title not in failed_groups:
                updated[cid] = checkpoint
        return State(self.state.groups, {**self.state.beeper, self.account: updated})
