import json
from datetime import date, datetime
from types import SimpleNamespace

import httpx
import pytest

import main
import scheduled
from society_tracker import alerts, beeper_app, config
from society_tracker.readers import beeper_reader

DAY, NIGHT = datetime(2026, 12, 28, 14), datetime(2026, 12, 28, 23)
MORNING = datetime(2026, 12, 29, 8)


@pytest.fixture
def grok(tmp_path, monkeypatch):
    """Run scheduled.run with a fake tracker run and a fake webhook."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GROK_WEBHOOK_URL", "https://grok.example/private-hook")
    monkeypatch.setenv("GROK_WEBHOOK_HEADER", "Authorization: Bearer fake-key")
    box = SimpleNamespace(sent=[], status=200, opps=[], errors=[], modes=[])

    def post(url, headers, json, timeout):
        assert headers == {"Authorization": "Bearer fake-key"}
        if box.status is None:
            raise httpx.ConnectError(f"cannot reach {url}")
        if box.status == 200:
            box.sent.append(json)
        return httpx.Response(box.status)

    def fake_run(args, report):
        box.modes.append(args.dry_run)
        print("private table")
        report.opportunities.extend(box.opps)
        report.errors.extend(box.errors)
        return 2 if box.errors else 0

    monkeypatch.setattr(alerts.httpx, "post", post)
    monkeypatch.setattr(main, "run", fake_run)
    monkeypatch.setattr(config, "beeper_settings", lambda: ("second", ["a"]))
    monkeypatch.setattr(beeper_app, "ensure_ready", lambda account: None)
    return box


def test_preview_is_sent_once_without_private_fields(grok, make_opp, capsys):
    grok.opps = [make_opp(title="Spring Week 🎉", source_message="private text", source_group="Private Group")]
    assert scheduled.run(False, DAY) == scheduled.run(False, DAY) == 0
    (sent,) = grok.sent
    assert sent["preview"] and "Spring Week 🎉" in sent["message"] and "18 day(s) left" in sent["message"]
    assert "rivate" not in json.dumps(sent) + config.ALERTS_PATH.read_text(encoding="utf-8") + capsys.readouterr().out
    assert grok.modes == [True, True]


def test_live_rows_alert_even_after_a_preview(grok, make_opp):
    grok.opps = [make_opp()]
    scheduled.run(False, DAY)
    scheduled.run(True, DAY)
    assert [s["preview"] for s in grok.sent] == [True, False]
    assert "added to Notion" in grok.sent[1]["message"]
    assert grok.modes == [True, False]


def test_overnight_alerts_wait_for_morning(grok, make_opp):
    grok.opps = [make_opp()]
    assert scheduled.run(False, NIGHT) == 0
    assert not grok.sent
    grok.opps = []
    scheduled.run(False, MORNING)
    assert len(grok.sent) == 1


@pytest.mark.parametrize("hour, quiet", [(21, False), (22, True), (0, True), (7, True), (8, False)])
def test_quiet_hours(hour, quiet):
    assert alerts.is_quiet(datetime(2026, 12, 28, hour)) is quiet


@pytest.mark.parametrize("status", [None, 401, 500])
def test_failed_alert_is_retried_and_hides_the_url(grok, make_opp, status, caplog):
    grok.opps, grok.status = [make_opp()], status
    assert scheduled.run(True, DAY) == 2
    assert "private-hook" not in caplog.text and "fake-key" not in caplog.text
    grok.opps, grok.status = [], 200
    assert scheduled.run(True, DAY) == 0
    assert len(grok.sent) == 1


def test_failures_alert_once_then_daily_and_clear_on_success(grok):
    grok.errors = ["Beeper read failed."]
    for now in (DAY, DAY.replace(hour=17), DAY.replace(day=29)):
        assert scheduled.run(False, now) == 2
    assert [s["kind"] for s in grok.sent] == ["error", "error"]
    grok.errors = []
    scheduled.run(False, DAY.replace(day=29, hour=17))
    grok.errors = ["Beeper read failed."]
    scheduled.run(False, DAY.replace(day=29, hour=20))
    assert len(grok.sent) == 3


def test_failure_that_clears_overnight_is_not_sent(grok):
    grok.errors = ["Beeper read failed."]
    scheduled.run(False, NIGHT)
    grok.errors = []
    scheduled.run(False, MORNING)
    assert not grok.sent


def test_beeper_not_ready_and_crashes_are_reported(grok, monkeypatch):
    def not_ready(account):
        raise beeper_reader.BeeperError("Beeper did not connect")

    monkeypatch.setattr(beeper_app, "ensure_ready", not_ready)
    assert scheduled.run(False, DAY) == 1
    assert not grok.modes and "did not connect" in grok.sent[0]["message"]
    monkeypatch.setattr(beeper_app, "ensure_ready", lambda account: {}["private"])
    assert scheduled.run(False, DAY) == 2
    assert "KeyError" in grok.sent[1]["message"] and "private" not in grok.sent[1]["message"]


def test_overlapping_run_is_skipped(grok):
    with scheduled.single_run(config.LOCK_PATH) as first:
        assert first
        assert scheduled.run(False, DAY) == 0
        assert not grok.modes
    scheduled.run(False, DAY)
    assert grok.modes == [True]


def test_missing_webhook_keeps_the_alert(grok, make_opp, monkeypatch):
    grok.opps = [make_opp()]
    monkeypatch.delenv("GROK_WEBHOOK_URL")
    assert scheduled.run(False, DAY) == 2
    assert len(json.loads(config.ALERTS_PATH.read_text(encoding="utf-8"))["pending"]) == 1


@pytest.mark.parametrize("deadline, text", [(None, "no deadline given"), (date(2026, 12, 28), "closes today"),
                                            (date(2026, 12, 1), "deadline passed")])
def test_deadline_wording(grok, make_opp, deadline, text):
    grok.opps = [make_opp(deadline=deadline)]
    scheduled.run(False, DAY)
    assert text in grok.sent[0]["message"]


def test_beeper_is_started_once_and_given_time_to_sync(monkeypatch):
    request = httpx.Request("GET", "http://localhost")
    replies = [beeper_app.APIError("down", request, body=None)] * 2 + [{"second": "connecting"}, {"second": "connected"}]
    sleeps, launches = [], []

    def accounts(client):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setenv("BEEPER_TOKEN", "fake")
    monkeypatch.setattr(beeper_reader, "accounts", accounts)
    monkeypatch.setattr(beeper_app, "launch", lambda: launches.append(1))
    monkeypatch.setattr(beeper_app.time, "sleep", sleeps.append)
    beeper_app.ensure_ready("second")
    assert launches == [1] and sleeps == [5, 5, 5, 120]
    replies[:] = [{"second": "connected"}]
    beeper_app.ensure_ready("second")
    assert len(sleeps) == 4
    replies[:] = [{"second": "disconnected"}]
    with pytest.raises(beeper_reader.BeeperError):
        beeper_app.ensure_ready("second", timeout=0)
