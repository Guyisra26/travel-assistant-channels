# Backend

Milestones 0-1: the agent core and its memory, in a terminal. No server yet.

```bash
cd backend
uv sync                          # install
uv run pytest -q                 # run the tests (no API key needed)
cp ../.env.example .env          # then put your ANTHROPIC_API_KEY in backend/.env
uv run python -m app.chat --user dana   # talk to the agent; each --user has their own conversation
```

Layout: `app/domain` (data types), `app/services` (search), `app/assistant` (the agent and its tools),
`app/storage` (SQLite), `app/chat.py` (terminal channel). Dependencies point one way: `assistant -> services -> domain`.
