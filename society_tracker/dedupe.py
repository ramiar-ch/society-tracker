from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .models import Opportunity
from .validate import clean_url

_PUNCT = re.compile(r"[^\w\s]|_")
_YEAR = re.compile(r"^20\d\d$")


@dataclass
class ExistingKeys:
    links: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)  # normalised Organisation + Opportunity
    legacy_titles: list[frozenset[str]] = field(default_factory=list)  # rows with an empty Organisation

    def add_row(self, title: str, organisation: str, link: str | None) -> None:
        key = link_key(link)
        if key:
            self.links.add(key)
        if organisation.strip():
            name = normalise(f"{organisation} {title}")
            if name:
                self.names.add(name)
        else:
            tokens = frozenset(normalise(title).split())
            if tokens:
                self.legacy_titles.append(tokens)

    def contains(self, opp: Opportunity) -> bool:
        link, name = dedupe_key(opp)
        if link and link in self.links:
            return True
        if not name:
            return False
        tokens = set(name.split())
        return name in self.names or any(tokens <= legacy for legacy in self.legacy_titles)


def normalise(text: str) -> str:
    """Lowercase, strip punctuation, drop filler words and years, remove repeated words."""
    words = _PUNCT.sub(" ", text.lower()).split()
    seen: dict[str, None] = {}
    for w in words:
        if w not in config.DEDUPE_STOP_WORDS and not _YEAR.match(w):
            seen.setdefault(w)
    return " ".join(seen)


def link_key(link: str | None) -> str | None:
    """Cleaned link without scheme or leading www., so http/https variants match."""
    cleaned = clean_url(link)
    if not cleaned:
        return None
    rest = cleaned.split("://", 1)[1]
    return rest[4:] if rest.startswith("www.") else rest


def dedupe_key(opp: Opportunity) -> tuple[str | None, str]:  # (link key, org+title key)
    return link_key(opp.link), normalise(f"{opp.organisation} {opp.title}")


def _merge(first: Opportunity, later: Opportunity) -> None:
    for attr in ("deadline", "link", "eligibility"):
        if getattr(first, attr) is None and getattr(later, attr) is not None:
            setattr(first, attr, getattr(later, attr))


def dedupe(opps: list[Opportunity], existing: ExistingKeys) -> tuple[list[Opportunity], list[Opportunity]]:  # new, duplicates
    unique: list[Opportunity] = []
    duplicates: list[Opportunity] = []
    by_link: dict[str, Opportunity] = {}
    by_name: dict[str, Opportunity] = {}
    for opp in opps:
        link, name = dedupe_key(opp)
        first = (by_link.get(link) if link else None) or (by_name.get(name) if name else None)
        if first is None:
            unique.append(opp)
            first = opp
        else:
            _merge(first, opp)
            duplicates.append(opp)
        for key, index in ((link, by_link), (link_key(first.link), by_link), (name, by_name)):
            if key:
                index.setdefault(key, first)
    new = [o for o in unique if not existing.contains(o)]
    duplicates.extend(o for o in unique if existing.contains(o))
    return new, duplicates
