# Backend

The server: the agent, its tools, the booking rules and the three channels (terminal, web, Slack). The project's main document is the [README at the root](../README.md).

```bash
cd backend
uv sync                          # install
uv run pytest -q                 # run the tests (no API key needed)
cp ../.env.example .env          # then put your ANTHROPIC_API_KEY in backend/.env
uv run python -m app.chat --user dana   # talk to the agent; each --user has their own conversation
```

Layout: `app/domain` (data types), `app/services` (search), `app/assistant` (the agent and its tools),
`app/storage` (SQLite), `app/chat.py` (terminal channel), `app/channels/web.py` (web channel),
`app/channels/slack.py` and `slack_blocks.py` (Slack channel), `app/bootstrap.py` (wiring).
Dependencies point one way: `channels -> assistant -> services -> domain`; `tests/test_layers.py` checks it.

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
| `POST /api/conversation/new` | 204. The model forgets the conversation so far, and the history shows only what comes next. Nothing is deleted, and booked trips stay. |
| `POST /api/proposals/{id}/confirm` | Books, changes or cancels what this browser's proposal says, by code alone (no model). Returns the card as it is now and, the first time, the message to show. 409 with the card when the proposal was cancelled or expired; 404 for an id that is not this browser's. |
| `POST /api/proposals/{id}/cancel` | Drops this browser's pending proposal. Same answers as confirm. |
| `POST /api/chat` | Body: an AG-UI `RunAgentInput`; only the text of the last (user) message is used, at most 4000 characters. Answers with AG-UI events over `text/event-stream`. |

## Slack

The bot answers direct messages. Slack POSTs each event to `POST /slack/events` on this same server
(Events API over HTTP, not Socket Mode), so the server must be reachable from the internet over https.

1. At https://api.slack.com/apps choose **Create New App > From a manifest**, pick the workspace and paste
   [`../slack/manifest.yaml`](../slack/manifest.yaml).
2. **Install to Workspace** (Settings > Install App).
3. Copy the **Bot User OAuth Token** (OAuth & Permissions, `xoxb-...`) into `SLACK_BOT_TOKEN` and the
   **Signing Secret** (Basic Information > App Credentials) into `SLACK_SIGNING_SECRET` in `.env`, then restart the server.
   Its startup log says `Slack channel enabled`. Without both values the server runs without Slack and the route does not exist.
4. In **Event Subscriptions**, set the Request URL to `https://<deployed host>/slack/events`. Slack sends a signed
   check to it and shows "Verified" when the server answers. **Interactivity & Shortcuts** uses the same URL (the
   manifest sets it); that is where a click on a proposal's Confirm or Cancel button arrives.

A direct message with the bot is one continuous conversation per Slack user, and the bot remembers it across messages.
Writing `new conversation` (or `new`) makes it forget what was said so far and start again.
Each conversation is keyed by the workspace and user id from the signed event (`slack:<team id>:<user id>`), so one person never sees another's.
