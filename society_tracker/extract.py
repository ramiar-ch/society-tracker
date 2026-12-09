from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date

import openai

from . import config
from .models import Msg, Opportunity

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You extract opportunities from UK university society WhatsApp messages.
An opportunity is something a student can apply for or sign up to: internships,
spring weeks, insight days, competitions, hackathons, fellowships, incubators,
ambassador programmes, scholarships, and careers events with a registration.
Ignore casual chat, socials with no application, jokes, and general discussion.

Rules:
- Only use information in the messages. Never invent links, deadlines or organisations.
- title: the name of the programme or event only, without the organisation name
  (e.g. "Spring Insight Week", not "Example Bank Spring Insight Week"). Put the
  organisation in organisation.
- deadline: ISO YYYY-MM-DD, or null if not stated. Today is {today}. Resolve relative
  dates ("this Friday") using today and the message timestamp. If a date has no year,
  choose the next occurrence on or after the message date.
- link: the application or official link, or null.
- restricted_to: classify eligibility. Use US_only / Canada_only / US_Canada_only only
  when the message clearly limits it to those students.
- source_message: copy the part of the message that announces the opportunity (up to about
  300 characters), without the sender's name.
- source_group: the group of the message the opportunity came from.
- message_index: the index of the message the opportunity came from.
- One opportunity per distinct programme, even if posted several times in the batch.
- Return JSON only: {{"opportunities": [...]}}. Return an empty list if there are none.

Each opportunity is an object with exactly these fields:
{{
  "title": "string",
  "organisation": "string",
  "type": "internship | spring_week | insight_day | hackathon | competition | fellowship | incubator | ambassador | event | other",
  "deadline": "YYYY-MM-DD or null",
  "link": "string or null",
  "eligibility": "string or null",
  "source_group": "string",
  "source_message": "string or null",
  "restricted_to": "UK | Europe | US_only | Canada_only | US_Canada_only | other | unknown",
  "message_index": 0
}}
"""

_RETRYABLE = (
    openai.RateLimitError,
    openai.APITimeoutError,
    openai.APIConnectionError,
    openai.InternalServerError,
)


@dataclass
class ExtractResult:
    opportunities: list[Opportunity] = field(default_factory=list)
    failed_groups: set[str] = field(default_factory=set)
    failed_batches: int = 0


def _client() -> openai.OpenAI:
    return openai.OpenAI(api_key=config.require_env("OPENAI_API_KEY"), max_retries=0)


def _batch_payload(batch: list[Msg]) -> str:
    # The sender is deliberately left out.
    return json.dumps(
        {
            "messages": [
                {"index": i, "timestamp": m.ts.isoformat(timespec="minutes"), "group": m.group, "text": m.text}
                for i, m in enumerate(batch)
            ]
        },
        ensure_ascii=False,
    )


def _complete(client, batch: list[Msg], today: date) -> str:
    """One chat completion, retried with exponential backoff on transient errors."""
    for attempt in range(config.OPENAI_ATTEMPTS):
        try:
            response = client.chat.completions.create(
                model=config.OPENAI_MODEL,
                temperature=0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT.format(today=today.isoformat())},
                    {"role": "user", "content": _batch_payload(batch)},
                ],
            )
            return response.choices[0].message.content or ""
        except _RETRYABLE:
            if attempt == config.OPENAI_ATTEMPTS - 1:
                raise
            time.sleep(2 ** (attempt + 1))
    raise AssertionError("unreachable")


def _text(value) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return None if value.lower() in ("", "null", "none") else value


def _parse_date(value) -> date | None:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _to_opportunity(item: dict, batch: list[Msg], today: date) -> Opportunity | None:
    groups = {m.group for m in batch}
    index = item.get("message_index")
    source = batch[index] if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(batch) else None
    llm_group = _text(item.get("source_group"))
    if source is not None and llm_group in groups and llm_group != source.group:
        source = None  # index and group disagree; trust the group, drop the message date
    if source is not None:
        group = source.group
    elif llm_group in groups:
        group = llm_group
    elif len(groups) == 1:
        group = next(iter(groups))
    else:
        log.warning("Skipping one extracted item: could not tell which group it came from")
        return None
    return Opportunity(
        title=_text(item.get("title")) or "",
        organisation=_text(item.get("organisation")) or "",
        type=_text(item.get("type")) or "other",
        deadline=_parse_date(item.get("deadline")),
        link=_text(item.get("link")),
        eligibility=_text(item.get("eligibility")),
        source_group=group,
        source_message=_text(item.get("source_message")),
        date_found=today,
        restricted_to=_text(item.get("restricted_to")) or "unknown",
        message_date=source.ts.date() if source else None,
    )


def _parse_response(content: str, batch: list[Msg], today: date) -> list[Opportunity]:
    data = json.loads(content)
    items = data.get("opportunities") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("response has no 'opportunities' list")
    opps = (_to_opportunity(item, batch, today) for item in items if isinstance(item, dict))
    return [o for o in opps if o is not None]


def _extract_batch(client, batch: list[Msg], today: date) -> list[Opportunity]:
    for attempt in range(2):  # invalid JSON: retry once
        content = _complete(client, batch, today)
        try:
            return _parse_response(content, batch, today)
        except ValueError:  # includes json.JSONDecodeError
            if attempt == 1:
                raise
    raise AssertionError("unreachable")


def extract_batches(
    msgs: list[Msg], batch_size: int = config.BATCH_SIZE, today: date | None = None, client=None
) -> ExtractResult:
    """Extract opportunities batch by batch. A failed batch is logged and skipped."""
    result = ExtractResult()
    if not msgs:
        return result
    today = today or date.today()
    client = client or _client()
    for start in range(0, len(msgs), batch_size):
        batch = msgs[start : start + batch_size]
        try:
            result.opportunities.extend(_extract_batch(client, batch, today))
        except (openai.OpenAIError, ValueError) as exc:
            if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
                raise config.ConfigError("OpenAI rejected OPENAI_API_KEY. Check the key and its permissions.") from None
            result.failed_batches += 1
            result.failed_groups.update(m.group for m in batch)
            log.error("Extraction failed for batch %d (%s); skipping it", start // batch_size + 1, type(exc).__name__)
    return result


def extract(msgs: list[Msg], batch_size: int = config.BATCH_SIZE, today: date | None = None) -> list[Opportunity]:
    return extract_batches(msgs, batch_size, today).opportunities
