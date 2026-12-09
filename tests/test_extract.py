import json
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import openai
import pytest

from society_tracker import extract


def response(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def opportunities_json(*items):
    return json.dumps({"opportunities": list(items)})


ITEM = {
    "title": "Spring Insight Week",
    "organisation": "Example Bank",
    "type": "spring_week",
    "deadline": "2027-01-15",
    "link": "https://example.com/apply",
    "eligibility": "UK first-year undergraduates",
    "source_group": "Group A",
    "source_message": "Example Bank Spring Insight Week is open",
    "restricted_to": "UK",
    "message_index": 1,
}


def fake_client(*results):
    client = MagicMock()
    client.chat.completions.create.side_effect = list(results)
    return client


def rate_limit_error():
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    return openai.RateLimitError("rate limited", response=httpx.Response(429, request=request), body=None)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(extract.time, "sleep", lambda seconds: None)


@pytest.fixture
def msgs(make_msg):
    return [
        make_msg("hello there", group="Group A", ts=datetime(2026, 12, 8, 9, 0), sender="Student Secret"),
        make_msg("Example Bank Spring Insight Week is open", group="Group A", ts=datetime(2026, 12, 9, 10, 30), sender="Student Secret"),
        make_msg("Example Labs hackathon", group="Group B", ts=datetime(2026, 12, 9, 11, 0), sender="Student Secret"),
    ]


def test_extracts_opportunities(msgs):
    client = fake_client(response(opportunities_json(ITEM)))
    result = extract.extract_batches(msgs, today=date(2026, 12, 9), client=client)
    assert result.failed_batches == 0
    (opp,) = result.opportunities
    assert opp.title == "Spring Insight Week" and opp.organisation == "Example Bank"
    assert opp.deadline == date(2027, 1, 15)
    assert opp.source_group == "Group A"
    assert opp.date_found == date(2026, 12, 9)
    assert opp.message_date == date(2026, 12, 9)
    assert opp.restricted_to == "UK"


def test_request_uses_json_mode_and_never_sends_the_sender(msgs):
    client = fake_client(response(opportunities_json()))
    extract.extract_batches(msgs, today=date(2026, 12, 9), client=client)
    kwargs = client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "gpt-4o-mini"
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"] == {"type": "json_object"}
    system, user = kwargs["messages"]
    assert "Today is 2026-12-09" in system["content"]
    assert "Student Secret" not in system["content"] + user["content"]
    sent = json.loads(user["content"])["messages"]
    assert sent[1] == {"index": 1, "timestamp": "2026-12-09T10:30", "group": "Group A", "text": "Example Bank Spring Insight Week is open"}


def test_batches_of_the_requested_size(make_msg):
    msgs = [make_msg(f"message {i}") for i in range(5)]
    client = fake_client(*[response(opportunities_json())] * 3)
    extract.extract_batches(msgs, batch_size=2, today=date(2026, 12, 9), client=client)
    assert client.chat.completions.create.call_count == 3


def test_no_messages_means_no_api_call():
    client = fake_client()
    assert extract.extract_batches([], client=client).opportunities == []
    client.chat.completions.create.assert_not_called()


def test_null_and_bad_values_become_none(msgs):
    item = {**ITEM, "deadline": "soon", "link": None, "eligibility": "null", "source_message": ""}
    client = fake_client(response(opportunities_json(item)))
    (opp,) = extract.extract_batches(msgs, today=date(2026, 12, 9), client=client).opportunities
    assert opp.deadline is None and opp.link is None and opp.eligibility is None and opp.source_message is None


def test_group_comes_from_the_messages_not_the_model(msgs):
    invented = {**ITEM, "source_group": "Made Up Group", "message_index": 2}
    no_index = {**ITEM, "source_group": "Group B", "message_index": None}
    unknown = {**ITEM, "source_group": "Made Up Group", "message_index": 99}
    client = fake_client(response(opportunities_json(invented, no_index, unknown)))
    opps = extract.extract_batches(msgs, today=date(2026, 12, 9), client=client).opportunities
    assert [o.source_group for o in opps] == ["Group B", "Group B"]
    assert opps[1].message_date is None


def test_invalid_json_is_retried_once(msgs):
    client = fake_client(response("not json"), response(opportunities_json(ITEM)))
    result = extract.extract_batches(msgs, today=date(2026, 12, 9), client=client)
    assert len(result.opportunities) == 1 and result.failed_batches == 0


def test_invalid_json_twice_skips_the_batch_and_continues(msgs):
    client = fake_client(response("not json"), response('{"wrong": []}'), response(opportunities_json(ITEM)))
    result = extract.extract_batches(msgs, batch_size=2, today=date(2026, 12, 9), client=client)
    assert result.failed_batches == 1
    assert result.failed_groups == {"Group A"}
    assert len(result.opportunities) == 1


def test_rate_limit_is_retried_with_backoff(msgs):
    client = fake_client(rate_limit_error(), rate_limit_error(), response(opportunities_json(ITEM)))
    result = extract.extract_batches(msgs, today=date(2026, 12, 9), client=client)
    assert len(result.opportunities) == 1 and client.chat.completions.create.call_count == 3


def test_persistent_api_failure_marks_groups_as_failed(msgs):
    client = fake_client(rate_limit_error(), rate_limit_error(), rate_limit_error())
    result = extract.extract_batches(msgs, today=date(2026, 12, 9), client=client)
    assert result.opportunities == [] and result.failed_batches == 1
    assert result.failed_groups == {"Group A", "Group B"}
