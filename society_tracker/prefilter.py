from __future__ import annotations

import re

from . import config
from .models import Msg

_URL = re.compile(
    r"https?://|\bwww\.|\b(?:" + "|".join(re.escape(h) for h in config.SHORT_LINK_HOSTS) + r")/",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"\b\d{1,2}[/-]\d{1,2}\b"
    r"|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
    r"|\bby\s+(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b"
    r"|\bclos(?:es|ing)\b|\bdeadline",
    re.IGNORECASE,
)


def _keyword_pattern() -> re.Pattern[str]:
    words = (re.escape(k).replace(r"\ ", r"\s+") for k in config.KEYWORDS)
    return re.compile(r"\b(?:" + "|".join(words) + ")", re.IGNORECASE)


def is_candidate(msg: Msg) -> bool:
    text = msg.text.strip()
    if len(text) < config.MIN_MESSAGE_LENGTH:
        return False
    return bool(_URL.search(text) or _DATE.search(text) or _keyword_pattern().search(text))


def prefilter(msgs: list[Msg]) -> list[Msg]:
    return [m for m in msgs if is_candidate(m)]
