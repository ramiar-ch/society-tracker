from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from society_tracker import config, notion_sync, runlog
from society_tracker.dedupe import dedupe
from society_tracker.extract import extract_batches
from society_tracker.models import Opportunity
from society_tracker.prefilter import prefilter
from society_tracker.readers.export_reader import read_exports
from society_tracker.state import advance, filter_new, load_state, save_state
from society_tracker.validate import validate

EXIT_OK, EXIT_CONFIG, EXIT_PARTIAL = 0, 1, 2
log = logging.getLogger("society_tracker")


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
    parser = argparse.ArgumentParser(description="Add opportunities from WhatsApp chat exports to the Notion tracker.")
    parser.add_argument("chats", type=Path, help="folder of WhatsApp export .txt files (one per group)")
    parser.add_argument("--dry-run", action="store_true", help="show what would be added; write nothing to Notion or state.json")
    parser.add_argument("--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="process messages from this date, ignoring state.json")
    parser.add_argument("--group", metavar="NAME", help="only process this group (export file name without .txt)")
    parser.add_argument("--verbose", action="store_true", help="show more detail")
    return parser.parse_args(argv)


def run(args: argparse.Namespace, state_path: Path = config.STATE_PATH, log_path: Path = config.LOG_PATH) -> int:
    mode = "dry-run" if args.dry_run else "write"
    counts = dict.fromkeys(runlog.COLUMNS, 0)
    counts.update(run_at=datetime.now().isoformat(timespec="seconds"), mode=mode)

    def finish(code: int) -> int:
        runlog.append_run(log_path, counts)
        return code

    try:
        config.check_env()
    except config.ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    # Parse
    try:
        msgs, unparseable = read_exports(args.chats)
    except FileNotFoundError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if args.group:
        msgs = [m for m in msgs if m.group == args.group]
    counts["groups"] = len({m.group for m in msgs})
    counts["messages_read"] = len(msgs)

    # Incremental filter
    state = load_state(state_path)
    if args.since:
        cutoff = datetime.combine(args.since, datetime.min.time()) - timedelta(microseconds=1)
        new_msgs = filter_new(msgs, {m.group: cutoff for m in msgs})
    else:
        new_msgs = filter_new(msgs, state)
    counts["new_messages"] = len(new_msgs)

    # Prefilter -> extract -> validate
    candidates = prefilter(new_msgs)
    counts["candidates"] = len(candidates)
    print(f"[{mode}] {counts['groups']} group(s), {len(msgs)} messages read, {len(new_msgs)} new, {len(candidates)} candidates")

    try:
        extraction = extract_batches(candidates)
    except config.ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    counts["extracted"] = len(extraction.opportunities)
    counts["errors"] += extraction.failed_batches

    deadline_notes: list[str] = []
    valid, dropped = validate(extraction.opportunities, deadline_notes)
    counts["dropped_invalid"] = len(dropped)

    # Load Notion keys -> dedupe
    try:
        existing = notion_sync.load_existing_keys()
    except notion_sync.NotionAccessError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except Exception as exc:
        print(f"Could not read the Notion tracker ({type(exc).__name__}). Nothing was written.", file=sys.stderr)
        counts["errors"] += 1
        return finish(EXIT_PARTIAL)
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
    if not args.dry_run:
        for opp in new_opps:
            try:
                url = notion_sync.add_opportunity(opp)
            except notion_sync.NotionAccessError as exc:
                print(f"Configuration error: {exc}", file=sys.stderr)
                counts["errors"] += 1
                return finish(EXIT_CONFIG)
            except Exception as exc:
                write_failed = True
                counts["errors"] += 1
                log.error("Could not add '%s' to Notion (%s)", opp.title, type(exc).__name__)
                continue
            counts["added"] += 1
            if args.verbose:
                print(f"  added: {opp.title} -> {url}")
        # State only moves after a fully successful write; failed batches hold their groups back.
        if write_failed:
            print("Some rows could not be written; state.json was not updated (the next run retries, dedupe prevents doubles).")
        else:
            save_state(state_path, advance(state, new_msgs, skip_groups=extraction.failed_groups))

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
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s: %(message)s")
    if not args.verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
