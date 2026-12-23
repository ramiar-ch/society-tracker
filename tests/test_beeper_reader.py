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
    return dict(dict(id=mid, timestamp="2026-12-01T20:00:00Z", accountID="second", chatID="a",
                     senderName="private sender", type="TEXT",
                     text="Apply for this internship at Example Bank by 10 January."), **fields)


def page(*items, newest="start", older=None):
    return dict(items=list(items), newestCursor=newest, oldestCursor=older, hasMore=bool(older))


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
    run.pages = [page(msg("history"))]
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
    assert checkpoints() == {"a": {"cursor": "start"}}
    assert not run.batches and not run.writes
    assert {r.url.path for r in run.requests} == {"/v1/accounts", "/v1/chats", "/v1/chats/a/messages"}


def test_forward_pages_and_rename(run, capsys):
    assert run() == 0
    run.chats[None] = page(chat("a", "Renamed"))
    pages = [page(msg("1"), msg("2", isDeleted=True), msg("3", type="REACTION"),
                  newest="next", older="previous"),
             page(msg("1"), msg("4"), msg("5", isHidden=True), msg("6", type="NOTICE"), newest="end")]
    run.pages = pages * 2 + [page()]
    assert run("--dry-run") == 0
    assert checkpoints()["a"]["cursor"] == "start"
    assert run() == 0
    assert [r.url.params["cursor"] for r in run.requests[-2:]] == ["start", "next"]
    assert all(r.url.params["direction"] == "after" for r in run.requests[-2:])
    assert checkpoints()["a"]["cursor"] == "end"
    assert run() == 0
    assert [len(batch) for batch in run.batches] == [2, 2]
    assert all(m.group == "Renamed" and m.sender == "" for m in run.batches[0])
    assert "private" not in capsys.readouterr().out + Path("log.csv").read_text() + Path("state.json").read_text()


def test_empty_activation_reads_back_to_cutoff(run):
    run.pages = [page(newest=None)]
    assert run() == 0
    assert "activated" in checkpoints()["a"]
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    run.pages = [page(msg("new", timestamp=future), newest="head", older="older"),
                 page(msg("before", timestamp="2000-01-01T00:00:00Z"), newest="past")]
    assert run() == 0
    assert len(run.batches[0]) == 1
    assert checkpoints()["a"] == {"cursor": "head"}


@pytest.mark.parametrize("groups", ["[]", "[Society]", "[missing]", "[direct]", "[private]", "[a, missing]"])
def test_invalid_selections_fail_before_messages(run, groups):
    run.chats[None] = page(chat("a", "Society"), chat("b", "Society"),
                           chat("private", "Other", "main"), chat("direct", "DM", kind="single"))
    Path("config.yaml").write_text(f"account_id: second\ngroups: {groups}\n")
    assert run() == 1
    assert not any(r.url.path.endswith("messages") for r in run.requests)


@pytest.mark.parametrize("failure", ["down", 400, 401, page(msg("x"), newest="start", older="again"),
                                     page(msg("x"), newest=None), page(msg("x", accountID="main"))])
def test_failed_read_preserves_state(run, failure, capsys):
    assert run() == 0
    run.pages = [failure]
    assert run() == (1 if failure == 401 else 2)
    assert not run.batches
    assert checkpoints()["a"] == {"cursor": "start"}
    assert "private" not in capsys.readouterr().err


def test_failed_groups_and_retry(run, monkeypatch, make_opp):
    Path("config.yaml").write_text("account_id: second\ngroups: [Society, b]\n")
    run.chats[None] = page(chat("a", "Society"), chat("b", "Other"), chat("c", "Unlisted"))
    assert run("--group", "c") == 1
    run.pages.append(page(msg("b1", chatID="b")))
    assert run() == 0
    run.pages = [page(msg("2"), newest="a2"), page(msg("b2", chatID="b"), newest="b2")]
    monkeypatch.setattr(main, "extract_batches", lambda _: ExtractResult(failed_groups={"Society"}, failed_batches=1))
    assert run() == 2
    assert checkpoints() == {"a": {"cursor": "start"}, "b": {"cursor": "b2"}}
    run.pages = [page(msg("2"), newest="a2")] * 2
    monkeypatch.setattr(main, "extract_batches", lambda _: ExtractResult(opportunities=[make_opp()]))
    with monkeypatch.context() as mp:
        mp.setattr(main.notion_sync, "add_opportunity", lambda _: 1 / 0)
        assert run("--group", "a") == 2
        assert checkpoints()["a"]["cursor"] == "start"
    assert run("--group", "a") == 0
    assert len(run.writes) == 1
    assert checkpoints() == {"a": {"cursor": "a2"}, "b": {"cursor": "b2"}}


def test_malformed_checkpoint_never_reactivates(run):
    Path("state.json").write_text('{"groups": {}, "beeper": {"second": {"a": {}}}}')
    assert run() == 2
    assert checkpoints()["a"] == {}


def test_failed_later_page_does_not_commit_or_extract(run):
    assert run() == 0
    run.pages = [page(msg("1"), newest="intermediate", older="previous"), "down"]
    assert run() == 2
    assert not run.batches
    assert checkpoints()["a"] == {"cursor": "start"}


def test_missing_token_does_not_fall_back_to_sdk_env(monkeypatch):
    monkeypatch.delenv("BEEPER_TOKEN", raising=False)
    monkeypatch.setenv("BEEPER_ACCESS_TOKEN", "unused")
    with pytest.raises(main.config.ConfigError, match="BEEPER_TOKEN"):
        beeper_reader.local_client()
