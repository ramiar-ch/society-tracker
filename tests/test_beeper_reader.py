import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from beeper_desktop_api import BeeperDesktop

import main
from society_tracker.dedupe import ExistingKeys
from society_tracker.extract import ExtractResult
from society_tracker.readers import beeper_reader


def chat(cid, title, account="second", kind="group"):
    return dict(id=cid, accountID=account, type=kind, title=title, preview={"text": "private preview"})


def msg(mid, **fields):
    return dict(dict(id=mid, sortKey=mid, timestamp="2026-12-01T20:00:00Z", accountID="second", chatID="a",
                     senderName="private sender", type="TEXT",
                     text="Apply for this internship at Example Bank by 10 January."), **fields)


def page(*items, older=None, more=None):
    """Newest first, like Beeper. An unloaded chat is page(more=True): no items, no cursors, hasMore true."""
    return dict(items=list(items), newestCursor=items[0].get("sortKey") if items else None,
                oldestCursor=older, hasMore=bool(older) if more is None else more)


START = {"cursor": "start", "at": "2026-12-01T20:00:00+00:00"}


def checkpoints():
    return json.loads(Path("state.json").read_text())["beeper"]["second"]


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BEEPER_TOKEN", "fake-token")
    Path("config.yaml").write_text("account_id: second\ngroups: [a]\n")

    def respond(request):
        run.requests.append(request)
        path = request.url.path
        if path == "/v1/accounts":
            return httpx.Response(200, json=[dict(accountID="second", status="connected",
                                                   bridge={"type": "whatsapp"})])
        if path == "/v1/chats":
            return httpx.Response(200, json=run.chats[request.url.params.get("cursor")])
        payload = run.pages.pop(0)
        if payload == "down":
            raise httpx.ConnectError("private failure", request=request)
        if isinstance(payload, int):
            return httpx.Response(payload, json={"message": "private failure"})
        return httpx.Response(200, json=payload)

    def client():
        return BeeperDesktop(access_token="fake-token", max_retries=0,
                             http_client=httpx.Client(transport=httpx.MockTransport(respond)))

    def run(*args):
        return main.run(main.parse_args(["--source", "beeper", *args]))

    run.requests, run.batches, run.writes = [], [], []
    run.pages = [page(msg("start"))]
    run.chats = {None: page(chat("a", "Society"))}
    monkeypatch.setattr(beeper_reader, "local_client", client)
    monkeypatch.setattr(main, "extract_batches", lambda batch: run.batches.append(batch) or ExtractResult())
    monkeypatch.setattr(main.notion_sync, "load_existing_keys", lambda: ExistingKeys())
    monkeypatch.setattr(main.notion_sync, "add_opportunity", run.writes.append)
    yield run
    assert all(r.method == "GET" and r.url.host == "localhost" for r in run.requests)
    assert all(r.url.params["accountIDs"] == "second" for r in run.requests if r.url.path == "/v1/chats")


def test_discovery_and_activation(run, monkeypatch, capsys):
    run.chats = {None: page(chat("x", "Personal", "main"), chat("d", "Direct", kind="single"), older="p2"),
                 "p2": page(chat("a", "Society"))}
    monkeypatch.setattr(main.notion_sync, "load_existing_keys", lambda: pytest.fail("unexpected Notion read"))
    with monkeypatch.context() as mp:
        mp.delenv("OPENAI_API_KEY")
        assert run("--list-accounts") == run("--list-groups") == 0
        assert capsys.readouterr().out.splitlines() == ["second connected", "a Society"]
        assert not Path("log.csv").exists()
    run.pages *= 2
    assert run("--dry-run") == 0
    assert not Path("state.json").exists()
    assert "history excluded" in capsys.readouterr().out
    assert run() == 0
    assert checkpoints() == {"a": START}
    assert not run.batches and not run.writes
    assert {r.url.path for r in run.requests} == {"/v1/accounts", "/v1/chats", "/v1/chats/a/messages"}


def test_reads_back_to_checkpoint_and_rename(run, capsys):
    assert run() == 0
    run.chats[None] = page(chat("a", "Renamed"))
    pages = [page(msg("6", type="NOTICE"), msg("5", isHidden=True), msg("4"), older="4"),
             page(msg("4"), msg("3", type="REACTION"), msg("2", isDeleted=True),
                  msg("1", timestamp="2026-11-01T20:00:00Z"), msg("start"), msg("history"), older="history")]
    run.pages = pages * 2 + [page(msg("6"), msg("start"), older="start")]
    assert run("--dry-run") == 0
    assert checkpoints()["a"] == START
    assert run() == 0
    first, second = run.requests[-2:]
    assert "cursor" not in first.url.params
    assert (second.url.params["cursor"], second.url.params["direction"]) == ("4", "before")
    assert checkpoints()["a"]["cursor"] == "6"
    assert run() == 0
    assert [len(batch) for batch in run.batches] == [2, 2]
    assert not run.pages
    assert all(m.group == "Renamed" and m.sender == "" for m in run.batches[0])
    assert "private" not in capsys.readouterr().out + Path("log.csv").read_text() + Path("state.json").read_text()


@pytest.mark.parametrize("empty", [page(), page(more=True)])
def test_empty_activation_reads_back_to_cutoff(run, empty):
    run.pages = [empty] * 2
    assert run("--dry-run") == run() == 0
    assert "activated" in checkpoints()["a"]
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    run.pages = [page(msg("new", timestamp=future), older="new"),
                 page(msg("before", timestamp="2000-01-01T00:00:00Z"), older="before")]
    assert run() == 0
    assert not run.pages
    assert len(run.batches[0]) == 1
    assert checkpoints()["a"]["cursor"] == "new"


def test_activation_ignores_missing_older_cursor(run):
    run.pages = [page(msg("start"), more=True)]
    assert run() == 0
    assert checkpoints()["a"] == START


def test_empty_last_chat_page_ends_listing(run, capsys):
    run.chats = {None: page(chat("a", "Society"), older="p2"), "p2": page(more=True)}
    assert run("--list-groups") == 0
    assert capsys.readouterr().out == "a Society\n"


def test_vanished_checkpoint_falls_back_to_its_time(run):
    assert run() == 0
    run.pages = [page(msg("2", timestamp="2026-12-02T09:00:00Z"), msg("old", timestamp="2026-12-01T19:00:00Z"), older="old"),
                 page(msg("older", timestamp="2026-11-20T09:00:00Z"), older="older")]
    assert run() == 0
    assert not run.pages
    assert len(run.batches[0]) == 1
    assert checkpoints()["a"]["cursor"] == "2"


def test_checkpoint_saved_without_a_time_still_works(run):
    Path("state.json").write_text('{"groups": {}, "beeper": {"second": {"a": {"cursor": "start"}}}}')
    run.pages = [page(msg("1"), msg("start"), older="start")]
    assert run() == 0
    assert checkpoints()["a"] == {"cursor": "1", "at": START["at"]}


@pytest.mark.parametrize("groups", ["[]", "[Society]", "[missing]", "[direct]", "[private]", "[a, missing]"])
def test_invalid_selections_fail_before_messages(run, groups):
    run.chats[None] = page(chat("a", "Society"), chat("b", "Society"),
                           chat("private", "Other", "main"), chat("direct", "DM", kind="single"))
    Path("config.yaml").write_text(f"account_id: second\ngroups: {groups}\n")
    assert run() == 1
    assert not any(r.url.path.endswith("messages") for r in run.requests)


@pytest.mark.parametrize("failure", [["down"], [400], [401], [page(msg("x", accountID="main"))],
                                     [page(msg("x"), older="x"), page(msg("y"), older="x")],
                                     [page()], [page(more=True)], [page(msg("x"))],
                                     [page(msg("x"), older="x"), page(more=True)],
                                     [page(msg("x"), older="x"), "down"]])
def test_failed_read_preserves_state(run, failure, capsys):
    assert run() == 0
    run.pages = list(failure)
    assert run() == (1 if failure == [401] else 2)
    assert not run.batches and not run.pages
    assert checkpoints()["a"] == START
    assert "private" not in capsys.readouterr().err


def test_failed_groups_and_retry(run, monkeypatch, make_opp):
    Path("config.yaml").write_text("account_id: second\ngroups: [Society, b]\n")
    run.chats[None] = page(chat("a", "Society"), chat("b", "Other"), chat("c", "Unlisted"))
    assert run("--group", "c") == 1
    run.pages.append(page(msg("b1", chatID="b")))
    assert run() == 0
    run.pages = [page(msg("a2"), msg("start")), page(msg("b2", chatID="b"), msg("b1", chatID="b"))]
    monkeypatch.setattr(main, "extract_batches", lambda _: ExtractResult(failed_groups={"Society"}, failed_batches=1))
    assert run() == 2
    assert {k: v["cursor"] for k, v in checkpoints().items()} == {"a": "start", "b": "b2"}
    run.pages = [page(msg("a2"), msg("start"))] * 2
    monkeypatch.setattr(main, "extract_batches", lambda _: ExtractResult(opportunities=[make_opp()]))
    with monkeypatch.context() as mp:
        mp.setattr(main.notion_sync, "add_opportunity", lambda _: 1 / 0)
        assert run("--group", "a") == 2
        assert checkpoints()["a"]["cursor"] == "start"
    assert run("--group", "a") == 0
    assert len(run.writes) == 1
    assert {k: v["cursor"] for k, v in checkpoints().items()} == {"a": "a2", "b": "b2"}


def test_malformed_checkpoint_never_reactivates(run):
    Path("state.json").write_text('{"groups": {}, "beeper": {"second": {"a": {}}}}')
    assert run() == 2
    assert checkpoints()["a"] == {}


def test_missing_token_does_not_fall_back_to_sdk_env(monkeypatch):
    monkeypatch.delenv("BEEPER_TOKEN", raising=False)
    monkeypatch.setenv("BEEPER_ACCESS_TOKEN", "unused")
    with pytest.raises(main.config.ConfigError, match="BEEPER_TOKEN"):
        beeper_reader.local_client()
