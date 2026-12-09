# WhatsApp opportunity tracker (Stage 1)

Reads WhatsApp "Export chat" files from society group chats, finds opportunities
(spring weeks, insight days, internships, hackathons, competitions, fellowships,
events) and adds them to the Notion **Opportunities** tracker, de-duplicated.

Pipeline: parse exports → keep messages newer than the last run (`state.json`) →
cheap keyword/link/date prefilter → LLM extraction (`gpt-4o-mini`, JSON mode) →
validation → de-duplication against Notion and within the run → write rows to
Notion → append a row of counts to `log.csv`.

The tool is read-only on WhatsApp. It never changes the Notion schema.

## Setup

Requires Python 3.11+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Credentials

Three environment variables are required:

| Variable | What it is |
| --- | --- |
| `OPENAI_API_KEY` | OpenAI API key (used for extraction) |
| `NOTION_TOKEN` | Notion internal integration secret |
| `NOTION_OPPORTUNITIES_DB_ID` | The Opportunities **data source id** |

Set them as real environment variables/secrets, or copy `.env.example` to `.env`
and fill it in. Real environment variables take priority over `.env`. `.env` is
gitignored; never commit it. If a variable is missing the run stops straight
away and names the variable (its value is never printed).

### Notion integration

1. Go to <https://www.notion.so/profile/integrations> and create a new
   **internal** integration. It needs the "Read content" and "Insert content"
   capabilities. Copy its secret into `NOTION_TOKEN`.
2. Open the **Opportunities** tracker in Notion → `...` menu → **Connections** →
   add the integration. Share only this database with it.
3. Set `NOTION_OPPORTUNITIES_DB_ID` to the tracker's data source id
   (in Notion: database settings → **Manage data sources** → `...` → **Copy data
   source ID**; a `collection://` prefix is accepted). Keep the real value in `.env`.

This project uses `notion-client` 3.1.0, which talks to Notion API version
`2025-09-03`. In that version rows are read with `data_sources.query` and
created with a `data_source_id` parent, so `NOTION_OPPORTUNITIES_DB_ID` must be the **data
source id**, not the database id from the page URL.

The pipeline writes these existing properties and nothing else: Opportunity,
Organisation, Deadline, Official Link, Eligibility, Type, Source (always
`WhatsApp`), Source group, Status (always `Interested`) and Notes
(`Found: <date> | Message: <excerpt>`). Next Action is left empty.

## Exporting a chat

In WhatsApp open the group → menu → **More** → **Export chat** → **Without
media**. Save the `.txt` file into `chats/`, one file per group. The file name
without `.txt` is used as the group name, so rename it to something readable,
e.g. `chats/LSE FinTech Society.txt`. Android and iPhone exports both work.

Each day, export again and replace the old file. Only messages newer than the
last successful run are processed.

`chats/` is gitignored. The exports are only read, never copied, and sender
names are never sent to the LLM, Notion or the log.

## Running

Always do a dry run first:

```bash
python main.py chats/ --dry-run
```

This runs the whole pipeline and prints what would be added and what was
skipped (invalid or duplicate), but writes nothing to Notion and does not touch
`state.json`. When the output looks right:

```bash
python main.py chats/
```

Options:

| Option | Effect |
| --- | --- |
| `--dry-run` | Print proposed rows; no Notion writes, no state change |
| `--since YYYY-MM-DD` | Process messages from this date, ignoring `state.json` |
| `--group "Name"` | Only process one group |
| `--verbose` | More detail, including the Notion URL of each added row |

Exit codes: `0` success, `1` configuration error, `2` partial failure.

### State

`state.json` holds the last processed timestamp per group. It only moves forward
after a successful real run. If an extraction batch fails, the groups in that
batch are held back; if a Notion write fails, state is not updated at all. In
both cases the next run retries, and de-duplication prevents double rows. To
reprocess everything, delete `state.json` or use `--since`.

### Reading `log.csv`

One row per run, counts only (no message text):

| Column | Meaning |
| --- | --- |
| `run_at` | Timestamp of the run |
| `mode` | `dry-run` or `write` |
| `groups` | Number of groups read |
| `messages_read` | Messages parsed from exports |
| `new_messages` | Messages after the incremental filter |
| `candidates` | Messages after the prefilter (sent to the LLM) |
| `extracted` | Opportunities returned by the LLM |
| `dropped_invalid` | Dropped by validation (incl. US/Canada-only) |
| `duplicates` | Duplicates skipped |
| `added` | Rows written to Notion (0 in dry run) |
| `errors` | Failed extraction batches and failed Notion writes |

If `candidates` is high compared with `extracted`, the prefilter is letting too
much chatter through. If real opportunities are missed, loosen it.

## Tuning

Everything editable lives in `society_tracker/config.py`:

- `KEYWORDS`: prefilter keywords. A message is sent to the LLM if it is at
  least `MIN_MESSAGE_LENGTH` characters and contains a link, a date/deadline
  phrase or one of these keywords.
- `SHORT_LINK_HOSTS`: short-link domains treated as links.
- `TYPE_MAP`: LLM type label → tracker **Type** option.
- `DEDUPE_STOP_WORDS`, `TRACKING_PARAMS`, `OPENAI_MODEL`, `BATCH_SIZE`.

## How duplicates are detected

A row is a duplicate if its cleaned link matches (tracking parameters, trailing
slash, `http`/`https` and `www.` are ignored), or if the normalised
Organisation + Opportunity matches (lowercase, no punctuation, without words
like "the", "programme" or years). Rows added by hand with an empty
Organisation are compared on their title alone. Within one run the first post
wins, and a later repost fills in a deadline, link or eligibility the first
one lacked.

## Tests

```bash
python -m pytest
```

Tests use fake data in `fixtures/` and mock OpenAI and Notion; they make no
network calls.

## Troubleshooting

- **"Missing environment variable ..."**: set it in the environment or `.env`.
- **"Notion returned 401/403/404"**: the token is wrong, the integration is not
  connected to the tracker, or `NOTION_OPPORTUNITIES_DB_ID` is the database id rather than the
  data source id.
- **Notion validation error on write**: a property or select option was renamed
  in the tracker. Names must match exactly (see the list above).
- **0 messages read**: check the files are `.txt` and directly inside `chats/`.
- **"Skipped N unparseable line(s)"**: lines without a recognisable timestamp.
  A few are harmless; if it is most of the file, the export is in an
  unsupported date format.
- **Nothing new on a second run**: expected, `state.json` remembers the last
  run. Use `--since` to re-check a period.
- **Exit code 2**: some batches or writes failed after retries. Run again; the
  failed groups are retried and duplicates are skipped.
- **A new message was missed**: Android exports have no seconds, so a message
  sent in the same minute as the last processed one is treated as already
  seen. Use `--since` with that day's date to pick it up.
