# Backend

Milestone 0: the agent core, in a terminal. No server, no database yet.

```bash
cd backend
uv sync                          # install
uv run pytest -q                 # run the tests (no API key needed)
cp ../.env.example .env          # then put your ANTHROPIC_API_KEY in backend/.env
uv run python -m app.chat        # talk to the agent
```

Layout: `app/domain` (data types), `app/services` (search), `app/assistant` (the agent and its tools),
`app/chat.py` (terminal channel). Dependencies point one way: `assistant -> services -> domain`.
