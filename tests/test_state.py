import csv
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest

import main
from society_tracker import extract, notion_sync
from society_tracker.dedupe import ExistingKeys
from society_tracker.state import advance, filter_new, load_state, save_state

FIXTURES = Path(__file__).parent.parent / "fixtures"


def test_missing_state_file_means_everything_is_new(tmp_path, make_msg):
    state = load_state(tmp_path / "state.json")
    assert state == {}
    msgs = [make_msg("a"), make_msg("b")]
    assert filter_new(msgs, state) == msgs


def test_only_newer_messages_kept_per_group(make_msg):
    state = {"Group A": datetime(2026, 12, 9, 21, 5)}
    older = make_msg("old", group="Group A", ts=datetime(2026, 12, 9, 21, 4))
    same = make_msg("same", group="Group A", ts=datetime(2026, 12, 9, 21, 5))
    newer = make_msg("new", group="Group A", ts=datetime(2026, 12, 9, 21, 6))
    other_group = make_msg("other", group="Group B", ts=datetime(2026, 12, 1, 8, 0))
    assert filter_new([older, same, newer, other_group], state) == [newer, other_group]


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "state.json"
    save_state(path, {"LSE FinTech Society": datetime(2026, 12, 9, 21, 5)})
    assert json.loads(path.read_text()) == {"groups": {"LSE FinTech Society": "2026-12-09T21:05:00"}}
    assert load_state(path) == {"LSE FinTech Society": datetime(2026, 12, 9, 21, 5)}


def test_advance_moves_forward_only_and_skips_failed_groups(make_msg):
    state = {"Group A": datetime(2026, 12, 9, 12, 0), "Group B": datetime(2026, 12, 9, 12, 0)}
    msgs = [
        make_msg("x", group="Group A", ts=datetime(2026, 12, 9, 18, 0)),
        make_msg("x", group="Group A", ts=datetime(2026, 12, 8, 18, 0)),
        make_msg("x", group="Group B", ts=datetime(2026, 12, 9, 19, 0)),
        make_msg("x", group="Group C", ts=datetime(2026, 12, 9, 20, 0)),
    ]
    new = advance(state, msgs, skip_groups={"Group B"})
    assert new == {
        "Group A": datetime(2026, 12, 9, 18, 0),
        "Group B": datetime(2026, 12, 9, 12, 0),
        "Group C": datetime(2026, 12, 9, 20, 0),
    }
    assert state["Group A"] == datetime(2026, 12, 9, 12, 0)


@pytest.fixture
def pipeline(tmp_path, monkeypatch, make_opp):
    """Run main.run on a copy of the fixtures with the LLM and Notion replaced by fakes."""
    chats = tmp_path / "chats"
    shutil.copytree(FIXTURES, chats)
    added, seen_batches = [], []

    def fake_extract_batches(msgs, *args, **kwargs):
        seen_batches.append(list(msgs))
        opps = [make_opp(source_group=msgs[0].group)] if msgs else []
        return extract.ExtractResult(opportunities=opps)

    monkeypatch.setattr(main, "extract_batches", fake_extract_batches)
    monkeypatch.setattr(notion_sync, "load_existing_keys", lambda: ExistingKeys())
    monkeypatch.setattr(notion_sync, "add_opportunity", lambda opp: added.append(opp) or "https://notion.example/page")

    def run(*flags):
        args = main.parse_args([str(chats), *flags])
        return main.run(args, state_path=tmp_path / "state.json", log_path=tmp_path / "log.csv")

    run.added, run.batches, run.tmp = added, seen_batches, tmp_path
    return run


def test_dry_run_does_not_change_state_or_write(pipeline):
    assert pipeline("--dry-run") == 0
    assert not (pipeline.tmp / "state.json").exists()
    assert pipeline.added == []
    rows = list(csv.DictReader((pipeline.tmp / "log.csv").open()))
    assert rows[0]["mode"] == "dry-run" and rows[0]["added"] == "0" and rows[0]["messages_read"] == "15"

    save_state(pipeline.tmp / "state.json", {"android_sample": datetime(2026, 12, 8, 12, 0)})
    before = (pipeline.tmp / "state.json").read_text()
    assert pipeline("--dry-run") == 0
    assert (pipeline.tmp / "state.json").read_text() == before


def test_write_run_saves_state_and_second_run_processes_nothing(pipeline):
    assert pipeline() == 0
    assert len(pipeline.added) == 1
    assert load_state(pipeline.tmp / "state.json") == {
        "android_sample": datetime(2026, 12, 9, 21, 10),
        "iphone_sample": datetime(2026, 12, 9, 20, 5, 12),
    }
    assert pipeline() == 0
    assert pipeline.batches[-1] == []
    assert len(pipeline.added) == 1
    rows = list(csv.DictReader((pipeline.tmp / "log.csv").open()))
    assert [r["new_messages"] for r in rows] == ["15", "0"]
    assert [r["added"] for r in rows] == ["1", "0"]


def test_explicit_export_preserves_beeper_state(pipeline, monkeypatch):
    monkeypatch.delenv("BEEPER_TOKEN", raising=False)
    path = pipeline.tmp / "state.json"
    beeper = {"second": {"chat": {"cursor": "old"}}}
    path.write_text(json.dumps({"groups": {}, "beeper": beeper}))
    assert pipeline("--source", "export") == 0
    assert json.loads(path.read_text())["beeper"] == beeper
    assert pipeline() == 0 and not pipeline.batches[-1]


@pytest.mark.parametrize("flags", [[], ["--source", "beeper", "chats/"],
                                    ["--source", "beeper", "--since", "2026-01-01"]])
def test_invalid_source_options(flags):
    with pytest.raises(SystemExit):
        main.parse_args(flags)


def test_since_overrides_state_and_group_filters(pipeline):
    assert pipeline() == 0
    assert pipeline("--dry-run", "--since", "2026-12-09", "--group", "iphone_sample") == 0
    batch = pipeline.batches[-1]
    assert {m.group for m in batch} == {"iphone_sample"}
    assert all(m.ts >= datetime(2026, 12, 9) for m in batch) and len(batch) == 2


def test_failed_notion_write_does_not_advance_state(pipeline, monkeypatch):
    def boom(opp):
        raise RuntimeError("notion is down")

    monkeypatch.setattr(notion_sync, "add_opportunity", boom)
    assert pipeline() == 2
    assert not (pipeline.tmp / "state.json").exists()


def test_failed_extraction_batch_holds_back_its_groups(pipeline, monkeypatch):
    monkeypatch.setattr(
        main,
        "extract_batches",
        lambda msgs, *a, **k: extract.ExtractResult(failed_groups={"android_sample"}, failed_batches=1),
    )
    assert pipeline() == 2
    assert load_state(pipeline.tmp / "state.json") == {"iphone_sample": datetime(2026, 12, 9, 20, 5, 12)}


def test_missing_environment_variable_exits_with_1_and_is_logged(pipeline, monkeypatch, capsys):
    monkeypatch.delenv("NOTION_TOKEN")
    assert pipeline("--dry-run") == 1
    assert "NOTION_TOKEN" in capsys.readouterr().err
    (row,) = csv.DictReader((pipeline.tmp / "log.csv").open())
    assert row["mode"] == "dry-run" and row["errors"] == "1" and row["messages_read"] == "0"


def test_notion_access_error_is_logged(pipeline, monkeypatch):
    def denied():
        raise notion_sync.NotionAccessError("Notion returned 404.")

    monkeypatch.setattr(notion_sync, "load_existing_keys", denied)
    assert pipeline("--dry-run") == 1
    (row,) = csv.DictReader((pipeline.tmp / "log.csv").open())
    assert row["errors"] == "1" and row["messages_read"] == "15" and row["candidates"] == "7"


def test_report_lists_previews_added_rows_and_errors(pipeline, monkeypatch):
    def report(*flags):
        result = main.RunReport()
        args = main.parse_args([str(pipeline.tmp / "chats"), *flags])
        main.run(args, state_path=pipeline.tmp / "state.json", log_path=pipeline.tmp / "log.csv", report=result)
        return result

    assert len(report("--dry-run").opportunities) == 1
    assert len(report().opportunities) == 1
    monkeypatch.delenv("NOTION_TOKEN")
    assert "NOTION_TOKEN" in report().errors[0]
