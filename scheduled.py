"""Unattended Beeper run with Grok Bot alerts. A dry run unless --live is given."""
from __future__ import annotations

import argparse
import contextlib
import io
import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import main as tracker
from society_tracker import alerts, beeper_app, config
from society_tracker.readers.beeper_reader import BeeperError

log = logging.getLogger("society_tracker.scheduled")


@contextlib.contextmanager
def single_run(path: Path):
    """Yield False if another run holds the lock. The system releases it if a run crashes."""
    with path.open("a+") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired


def scan(live: bool) -> tuple[int, tracker.RunReport]:
    report = tracker.RunReport()
    try:
        beeper_app.ensure_ready(config.beeper_settings()[0])
        args = tracker.parse_args(["--source", "beeper", *([] if live else ["--dry-run"])])
        # The tables contain chat-derived text, so they are not kept; errors arrive in the report.
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = tracker.run(args, report=report)
    except (config.ConfigError, BeeperError) as exc:
        report.errors.append(str(exc))
        code = tracker.EXIT_CONFIG
    except Exception as exc:
        report.errors.append(f"Unexpected error ({type(exc).__name__}).")
        code = tracker.EXIT_PARTIAL
    if code and not report.errors:
        report.errors.append("Some AI requests or Notion writes failed. They will be retried on the next run.")
    return code, report


def run(live: bool, now: datetime | None = None) -> int:
    with single_run(config.LOCK_PATH) as acquired:
        if not acquired:
            log.warning("Skipped: another run is still going.")
            return tracker.EXIT_OK
        code, report = scan(live)
        now = now or datetime.now()
        queue = alerts.AlertQueue(config.ALERTS_PATH)
        queue.add(report.opportunities, preview=not live)
        queue.set_error(" ".join(report.errors) or None, now)
        queue.save()
        for error in report.errors:
            log.error("%s", error)
        try:
            queue.flush(now)
        except (alerts.AlertError, config.ConfigError) as exc:
            log.error("Alert not sent, will retry next run: %s", exc)
            code = code or tracker.EXIT_PARTIAL
        log.info("%s run finished: exit %d, %d found, %d alert(s) waiting",
                 "live" if live else "dry", code, len(report.opportunities), len(queue.pending))
        return code


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--live", action="store_true", help="write to Notion and save progress")
    group.add_argument("--test-alert", action="store_true", help="send one test alert to Grok Bot, then stop")
    args = parser.parse_args(argv)
    os.chdir(Path(__file__).resolve().parent)
    if args.test_alert:
        try:
            alerts.send({"kind": "test", "message": "Test alert from the society tracker. Alerts are working."})
        except (alerts.AlertError, config.ConfigError) as exc:
            print(exc, file=sys.stderr)
            return tracker.EXIT_CONFIG
        print("Grok Bot accepted the test alert. Check your chat.")
        return tracker.EXIT_OK
    root = logging.getLogger("society_tracker")
    root.setLevel(logging.INFO)
    handlers: list[logging.Handler] = [RotatingFileHandler(config.SCHEDULE_LOG_PATH, maxBytes=500_000, backupCount=2, encoding="utf-8")]
    if sys.stderr is not None:  # pythonw has no console
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        root.addHandler(handler)
    return run(args.live)


if __name__ == "__main__":
    sys.exit(cli())
