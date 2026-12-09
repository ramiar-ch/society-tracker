# society-trackers

- Python 3.11+; virtualenv in `.venv` (`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`).
- Tests: `.venv/bin/python -m pytest` (no network; OpenAI and Notion are mocked).
- Run: `.venv/bin/python main.py chats/ --dry-run` (needs `OPENAI_API_KEY`, `NOTION_TOKEN`, `NOTION_OPPORTUNITIES_DB_ID` in the environment or `.env`).
- Spec: three-stage build plan; Stage 1 is built. Stages 2 and 3 must plug into the Stage 1 parsing, extraction, validation, dedupe and Notion code without changing it.
- Never commit `.env`, `chats/`, `state.json` or `log.csv`. Never write sender names or message text to logs. Never change the Notion schema.
