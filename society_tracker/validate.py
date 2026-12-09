from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import config
from .models import Opportunity

_HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")

# Eligibility text is first reduced to tokens: USX (United States) and CAX (Canada).
_US = re.compile(r"\bU\.S\.A\.|\bU\.S\.|\bUSA\b|\bUS\b|(?i:\bunited states(?: of america)?\b|\bamerican\b)")
_CA = re.compile(r"\bcanad(?:a|ian)\b", re.IGNORECASE)
_NA = r"(?:usx|cax)(?:\s*(?:and|or|&|/)\s*(?:usx|cax))?(?!\s*(?:,|/|&|or\b|and\b))"
_NA_ONLY = [
    re.compile(rf"\b{_NA}[\s-]+(?:(?:based|resident|residents|citizen|citizens|student|students|universities|university|colleges|college|applicants)[\s-]+)*only\b"),
    re.compile(rf"\bonly\s+(?:open\s+|available\s+)?(?:to|for)\s+(?:(?:students|those|people|applicants|residents|citizens)\s+)?(?:(?:in|from|at|of|based in|studying in)\s+)?(?:the\s+)?{_NA}\b"),
    re.compile(rf"\bmust\s+be\s+(?:an?\s+)?(?:based\s+in\s+|in\s+|studying\s+in\s+|enrolled\s+(?:at|in)\s+an?\s+)?(?:the\s+)?{_NA}\b"),
    re.compile(rf"\b{_NA}\s+(?:citizens?|residents?|work\s+authori[sz]ation)(?:\s+or\s+permanent\s+residents?)?\s+(?:only|required)\b"),
]


def clean_url(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip().strip("<>").rstrip(".,;:!?)]}'\"")
    if not url or any(c.isspace() for c in url):
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not _HOST.match(host) or "@" in parts.netloc:
        return None
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in config.TRACKING_PARAMS and not k.lower().startswith(config.TRACKING_PREFIXES)
    ]
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((parts.scheme.lower(), netloc, parts.path.rstrip("/"), urlencode(query), parts.fragment))


def _squash(text: str | None) -> str:
    return " ".join((text or "").split())


def strip_organisation(title: str, organisation: str) -> str:
    """Remove the organisation name from the start or end of a title, if something is left."""
    if not organisation:
        return title
    org = re.escape(organisation).replace(r"\ ", r"\s+")
    for pattern in (
        rf"^(?:the\s+)?{org}(?:[’']s)?(?:\s*[-–—:|,]\s*|\s+)(?P<rest>.+)$",
        rf"^(?P<rest>.+?)(?:\s*[-–—:|,(]\s*|\s+(?:at|by|with|from)\s+)(?:the\s+)?{org}\)?$",
    ):
        m = re.match(pattern, title, re.IGNORECASE)
        if m and re.search(r"\w", m.group("rest")):
            return m.group("rest").strip()
    return title


def is_us_canada_only(eligibility: str | None) -> bool:
    if not eligibility:
        return False
    text = _CA.sub("cax", _US.sub("usx", eligibility)).lower()
    return any(p.search(text) for p in _NA_ONLY)


def validate(
    opps: list[Opportunity], notes: list[str] | None = None
) -> tuple[list[Opportunity], list[tuple[Opportunity, str]]]:  # kept, dropped with reason
    """Clean and filter opportunities. Cleared deadlines are described in `notes` if given."""
    kept: list[Opportunity] = []
    dropped: list[tuple[Opportunity, str]] = []
    for original in opps:
        opp = replace(
            original,
            title=_squash(original.title),
            organisation=_squash(original.organisation),
            eligibility=_squash(original.eligibility) or None,
            source_message=(original.source_message or "").strip() or None,
            link=clean_url(original.link),
        )
        opp.title = strip_organisation(opp.title, opp.organisation)
        if not opp.title:
            dropped.append((opp, "missing title"))
            continue
        if not opp.organisation:
            dropped.append((opp, "missing organisation"))
            continue
        if (opp.restricted_to or "").strip().lower() in config.BLOCKED_RESTRICTIONS or is_us_canada_only(opp.eligibility):
            dropped.append((opp, "US/Canada-only"))
            continue
        if opp.deadline is not None:
            reason = None
            if opp.deadline > opp.date_found + timedelta(days=config.MAX_DEADLINE_DAYS_AHEAD):
                reason = "more than 2 years ahead"
            elif opp.message_date is not None and opp.deadline < opp.message_date:
                reason = "before the message date"
            if reason:
                if notes is not None:
                    notes.append(f"Deadline {opp.deadline.isoformat()} cleared for '{opp.title}' ({reason})")
                opp.deadline = None
        kept.append(opp)
    return kept, dropped
