from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from beeper_desktop_api import APIError, AuthenticationError, PermissionDeniedError

from society_tracker import config, notion_sync, runlog
from society_tracker.dedupe import dedupe
from society_tracker.extract import extract_batches
from society_tracker.models import Opportunity
from society_tracker.prefilter import prefilter
from society_tracker.readers import ExportReader, MessageReader, beeper_reader
from society_tracker.state import load_tracker, save_tracker
from society_tracker.validate import validate

EXIT_OK, EXIT_CONFIG, EXIT_PARTIAL = 0, 1, 2
log = logging.getLogger("society_tracker")


@dataclass
class RunReport:
    """What a run found, for callers that send alerts."""

    opportunities: list[Opportunity] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _table(rows: list[list[str]], headers: list[str], max_width: int = 44) -> str:
    def clip(cell: str) -> str:
        return cell if len(cell) <= max_width else cell[: max_width - 1] + "…"

    cells = [[clip(c) for c in row] for row in [headers, *rows]]
    widths = [max(len(row[i]) for row in cells) for i in range(len(headers))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in cells]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def _opp_rows(opps: list[Opportunity]) -> list[list[str]]:
    return [
        [
            o.title,
            o.organisation,
            notion_sync.tracker_type(o.type),
            o.deadline.isoformat() if o.deadline else "-",
            o.link or "-",
            o.source_group,
        ]
        for o in opps
    ]


_HEADERS = ["Title", "Organisation", "Type", "Deadline", "Link", "Group"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Add WhatsApp opportunities to the Notion tracker.")
    parser.add_argument("--source", choices=("export", "beeper"), default="export")
    parser.add_argument("chats", nargs="?", type=Path, help="folder of WhatsApp export .txt files")
    listing = parser.add_mutually_exclusive_group()
    listing.add_argument("--list-accounts", action="store_true", help="show WhatsApp account IDs and status")
    listing.add_argument("--list-groups", action="store_true", help="show group IDs and titles on the selected account")
    parser.add_argument("--dry-run", action="store_true", help="show what would be added; write nothing to Notion or state.json")
    parser.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="process messages from this date, ignoring state.json")
    parser.add_argument("--group", metavar="NAME", help="only process this group (name or allowed Beeper ID)")
    parser.add_argument("--verbose", action="store_true", help="show more detail")
    args = parser.parse_args(argv)
    if args.source == "export" and (not args.chats or args.list_groups or args.list_accounts):
        parser.error("export requires a chats folder; listings require --source beeper")
    if args.source == "beeper" and (args.chats or args.since):
        parser.error("the chats folder and --since are export-only")
    return args


def run(
    args: argparse.Namespace,
    state_path: Path = config.STATE_PATH,
    log_path: Path = config.LOG_PATH,
    report: RunReport | None = None,
) -> int:
    report = report or RunReport()
    mode = "dry-run" if args.dry_run else "write"
    counts = dict.fromkeys(runlog.COLUMNS, 0)
    counts.update(run_at=datetime.now().isoformat(timespec="seconds"), mode=mode)

    def finish(code: int) -> int:
        if not listing:
            runlog.append_run(log_path, counts)
        return code

    def config_error(exc: Exception) -> int:
        print(f"Configuration error: {exc}", file=sys.stderr)
        report.errors.append(str(exc))
        counts["errors"] += 1
        return finish(EXIT_CONFIG)

    def partial(message: str) -> int:
        print(message, file=sys.stderr)
        report.errors.append(message)
        counts["errors"] += 1
        return finish(EXIT_PARTIAL)

    listing = args.list_accounts or args.list_groups
    reader: MessageReader
    try:
        if not listing:
            config.check_env()
            try:
                state = load_tracker(state_path)
            except (OSError, ValueError, TypeError):
                return partial("Cannot read state.json. Check or restore the file before retrying.")
        if args.source == "beeper":
            with beeper_reader.local_client() as client:
                if args.list_accounts:
                    for account, status in beeper_reader.accounts(client).items():
                        print(account, status)
                    return EXIT_OK
                account, groups = config.beeper_settings(listing=listing)
                reader = beeper_reader.BeeperReader(client, account, groups, args.group)
                if args.list_groups:
                    for cid, title in reader.groups().items():
                        print(cid, title)
                    return EXIT_OK
                result = reader.read_new(state)
        else:
            reader = ExportReader(args.chats, args.group, args.since)
            result = reader.read_new(state)
    except (config.ConfigError, FileNotFoundError) as exc:
        return config_error(exc)
    except (AuthenticationError, PermissionDeniedError):
        return config_error(config.ConfigError("Check BEEPER_TOKEN and Beeper Desktop API access."))
    except beeper_reader.BeeperError as exc:
        return partial(str(exc))
    except (APIError, ValueError, TypeError, AttributeError):
        if args.source != "beeper":
            raise
        return partial("Beeper read failed. Check Desktop, sync and saved cursors. State unchanged.")

    new_msgs, unparseable = result.messages, result.unparseable
    counts["groups"] = result.groups
    counts["messages_read"] = result.messages_read
    counts["new_messages"] = len(new_msgs)

    # Prefilter -> extract -> validate
    candidates = prefilter(new_msgs)
    counts["candidates"] = len(candidates)
    print(f"[{mode}] {result.groups} group(s), {result.messages_read} messages read, {len(new_msgs)} new, {len(candidates)} candidates")
    if result.initializing:
        print(f"{result.initializing} new group(s): tracking starts at the first successful non-dry run; history excluded.")

    def commit_progress(failed_groups: set[str]) -> bool:
        proposed = reader.next_state(failed_groups)
        if proposed != state:
            try:
                save_tracker(state_path, proposed)
            except OSError:
                return False
        return True

    if args.source == "beeper" and not candidates:
        if not args.dry_run and not commit_progress(set()):
            return partial("Cannot save state.json; check permissions and retry.")
        print("No candidates; skipped OpenAI and Notion.")
        return finish(EXIT_OK)

    try:
        extraction = extract_batches(candidates)
    except config.ConfigError as exc:
        return config_error(exc)
    counts["extracted"] = len(extraction.opportunities)
    counts["errors"] += extraction.failed_batches

    deadline_notes: list[str] = []
    valid, dropped = validate(extraction.opportunities, deadline_notes)
    counts["dropped_invalid"] = len(dropped)

    # Load Notion keys -> dedupe
    try:
        existing = notion_sync.load_existing_keys()
    except notion_sync.NotionAccessError as exc:
        return config_error(exc)
    except Exception as exc:
        return partial(f"Could not read the Notion tracker ({type(exc).__name__}). Nothing was written.")
    new_opps, duplicates = dedupe(valid, existing)
    counts["duplicates"] = len(duplicates)

    # Report
    if dropped:
        print(f"\nDropped as invalid ({len(dropped)}):")
        print(_table([[o.title or "-", o.organisation or "-", reason] for o, reason in dropped], ["Title", "Organisation", "Reason"]))
    if duplicates:
        print(f"\nSkipped as duplicates ({len(duplicates)}):")
        print(_table([[o.title, o.organisation, o.source_group] for o in duplicates], ["Title", "Organisation", "Group"]))
    for note in deadline_notes:
        print(f"Note: {note}")
    print(f"\n{'Would add' if args.dry_run else 'Adding'} {len(new_opps)} row(s):")
    if new_opps:
        print(_table(_opp_rows(new_opps), _HEADERS))

    # Write
    write_failed = False
    if args.dry_run:
        report.opportunities.extend(new_opps)
    else:
        for opp in new_opps:
            try:
                url = notion_sync.add_opportunity(opp)
            except notion_sync.NotionAccessError as exc:
                return config_error(exc)
            except Exception as exc:
                write_failed = True
                counts["errors"] += 1
                log.error("Could not add row to Notion (%s)", type(exc).__name__)
                continue
            counts["added"] += 1
            report.opportunities.append(opp)
            if args.verbose:
                print(f"  added: {opp.title} -> {url}")
        # State only moves after a fully successful write; failed batches hold their groups back.
        if write_failed:
            print("Some rows could not be written; state.json was not updated (the next run retries, dedupe prevents doubles).")
        elif not commit_progress(extraction.failed_groups):
            return partial("Cannot save state.json; check permissions and retry.")

    if unparseable:
        print(f"Skipped {unparseable} unparseable line(s) in the exports.")
    if extraction.failed_batches:
        held = ", ".join(sorted(extraction.failed_groups))
        print(f"{extraction.failed_batches} extraction batch(es) failed; these groups will be retried next run: {held}")
    print(
        f"\nDone ({mode}): extracted {counts['extracted']}, invalid {counts['dropped_invalid']}, "
        f"duplicates {counts['duplicates']}, added {counts['added']}, errors {counts['errors']}"
    )
    return finish(EXIT_PARTIAL if counts["errors"] else EXIT_OK)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # Windows uses a legacy encoding for redirected output, which cannot print emoji.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s: %(message)s")
    if not args.verbose or args.source == "beeper":
        logging.getLogger("httpx").setLevel(logging.WARNING)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
