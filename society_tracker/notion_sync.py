from __future__ import annotations

import logging
import time

from notion_client import Client
from notion_client.errors import APIResponseError, RequestTimeoutError

from . import config
from .dedupe import ExistingKeys
from .models import Opportunity

_TEXT_LIMIT = 2000  # Notion's limit for one rich text item


class NotionAccessError(Exception):
    """401/403/404 from Notion: bad token, or the integration is not connected to the tracker."""


_client: Client | None = None


def get_client() -> Client:
    global _client
    if _client is None:
        # Passing a logger stops notion-client adding its own console handler (which doubled every warning).
        _client = Client(auth=config.require_env("NOTION_TOKEN"), logger=logging.getLogger("notion_client"))
    return _client


def data_source_id() -> str:
    return config.require_env("NOTION_OPPORTUNITIES_DB_ID").removeprefix("collection://")


def _call(fn, **kwargs):
    """Call the Notion API, retrying 429/5xx/timeouts with exponential backoff."""
    for attempt in range(config.NOTION_ATTEMPTS):
        try:
            return fn(**kwargs)
        except APIResponseError as exc:
            if exc.status in (401, 403, 404):
                raise NotionAccessError(
                    f"Notion returned {exc.status}. Check NOTION_TOKEN and NOTION_OPPORTUNITIES_DB_ID, and that the "
                    "integration is connected to the Opportunities tracker (tracker > ... > Connections)."
                ) from None
            if not (exc.status == 429 or exc.status >= 500) or attempt == config.NOTION_ATTEMPTS - 1:
                raise
        except RequestTimeoutError:
            if attempt == config.NOTION_ATTEMPTS - 1:
                raise
        time.sleep(2 ** (attempt + 1))
    raise AssertionError("unreachable")


def _plain(prop: dict | None) -> str:
    if not prop:
        return ""
    return "".join(part.get("plain_text", "") for part in prop.get(prop.get("type", ""), []) or [])


def load_existing_keys(client: Client | None = None) -> ExistingKeys:
    """Load dedupe keys for every row in the tracker (paginates through all pages)."""
    client = client or get_client()
    keys = ExistingKeys()
    cursor = None
    while True:
        kwargs = {"data_source_id": data_source_id(), "page_size": 100}
        if cursor:
            kwargs["start_cursor"] = cursor
        page = _call(client.data_sources.query, **kwargs)
        for row in page.get("results", []):
            props = row.get("properties", {})
            keys.add_row(
                title=_plain(props.get("Opportunity")),
                organisation=_plain(props.get("Organisation")),
                link=(props.get("Official Link") or {}).get("url"),
            )
        if not page.get("has_more"):
            return keys
        cursor = page.get("next_cursor")


def tracker_type(label: str | None) -> str:
    key = " ".join((label or "").lower().replace("_", " ").split())
    return config.TYPE_MAP.get(key, config.DEFAULT_TYPE)


def notes_text(opp: Opportunity) -> str:
    notes = f"Found: {opp.date_found.isoformat()}"
    if opp.source_message:
        excerpt = " ".join(opp.source_message.split())
        if len(excerpt) > config.NOTES_EXCERPT_CHARS:
            excerpt = excerpt[: config.NOTES_EXCERPT_CHARS].rstrip() + "…"
        notes += f" | Message: {excerpt}"
    return notes


def _rich_text(text: str) -> dict:
    return {"rich_text": [{"text": {"content": text[:_TEXT_LIMIT]}}]}


def to_notion_properties(opp: Opportunity) -> dict:
    properties = {
        "Opportunity": {"title": [{"text": {"content": opp.title[:_TEXT_LIMIT]}}]},
        "Organisation": _rich_text(opp.organisation),
        "Type": {"select": {"name": tracker_type(opp.type)}},
        "Source": {"select": {"name": "WhatsApp"}},
        "Source group": _rich_text(opp.source_group),
        "Status": {"status": {"name": "Interested"}},
        "Notes": _rich_text(notes_text(opp)),
    }
    # Empty optional properties are omitted rather than sent as null.
    if opp.deadline:
        properties["Deadline"] = {"date": {"start": opp.deadline.isoformat()}}
    if opp.link:
        properties["Official Link"] = {"url": opp.link}
    if opp.eligibility:
        properties["Eligibility"] = _rich_text(opp.eligibility)
    return properties


def add_opportunity(opp: Opportunity, client: Client | None = None) -> str:  # returns page URL
    client = client or get_client()
    page = _call(
        client.pages.create,
        parent={"type": "data_source_id", "data_source_id": data_source_id()},
        properties=to_notion_properties(opp),
    )
    return page.get("url", "")
