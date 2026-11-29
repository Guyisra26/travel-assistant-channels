# Backend

Milestones 0-2: the agent core and its memory, in a terminal and over HTTP.

```bash
cd backend
uv sync                          # install
uv run pytest -q                 # run the tests (no API key needed)
cp ../.env.example .env          # then put your ANTHROPIC_API_KEY in backend/.env
uv run python -m app.chat --user dana   # talk to the agent; each --user has their own conversation
```

Layout: `app/domain` (data types), `app/services` (search), `app/assistant` (the agent and its tools),
`app/storage` (SQLite), `app/chat.py` (terminal channel), `app/channels/web.py` (web channel), `app/bootstrap.py` (wiring).
Dependencies point one way: `assistant -> services -> domain`.

## Web server

```bash
uv run uvicorn app.main:app --reload --port 8000
curl -i http://localhost:8000/api/health    # {"status":"ok"}, plus a Set-Cookie: uid=... on the first call
```

Like the terminal chat it needs `ANTHROPIC_API_KEY` in `backend/.env`: the agent is built at startup.
Each browser gets a random id in an HttpOnly `uid` cookie; its conversation key is `web:<uid>`.

| Endpoint | What it does |
|---|---|
| `GET /api/health` | `{"status": "ok"}` |
| `GET /api/history?limit=30&before=<id>` | One page of this browser's messages, oldest first, with `has_more`. `limit` is 1-100; pass the oldest id of a page as `before` to get the page before it. |
| `POST /api/conversation/new` | 204. The model forgets the conversation so far; the history shown is kept. |
| `POST /api/chat` | Body: an AG-UI `RunAgentInput`; only the text of the last (user) message is used, at most 4000 characters. Answers with AG-UI events over `text/event-stream`. |
