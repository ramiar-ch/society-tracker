from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from beeper_desktop_api import APIError, AuthenticationError, PermissionDeniedError

from .config import ConfigError
from .readers import beeper_reader


def launch() -> None:
    if sys.platform == "win32":
        programs = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"
        paths = [os.environ.get("BEEPER_APP", ""), *(programs / name / "Beeper.exe" for name in ("Beeper", "BeeperTexts"))]
        app = next((p for p in paths if str(p) and Path(p).is_file()), None)
        if app is None:
            raise ConfigError("Beeper is closed and Beeper.exe was not found. Set BEEPER_APP in .env to its full path.")
        # Through Explorer, so Beeper does not belong to the scheduled task and close with it.
        subprocess.Popen(["explorer.exe", str(app)])
    elif sys.platform == "darwin":
        subprocess.run(["open", "-gja", "Beeper Desktop"], check=False)


def ensure_ready(account: str, timeout: float = 300, settle: float = 120) -> None:
    """Start Beeper if it is closed and wait until the account is connected."""
    deadline = time.monotonic() + timeout
    launched = waited = False
    while True:
        try:
            with beeper_reader.local_client() as client:
                if beeper_reader.accounts(client).get(account) == "connected":
                    break
        except (AuthenticationError, PermissionDeniedError):
            raise ConfigError("Check BEEPER_TOKEN and Beeper Desktop API access.") from None
        except APIError:
            if not launched:
                launch()
                launched = True
        if time.monotonic() >= deadline:
            raise beeper_reader.BeeperError("Beeper did not connect to WhatsApp in time. Check it is open and linked.")
        waited = True
        time.sleep(5)
    if waited:
        time.sleep(settle)  # let messages sync after a start or reconnect
