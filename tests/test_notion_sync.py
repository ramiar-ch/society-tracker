from unittest.mock import MagicMock

import httpx
import pytest
from notion_client.errors import APIResponseError

from society_tracker import notion_sync


def api_error(status, code):
    return APIResponseError(code, status, "error", httpx.Headers(), "")


def row(title, organisation="", link=None):
    return {
        "properties": {
            "Opportunity": {"type": "title", "title": [{"plain_text": title}]},
            "Organisation": {"type": "rich_text", "rich_text": [{"plain_text": organisation}] if organisation else []},
            "Official Link": {"type": "url", "url": link},
        }
    }


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(notion_sync.time, "sleep", lambda seconds: None)


def test_properties_match_the_tracker_exactly(make_opp):
    assert notion_sync.to_notion_properties(make_opp()) == {
        "Opportunity": {"title": [{"text": {"content": "Spring Insight Week"}}]},
        "Organisation": {"rich_text": [{"text": {"content": "Example Bank"}}]},
        "Deadline": {"date": {"start": "2027-01-15"}},
        "Official Link": {"url": "https://example.com/apply"},
        "Eligibility": {"rich_text": [{"text": {"content": "UK first-year undergraduates"}}]},
        "Type": {"select": {"name": "Spring week"}},
        "Source": {"select": {"name": "WhatsApp"}},
        "Source group": {"rich_text": [{"text": {"content": "Example Society"}}]},
        "Status": {"status": {"name": "Interested"}},
        "Notes": {"rich_text": [{"text": {"content": "Found: 2026-12-09 | Message: Example Bank Spring Insight Week is open, apply by 15 Jan"}}]},
    }


def test_empty_optional_properties_are_omitted(make_opp):
    props = notion_sync.to_notion_properties(make_opp(deadline=None, link=None, eligibility=None, source_message=None))
    assert not {"Deadline", "Official Link", "Eligibility", "Next Action"} & props.keys()
    assert props["Notes"]["rich_text"][0]["text"]["content"] == "Found: 2026-12-09"


def test_notes_excerpt_is_capped(make_opp):
    notes = notion_sync.notes_text(make_opp(source_message="word " * 200))
    assert len(notes) < 330 and notes.endswith("…")


@pytest.mark.parametrize(
    ("label", "option"),
    [
        ("internship", "Internship"),
        ("spring_week", "Spring week"),
        ("insight_day", "Spring week"),
        ("Insight Day", "Spring week"),
        ("hackathon", "Hackathon"),
        ("competition", "Competition"),
        ("case competition", "Competition"),
        ("challenge", "Competition"),
        ("fellowship", "Fellowship"),
        ("event", "Event"),
        ("networking event", "Event"),
        ("incubator", "Incubator"),
        ("accelerator", "Incubator"),
        ("ambassador", "Ambassador"),
        ("ambassador programme", "Ambassador"),
        ("scholarship", "Other"),
        ("insight programme", "Other"),
        ("other", "Other"),
        ("something new", "Other"),
        (None, "Other"),
    ],
)
def test_type_mapping(label, option):
    assert notion_sync.tracker_type(label) == option


def test_add_opportunity_uses_the_data_source_parent(make_opp):
    client = MagicMock()
    client.pages.create.return_value = {"url": "https://notion.example/page"}
    assert notion_sync.add_opportunity(make_opp(), client) == "https://notion.example/page"
    kwargs = client.pages.create.call_args.kwargs
    assert kwargs["parent"] == {"type": "data_source_id", "data_source_id": "test-data-source-id"}
    assert kwargs["properties"]["Source"] == {"select": {"name": "WhatsApp"}}


def test_collection_prefix_on_the_id_is_accepted(monkeypatch):
    monkeypatch.setenv("NOTION_OPPORTUNITIES_DB_ID", "collection://abc-123")
    assert notion_sync.data_source_id() == "abc-123"


def test_load_existing_keys_paginates(make_opp):
    client = MagicMock()
    client.data_sources.query.side_effect = [
        {"results": [row("Spring Insight Week", "Example Bank", "https://example.com/apply/")], "has_more": True, "next_cursor": "c2"},
        {"results": [row("Example Labs AI Hackathon")], "has_more": False, "next_cursor": None},
    ]
    keys = notion_sync.load_existing_keys(client)
    assert client.data_sources.query.call_count == 2
    assert client.data_sources.query.call_args.kwargs["start_cursor"] == "c2"
    assert keys.links == {"example.com/apply"}
    assert keys.names == {"example bank spring insight week"}
    assert keys.legacy_titles == [frozenset({"example", "labs", "ai", "hackathon"})]
    assert keys.contains(make_opp(link=None))


def test_rate_limits_and_server_errors_are_retried(make_opp):
    client = MagicMock()
    client.pages.create.side_effect = [api_error(429, "rate_limited"), api_error(503, "service_unavailable"), {"url": "u"}]
    assert notion_sync.add_opportunity(make_opp(), client) == "u"
    assert client.pages.create.call_count == 3


def test_persistent_server_error_is_raised(make_opp):
    client = MagicMock()
    client.pages.create.side_effect = api_error(500, "internal_server_error")
    with pytest.raises(APIResponseError):
        notion_sync.add_opportunity(make_opp(), client)
    assert client.pages.create.call_count == 3


def test_notion_warnings_are_printed_once(monkeypatch, capsys):
    import logging

    monkeypatch.setattr(notion_sync, "_client", None)
    notion_logger = logging.getLogger("notion_client")
    monkeypatch.setattr(notion_logger, "handlers", [])
    root = logging.getLogger()
    handler = logging.StreamHandler()
    root.addHandler(handler)
    try:
        notion_sync.get_client().logger.warning("request fail: test")
    finally:
        root.removeHandler(handler)
        monkeypatch.setattr(notion_sync, "_client", None)
    assert capsys.readouterr().err.count("request fail: test") == 1


@pytest.mark.parametrize(("status", "code"), [(401, "unauthorized"), (403, "restricted_resource"), (404, "object_not_found")])
def test_access_errors_stop_with_a_clear_message(status, code):
    client = MagicMock()
    client.data_sources.query.side_effect = api_error(status, code)
    with pytest.raises(notion_sync.NotionAccessError) as exc:
        notion_sync.load_existing_keys(client)
    assert client.data_sources.query.call_count == 1
    assert "connected to the Opportunities tracker" in str(exc.value)
    assert "test-notion-token" not in str(exc.value)
