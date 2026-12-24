# WhatsApp opportunity tracker

Reads WhatsApp exports or selected groups via Beeper Desktop, finds opportunities
(spring weeks, insight days, internships, hackathons, competitions, fellowships,
events) and adds them to the Notion **Opportunities** tracker, de-duplicated.

Pipeline: read new messages since the last successful run (`state.json`) →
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

Three environment variables are required for processing. Beeper also needs
`BEEPER_TOKEN`; discovery commands only require the Beeper token.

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

## Stage 1: manual trial

For one week, export one representative group daily under a stable file name.
Compare the dry-run table (including duplicates) with a hand tally of distinct
real opportunities. Aim for at least 80% caught, near-zero junk, no duplicates
or US/Canada-only additions and under two minutes of daily effort excluding
exports. Extend the sample if there were no real opportunities. Only run in
write mode after review; check the actual Notion properties and repeat the run
to confirm zero new messages. Dry runs alone do not advance the cutoff.

## Running exports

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
| `--since YYYY-MM-DD` | Exports only: process from this date, ignoring the export cutoff |
| `--group "Name"` | Only process one group |
| `--verbose` | More detail, including the Notion URL of each added row |

Exit codes: `0` success, `1` configuration error, `2` partial failure.

`python main.py --source export chats/` is equivalent to `python main.py chats/`.

## Stage 2: Beeper Desktop (manual, new messages only)

Use the dedicated second WhatsApp account, not your personal account.
Keep Beeper Desktop (v4.2.785+ for bridge metadata) open on this Mac, wait
for sync, and confirm one society's recent posts are visible. In Settings >
Integrations enable the local Desktop API, leave remote access off and create
a token under Approved connections. Set `BEEPER_TOKEN` in `.env`. Keep it
private: the tracker only reads, but a token can permit other operations.

From the project root with the virtualenv active and dependencies updated:

1. Run `python main.py --source beeper --list-accounts` to see WhatsApp IDs
   and connection status. Verify the dedicated ID before continuing.
2. Copy `config.example.yaml` to the ignored `config.yaml` and set `account_id`.
3. Run `python main.py --source beeper --list-groups`. Only group IDs and
   titles from that account are printed. Neither listing calls OpenAI or Notion.
4. Replace `groups` with a nonempty YAML list of quoted IDs. Start with one
   group. Exact unique titles also work, but IDs survive renames. Missing or
   ambiguous matches stop the run. `--group` only narrows this list.
5. Run `python main.py --source beeper --dry-run`. A new group shows an
   initialization notice, **not** old opportunities. No checkpoint is saved.
6. When ready, run `python main.py --source beeper` for that new group.
   Its first successful run records the current position only. Posts before
   this point, including those since the preview, are excluded. Review any gap
   with a final export. Already active groups can write rows on the same run;
   use `--group "ID"` to activate a new group alone.
7. After new posts arrive repeat the dry run. With candidates it sends text
   to OpenAI, reads Notion and logs counts. Review before running without
   `--dry-run`, then check a repeat run shows nothing new.

### Beeper API and recovery

The [official Python SDK](https://developers.beeper.com/desktop-api-reference/python/)
uses `http://localhost:23373` with [bearer authentication](https://developers.beeper.com/desktop-api/auth/).
We pass `BEEPER_TOKEN` explicitly rather than using the SDK's default variable.
The reader only issues these requests:

- [GET /v1/accounts](https://developers.beeper.com/desktop-api-reference/resources/accounts/methods/list/):
  require a connected WhatsApp account.
- [GET /v1/chats](https://developers.beeper.com/desktop-api-reference/resources/chats/methods/list/):
  filter by `accountIDs`, page with `oldestCursor` and `direction=before`,
  verify account and group type locally and discard previews and participants.
- [GET /v1/chats/{chatID}/messages](https://developers.beeper.com/desktop-api-reference/resources/messages/methods/list/):
  read from the newest message back (`oldestCursor`, `direction=before`) until
  the saved message, matched by `sortKey`. `direction=after` is avoided because
  [some versions ignore the cursor](https://github.com/beeper/desktop-api-openapi/issues/4).
  A group whose history is not loaded can return no messages and no cursor with
  `hasMore` true; a new group then starts from its activation time instead.
  Deduplicate page overlap by `id`, convert `timestamp` to local time and read
  visible `text` including captions. Ignore `senderID`, `senderName`, and
  `attachments`; skip hidden/deleted messages, reactions and notices by flags
  and `type`. No downloads, replies or read-receipt actions.

If Desktop is unavailable, sync is incomplete or a cursor fails, check that
the account is linked, connected and synced before retrying. WhatsApp may
unlink companion devices after prolonged phone inactivity. Unofficial clients
carry account risk; keep usage low-frequency. Only locally synced history is
available. Verify cursor continuity after restarting Desktop before expanding
the allow-list. If state is damaged, restore a known-good backup rather than
resetting checkpoints. Use an export to reconcile any uncertain interval.

## Stage 3: scheduled runs and Grok Bot alerts (Windows)

`scheduled.py` starts Beeper if it is closed, waits for WhatsApp to connect,
scans the allowed groups and sends new opportunities or failures to a Grok Bot
routine. It is a dry run unless `--live` is given.

1. Ask Grok Bot for a routine with a
   [webhook trigger](https://docs.grok.com/grok-bot/routine-triggers#webhooks) that
   posts what it receives. Put its URL and header in `.env` as
   `GROK_WEBHOOK_URL` and `GROK_WEBHOOK_HEADER`, in quotes.
2. Send a test: `.venv\Scripts\python scheduled.py --test-alert`
3. Try one run: `.venv\Scripts\python scheduled.py`
4. Schedule it: `powershell -ExecutionPolicy Bypass -File setup_schedule.ps1`

It runs at 02:00, 05:00, 08:00 and so on, while you are signed in to Windows
(locked is fine). A missed run starts when the laptop is next available. Add
`-Live` to write to Notion once the trial is done, or `-Remove` to stop it.

- Alerts contain titles, organisations, deadlines and links only.
- Alerts found between 22:00 and 08:00 wait until 08:00 (`ALERT_QUIET_HOURS`).
- Each preview is sent once. A lasting failure is repeated daily, and a failure
  that clears overnight is not sent. Unsent alerts wait in `alerts.json`.
- `scheduled.log` has results and errors, never message text.
- If the laptop is off or signed out, nothing can alert you.
- If Beeper is installed somewhere unusual, set `BEEPER_APP` in `.env` to the
  full path of `Beeper.exe`.

## State

`state.json` holds export timestamps under `groups` and Beeper cursors by
account and chat ID under `beeper` (activation time until the first message
for an empty group). Do not run two instances at once. Progress only moves forward
after a successful real run. If an extraction batch fails, the groups in that
batch are held back; if a Notion write fails, state is not updated at all. In
both cases the next run retries, and de-duplication prevents double rows.
Use `--since` for export backfills. Deleting state loses Beeper progress.

### Reading `log.csv`

One row per run, counts only (no message text):

| Column | Meaning |
| --- | --- |
| `run_at` | Timestamp of the run |
| `mode` | `dry-run` or `write` |
| `groups` | Number of groups read |
| `messages_read` | Parsed exports or distinct Beeper events scanned after activation |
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
