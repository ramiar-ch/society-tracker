from datetime import datetime, timezone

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


def _pages(fetch, cursor=None):
    # SDK auto-pagination follows oldestCursor even for an incremental read.
    forward = cursor is not None
    seen = {cursor}
    while True:
        page = fetch(cursor, "after" if forward else "before")
        if not isinstance(page.has_more, bool) or not isinstance(page.items, list):
            raise BeeperError("Incomplete Beeper response.")
        following = page.newest_cursor if forward else page.oldest_cursor
        if (page.has_more or (forward and page.items)) and (not following or following in seen):
            raise BeeperError("Beeper pagination stalled; retry after checking sync.")
        yield page
        if not page.has_more:
            return
        cursor = following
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

        def fetch(cursor, direction):
            params = dict(cursor=cursor, direction=direction) if cursor else {}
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
        cursor = cutoff = None
        if saved is not None:
            if not isinstance(saved, dict) or len(saved) != 1:
                raise BeeperError("Invalid Beeper checkpoint.")
            cursor = saved.get("cursor")
            if "activated" in saved:
                cutoff = datetime.fromisoformat(saved["activated"])
                if cutoff.tzinfo is None:
                    raise BeeperError("Invalid Beeper activation time.")
            elif not isinstance(cursor, str) or not cursor:
                raise BeeperError("Invalid Beeper cursor.")

        def fetch(token, direction):
            params = dict(cursor=token, direction=direction) if token else {}
            return self.client.messages.list(cid, **params)

        activated = datetime.now(timezone.utc)
        newest = None
        seen = set()
        for page in _pages(fetch, cursor):
            if any(m.account_id != self.account or m.chat_id != cid for m in page.items):
                raise BeeperError("Beeper returned messages outside the requested group.")
            if page.items:
                if not isinstance(page.newest_cursor, str) or not page.newest_cursor:
                    raise BeeperError("Missing Beeper page cursor.")
                if cursor or newest is None:
                    newest = page.newest_cursor
            elif page.has_more:
                raise BeeperError("Incomplete Beeper message page.")
            if saved is None:
                result.initializing += 1
                return {"cursor": newest} if newest else {"activated": activated.isoformat()}
            for m in page.items:
                if not m.id:
                    raise BeeperError("Missing Beeper message ID.")
                if m.id in seen:
                    continue
                seen.add(m.id)
                result.messages_read += 1
                if m.is_deleted or m.is_hidden or m.type not in (None, "TEXT", "IMAGE", "VIDEO", "FILE"):
                    continue
                if not m.text or not m.text.strip() or (cutoff and m.timestamp <= cutoff):
                    continue
                ts = m.timestamp.astimezone().replace(tzinfo=None)
                result.messages.append(Msg(title, ts, "", m.text))
        if newest:
            return {"cursor": newest}
        if saved is None:
            raise BeeperError("No Beeper activation checkpoint.")
        return saved

    def next_state(self, failed_groups: set[str]) -> State:
        updated = self.state.beeper.get(self.account, {}).copy()
        for cid, (title, checkpoint) in self.pending.items():
            if title not in failed_groups:
                updated[cid] = checkpoint
        return State(self.state.groups, {**self.state.beeper, self.account: updated})
