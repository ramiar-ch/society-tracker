# society-trackers

- Python 3.11+; virtualenv in `.venv` (`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`).
- Tests: `.venv/bin/python -m pytest` (no network; OpenAI and Notion are mocked).
- Run: `.venv/bin/python main.py chats/ --dry-run` (needs `OPENAI_API_KEY`, `NOTION_TOKEN`, `NOTION_OPPORTUNITIES_DB_ID` in the environment or `.env`).
- Spec: three-stage build plan; Stages 1 (exports) and 2 (Beeper) are built. Stage 3 must plug into the Stage 1 parsing, extraction, validation, dedupe and Notion code without changing it.
- Never commit `.env`, `config.yaml`, `chats/`, `state.json` or `log.csv`. Never write sender names or message text to logs. Never change the Notion schema.
- This repo is public. Never commit personal details: real emails, phone numbers, Notion IDs, or Beeper account and group IDs. Use made-up values in docs, tests and fixtures.
- Commits: author and committer are `Ramiar <82176981+ramiar-ch@users.noreply.github.com>`. No AI co-author or "Generated with" lines in commits or pull requests.
