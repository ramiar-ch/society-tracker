from datetime import date, datetime

import pytest

from society_tracker.models import Msg, Opportunity


@pytest.fixture(autouse=True)
def fake_env(monkeypatch):
    """Tests never use real credentials or the network."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.delenv("GROK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("GROK_WEBHOOK_HEADER", raising=False)
    monkeypatch.setenv("NOTION_TOKEN", "test-notion-token")
    monkeypatch.setenv("NOTION_OPPORTUNITIES_DB_ID", "test-data-source-id")


@pytest.fixture
def make_msg():
    def _make(text, group="Example Society", ts=datetime(2026, 12, 9, 21, 5), sender="Student A"):
        return Msg(group=group, ts=ts, sender=sender, text=text)

    return _make


@pytest.fixture
def make_opp():
    def _make(**overrides):
        fields = dict(
            title="Spring Insight Week",
            organisation="Example Bank",
            type="spring_week",
            deadline=date(2027, 1, 15),
            link="https://example.com/apply",
            eligibility="UK first-year undergraduates",
            source_group="Example Society",
            source_message="Example Bank Spring Insight Week is open, apply by 15 Jan",
            date_found=date(2026, 12, 9),
            restricted_to="UK",
            message_date=date(2026, 12, 9),
        )
        fields.update(overrides)
        return Opportunity(**fields)

    return _make
