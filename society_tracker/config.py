from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Environment variables win; .env (if present) only fills in what is missing.
load_dotenv()

REQUIRED_ENV = ("OPENAI_API_KEY", "NOTION_TOKEN", "NOTION_OPPORTUNITIES_DB_ID")

STATE_PATH = Path("state.json")
LOG_PATH = Path("log.csv")

OPENAI_MODEL = "gpt-4o-mini"
BATCH_SIZE = 40
OPENAI_ATTEMPTS = 3
NOTION_ATTEMPTS = 3

# --- Prefilter (edit these lists to tune what reaches the LLM) ---
MIN_MESSAGE_LENGTH = 40
KEYWORDS = [
    "apply",
    "application",
    "deadline",
    "register",
    "registration",
    "sign up",
    "sign-up",
    "internship",
    "spring week",
    "insight day",
    "hackathon",
    "competition",
    "fellowship",
    "programme",
    "scholarship",
    "opportunity",
    "ambassador",
]
SHORT_LINK_HOSTS = [
    "bit.ly",
    "tinyurl.com",
    "lnkd.in",
    "forms.gle",
    "linktr.ee",
    "t.co",
    "rb.gy",
    "shorturl.at",
]

# --- Validation ---
TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid"}
TRACKING_PREFIXES = ("utm_",)
BLOCKED_RESTRICTIONS = {"us_only", "canada_only", "us_canada_only"}
MAX_DEADLINE_DAYS_AHEAD = 730

# --- Dedupe ---
DEDUPE_STOP_WORDS = {"the", "a", "an", "programme", "program"}

# --- Notion: LLM type label -> tracker Type option ---
TYPE_MAP = {
    "internship": "Internship",
    "spring week": "Spring week",
    "insight day": "Spring week",
    "hackathon": "Hackathon",
    "competition": "Competition",
    "challenge": "Competition",
    "case competition": "Competition",
    "fellowship": "Fellowship",
    "event": "Event",
    "networking event": "Event",
    "talk": "Event",
    "summit": "Event",
    "careers event": "Event",
    "incubator": "Incubator",
    "accelerator": "Incubator",
    "ambassador": "Ambassador",
    "ambassador programme": "Ambassador",
    "insight programme": "Other",
    "scholarship": "Other",
    "other": "Other",
}
DEFAULT_TYPE = "Other"
NOTES_EXCERPT_CHARS = 300


class ConfigError(Exception):
    pass


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(
            f"Missing environment variable {name}. Set it in your environment or in .env (see .env.example)."
        )
    return value


def check_env() -> None:
    for name in REQUIRED_ENV:
        require_env(name)
