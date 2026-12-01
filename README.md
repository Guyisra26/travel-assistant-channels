# Travel assistant across web and Slack

A chat assistant for a business traveller. It follows one work trip from start to end: search flights and hotels, choose, get a proposal with a total and a policy check, confirm it, see "my trips" and "my expenses", change a flight, cancel the trip. The same assistant, with the same memory rules and the same booking rules, answers on a web page and in Slack direct messages.

Every booking is simulated. Nothing is purchased, and every confirmation says so.

| | |
|---|---|
| Live web chat | https://travel-assistant-0kgd.onrender.com |
| Slack | a real Slack app, "Travel Assistant", in a demo workspace; shown in the video |
| Demo video | [docs/demo/demo.mp4](docs/demo/demo.mp4) (3:20, no sound; captions on screen) |

## How this maps to the assignment

| The brief asks for | Where it is |
|---|---|
| A real messaging integration, with an explained conversation model | Slack over the Events API: [Conversation model](#conversation-model), `backend/app/channels/slack.py` |
| A React and TypeScript web chat with history and loading, success and error states | `web/src/`; the states are in `chat.ts`, and the video shows the error and the recovery |
| A shared backend, channel code separate from assistant logic | [Architecture](#architecture); the import direction is enforced by `tests/test_layers.py` |
| Follow-ups, and users kept apart | [Conversation model](#conversation-model) |
| Storage limits, documented | [Storage](#storage) |
| An LLM with at least one tool | seven tools: [The model's tools](#the-models-tools) |
| Graceful failures and focused tests | [Failure handling](#failure-handling): isolation, follow-up context, failed turns and duplicate Slack events each have tests |
| Setup, architecture, decisions, limitations, what I would improve | the sections of this file |
| `.env.example`, a working link, a demo video | `.env.example`, the links above, [Demo video](#demo-video) |

Nice-to-haves, chosen on purpose:

- **Clear action confirmation** is the centre of the design: a proposal card previews the trip, its total and its policy result; only the user's Confirm books it; a proposed, a booked, a cancelled and an expired proposal each look different. To edit, the user asks for a change and gets a new proposal.
- **Channel-native interactions**: cards and buttons on the web and in Slack (Block Kit), with the reply text as the fallback when Slack refuses the blocks.
- **Progress**: "Searching flights…" while a tool runs, on both channels. A running turn cannot be cancelled by the user; it ends by itself after 90 seconds at most.

Not built: linking one person's web and Slack conversations (optional in the brief; see [What I would improve](#what-i-would-improve)).

## The one rule everything follows

> The model reads and judges. The code decides and remembers.

- The model (Claude, through Pydantic AI) understands the message, chooses a tool and writes the reply.
- The code owns everything that must be exact: prices, policy, what is booked, who the user is.
- The model has no tool that books. It can only *propose*. A booking happens when the user presses Confirm, and that click goes to code and never passes through the model.

What that buys, and where it stops:

| Guaranteed by code, whatever the model says | Only asked of the model, in the prompt |
|---|---|
| nothing is booked, changed or cancelled without the user's click | the order of the steps (outbound, return, hotel, then propose) |
| a proposal uses only offers a search showed to this user | which step the user is on, and which offers they chose so far |
| every price and time on a card comes from a tool result | not repeating a price or a time in the reply text |
| a trip makes sense (return after outbound, hotel in the city and inside the dates, nothing in the past) and passes the policy | not saying "booked" before it is (the real state is given to the model on every turn) |
| one search per message | keeping the picks' order, labels and reasons |
| the user is the one the channel identified, never one the model names | |

The right-hand column is the honest limit of this design. The first improvement below moves its first two rows to the left.

## How one message travels

```
user writes a message
      |
   channel              web.py / slack.py / chat.py (terminal)
      |                 decides WHO is talking -> a conversation key
      v
   Runner.run_turn(key, text, on_event)        assistant/runner.py
      |  1. save the user's message (for display)
      |  2. rate limit, then load what the model remembers for this key
      |  3. run the agent: model <-> tools, in a loop, under a 90 s timeout
      |  4. build a card from each tool result
      |  5. save the reply, its cards and the model's new memory in one transaction
      v
   channel shows the reply and the cards
```

Every channel calls this one function and nothing else. A channel has two jobs: decide the conversation key and draw the reply.

## Conversation model

| Channel | One conversation is | Key | Why |
|---|---|---|---|
| Web | one browser | `web:<id from a signed cookie>` | no login to build, users are still separated |
| Slack | one user's direct message with the bot | `slack:<team id>:<user id>` | a trip is personal and holds prices and a confirm button, so it belongs in a DM, not a channel; the id comes from Slack's signed event, so it cannot be faked |
| Terminal | one `--user` name | `terminal:<name>` | development only |

- **Follow-ups**: the model is shown the turns of this key since the last "new conversation", at most the last 20. "The cheapest one" works because the previous search is in that context.
- **New conversation**: the button on the web, or the message `new` in Slack. The model forgets and the screen starts empty. Booked trips are not part of the conversation: they are read from the database on every turn, so they survive.
- **Isolation**: the key is never a request-body field and never a tool parameter the model can fill in. Every SQL query filters by it. A proposal can only use offers that a search showed to *this* user, and can only be confirmed by its owner.
- **Web and Slack are separate identities.** The same person on both has two conversations and two trip lists. Linking them needs real sign-in; see [What I would improve](#what-i-would-improve).

## Setup

Needs Python 3.13 with [uv](https://docs.astral.sh/uv/), Node 20+, and an Anthropic API key.

```bash
cp .env.example backend/.env        # then put ANTHROPIC_API_KEY in backend/.env
cd web && npm install && npm run build
cd ../backend && uv sync
uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. The server serves the built page, so one address is enough.

**Real flights (optional)**: put a SerpApi key in `SERPAPI_API_KEY` in `backend/.env` (locally) or in Render's dashboard. Flight searches then show real Google Flights offers and prices, marked live; hotels stay sample data. Each search is one API call (the free plan has 250 a month); a result is kept for 30 minutes and shared by all users. A route with no flights that day is shown as no flights, never as sample ones; only a failure falls back to sample flights. The server log has a `serpapi_call` line per real call, a `serpapi_empty` line when it found no flights, and a `serpapi_fallback` line, with the reason, whenever a search fell back to sample flights. Tests never use the key.

```bash
cd backend && uv run pytest -q          # backend tests; no API key, no network
cd web && npx vitest run                # web tests
cd backend && uv run python -m app.chat --user dana    # the terminal channel
```

For web development with hot reload: `cd web && npm run dev` (it proxies `/api` to port 8000). `web/gallery.html` is a development-only page that shows every card in every state.

**Slack locally**: create an app from `slack/manifest.yaml`, replace the two request URLs with your own public URL (for example a tunnel) plus `/slack/events`, install it, and set `SLACK_BOT_TOKEN` and `SLACK_SIGNING_SECRET`. Without them the server runs with web only.

**Deploy**: `Dockerfile` builds the page and the server into one image. `render.yaml` is a Render Blueprint: one web service with a 1 GB disk for the SQLite file.

`.env.example` lists every variable with a comment.

## Demo video

[docs/demo/demo.mp4](docs/demo/demo.mp4) is a recording of the deployed product, not a mock-up: the live web chat, then the real Slack bot.

| Time | What it shows |
|---|---|
| 0:00 | Web: planning a trip with real flights, one step per message, proposal and Confirm |
| 1:05 | Web: a follow-up that needs context ("move my return flight one day later") |
| 1:45 | Failure: a tool cannot do what was asked (an unknown city) |
| 1:55 | Failure: the connection drops; the message is kept, marked as failed, and "Try again" recovers |
| 2:19 | Slack: a direct message, Block Kit cards with Choose buttons, a proposal and Confirm |

How it was made: two scripts drive a real Chrome and record it, `docs/demo/record-web.mjs` and `docs/demo/record-slack.mjs` (Playwright; `npm i playwright-core`, FFmpeg to join the parts). Every reply is the deployed server's. Three things on screen are not the product: the caption pill at the top, the red dot that stands for the mouse pointer, and, in the Slack part, older messages of the same direct message are hidden so the recording starts on an empty page (Slack cannot delete a bot's messages).

## Access for reviewers

- **Web**: open the live link. No sign-in. Each browser is its own user.
- **Slack**: the bot lives in a private demo workspace, so the link to try is the web chat; the video shows the same assistant answering in a Slack direct message. To run your own, create an app from `slack/manifest.yaml` (see Setup).
- Things to try: "Flights from Tel Aviv to Berlin on December 7", then "the cheapest one", then the return and a hotel, then Confirm. Then "my trips", "move my outbound flight to December 8", "change the hotel", "cancel that trip". Book a one-way flight and then "add a return flight to my Berlin trip".
- Any city with a commercial airport works, by name (English or Hebrew), city code or airport code: "Budapest", "NYC", "EWR". A name several cities share means the best-known one ("London" is London, England); an airport code reaches the others.

## Architecture

```
backend/app/
  channels/     web.py, slack.py, slack_blocks.py      how a user reaches the assistant
  assistant/    agent.py, prompts/instructions.md, tools.py, runner.py, cards.py, decisions.py
  services/     catalog.py (search and the three picks), booking.py (propose and confirm), trip_rules.py (the booking rules), trip_text.py (the words), airports.py, providers/
  domain/       models.py (plain data), policy.py (the travel policy as code)
  storage/      schema.sql, conversations.py, bookings.py   SQL only
  main.py, bootstrap.py, config.py, chat.py (terminal channel)
web/src/        App.tsx, chat.ts (state), api.ts + sse.ts, cards.tsx + picks.tsx, proposal.tsx, lists.tsx, card-parts.tsx
slack/manifest.yaml
```

Imports go one way: `channels -> assistant -> services -> domain`, and storage holds SQL only. `tests/test_layers.py` reads every file's imports and fails on a violation, including the booking code importing the model library. So "channel code is separate from assistant logic" and "the model cannot book" are checked by a test.

What this buys: a new channel is one file in `channels/`; a real flight provider is one file in `providers/`; a policy change is one constant.

### The model's tools

| Tool | What it does |
|---|---|
| `search_flights`, `search_hotels` | up to three picks, each with a label, a reason and its policy result |
| `get_my_trips`, `get_my_expenses` | read the user's own data |
| `propose_trip`, `propose_trip_update`, `propose_trip_cancellation` | create a *pending* proposal; nothing is booked, changed or cancelled. `propose_trip_update` adds missing flights or the hotel to a booked trip, or replaces them: every item that must move together goes in one call, so one proposal and one confirm |

A tool that gets a bad input does not crash. It answers the model with a sentence that says what was wrong and what to do next ("Unknown location ... Ask the user which city they mean").

On every turn the model also receives today's date, a note about the channel (cards exist on web and Slack, not in the terminal) and the user's current trips and pending proposals, read fresh from the database.

### Cards

A tool result becomes a card (plain data) in `cards.py`. The web draws it with React, Slack with Block Kit, the terminal as a line of text. A price on screen always comes from a tool result, never from the model's text. Cards are saved with the reply, so a card looks the same live and after a reload.

### The life of a trip

| State | Where it lives | Owned by | How it moves on |
|---|---|---|---|
| being planned | the conversation the model is shown, and `offers_seen` (what a search showed this user) | the model | the model calls `propose_trip` with the chosen offer ids |
| proposal, pending | `proposals` | code | the user's Confirm, the user's Cancel, or the clock |
| proposal, expired | not a status: a pending row past its `expires_at` | code | final |
| trip, booked or sent for review | `trips` | code | only by confirming an update or a cancellation proposal |
| update or cancellation, pending | `proposals`, with the trip's id and the list of changes | code | Confirm applies the snapshot and cancels every other pending proposal on that trip |
| trip, cancelled | `trips` | code | final; a refund line is recorded |

Each move is checked twice: `booking.py` and `trip_rules.py` before a proposal is saved, and `storage/bookings.py` when it is confirmed, as one conditional `UPDATE` inside one transaction. So a double click books once, and a proposal made for an older version of a trip can never be confirmed. "Being planned" is the one state code does not own.

## Decisions

| Decision | Why | Alternative, and what it costs |
|---|---|---|
| The model proposes, code confirms | a model can misread or be talked into things; a booking must be deterministic | a `book` tool is one click less, but then a sentence can spend money |
| One `run_turn` for every channel | channels behave the same and stay thin | per-channel logic is more flexible but drifts apart |
| Two tables per conversation: what the user saw, what the model remembers | a failed turn stays on screen but never enters the model's context; the UI does not depend on the model library's format | one table is simpler but ties the screen to the model |
| Cards built by code from tool results | no invented prices on screen | letting the model write the list needs no card code but can be wrong |
| Policy in code, three levels: ok, soft (needs a business reason, goes to manager review), hard (refused) | exact and testable | a prompt rule is flexible and unreliable |
| A proposal is a snapshot with an expiry (30 minutes, never past departure) and an atomic confirm | the user confirms exactly what they saw; a double click books once | re-pricing at confirm time is closer to real life and needs a "price changed" flow |
| A dependent change of a booked trip (a later outbound and the later hotel it needs) is one proposal and one confirm; every rule is checked on the trip with all its new items | both happen or neither | one proposal per item is simpler, but between two confirms the trip is half-updated |
| One search per message, enforced in code | flights, return and hotel in one reply was a dead end: choosing one closed the others | fully code-driven steps (see improvements) |
| Slack over the Events API on HTTP | same server and URL as the web, works on any host | Socket Mode needs no public URL but a second long-lived connection |
| Server-sent events with the AG-UI event format | the user sees "Searching flights" while the turn runs | a plain request is less code and shows nothing until the end |
| A turn keeps running when the browser disconnects | the reply is saved anyway; the page re-reads history instead of resending | resending is simpler and can run the turn twice |
| SQLite, one file, one process | nothing to operate; enough for a demo | Postgres allows several processes and needs a server |
| Real flights from Google Flights through SerpApi, behind the provider interface; sample hotels, and sample flights without a key or when a search fails (no flights on a route is shown as no flights) | real prices with one call per search, kept 30 minutes for everyone so the free quota lasts; tests stay offline and deterministic; a sample result always says "Sample data" | Duffel's free test mode has a fake airline and prices; Amadeus Self-Service is shut down; Sabre needs a business approval |
| Cities and airports from a static OpenTravelData file in the repo | any city resolves instantly, offline and for free, many times per turn | a lookup API per city name costs quota and time on every call |
| Pydantic AI | tool calling, retries and a fake model for tests | the raw SDK has fewer moving parts and more code of my own |
| One Docker image on Render with a disk | the same image runs locally and hosted; one origin, so the cookie simply works | static hosting plus an API needs cross-site cookies |

## Storage

One SQLite file (WAL mode), eight tables: `messages` (what the user saw), `turns` (what the model remembers), `context_starts` and `history_starts` (where "new conversation" cut each of them), `offers_seen`, `proposals`, `trips`, `expenses`.

Limits:
- One server process. The per-conversation lock, the rate limit and Slack's duplicate-event check live in memory.
- No migrations. A schema change needs a manual step on an existing file.
- The model is shown at most the last 20 turns; older turns are dropped, not summarised.
- Conversations are kept forever; there is no retention or deletion.
- The disk is a single volume with no backup.
- A restart or a deploy cuts off the turns that are running: the user's message is saved, the reply is not. The web page stops waiting after about a minute and the user can send again; a Slack message stays on "Working on it…". The locks, the rate limit and the flight cache start empty.
- What would give first under load is not SQLite but the quotas: the model's rate limit and 250 flight searches a month. Database calls run on the server's one event loop and take milliseconds; the model call is async and a live flight search waits in a worker thread.

## Failure handling

| What fails | What the user gets |
|---|---|
| the model, a tool or the 90 s timeout | an apology marked as an error, with no cards; the user's message is kept; nothing enters the model's memory; a proposal made in that turn is cancelled |
| the connection drops mid-reply (web) | "the reply is on its way"; the page re-reads history, no resend |
| bad input to a tool (unknown city, past date, checkout before check-in) | the model is told what was wrong and asks the user |
| the flight API (network, 20 s timeout, HTTP error, searches used up, an answer it cannot read) | sample flights for that search, marked "Sample data"; the server log says why. A route with no flights that day is not a failure: the user is told there are none |
| too many messages (20 in 5 minutes per conversation) | a "too fast" message; the model is not called |
| a request body over 64 KB | HTTP 413 |
| Slack rejects the blocks | the reply is sent again as plain text |
| Slack delivers the same event twice | the second is ignored |
| Confirm pressed twice, or on an expired proposal | booked once; the card shows its real state |
| a flight or hotel that breaks a booking rule (return before outbound, hotel in another city, departed flight) | refused by `trip_rules.py` with a reason |

Tests are focused on these paths: `test_runner.py` (failed turn, timeout, rate limit), `test_booking_*.py` (every refusal), `test_web.py` (cookie, isolation, streaming), `test_slack.py`, `test_layers.py`. They use a fake model; no test calls a real model or Slack.

## Known limitations

- Hotels are sample data. Flights are real only with a SerpApi key, and a search shows "Sample data" once the month's searches are used up (250 on the free plan). One traveller, economy.
- A booked price is the price the user saw: nothing is re-checked with the airline at confirm.
- A city with no airport of its own shares the name of the city whose airport it uses: hotels "in Newark" are New York hotels.
- No real sign-in. The web identity is a signed cookie per browser.
- Web and Slack identities are not linked.
- The order of the steps (outbound, return, hotel) is set by the prompt. The code only enforces one search per message.
- The three picks are not ranked by policy, so an out-of-policy option can appear, with a warning.
- No time-of-day or airline filters. The assistant says so instead of pretending.
- One item of a trip cannot be removed (that needs a partial-refund decision): only the whole trip can be cancelled. Adding or replacing a flight or the hotel works.
- Manager review is a status; there is no manager side.
- The rate limit is per conversation, not per IP.
- Flight times without a time zone are read as UTC.
- Every update of a booked trip is stored under the older kind name `flight_change`; the changed items (outbound, return, hotel) are a separate field. Renaming it needs a migration of the live table.

## Data and credits

Cities and airports come from [OpenTravelData](https://github.com/opentraveldata/opentraveldata) (`optd_por_public.csv`, which builds on GeoNames and Wikipedia), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes made: kept only active airports that have a page rank (no seaplane bases) and the cities they serve, a few columns, and lower-cased English and Hebrew names; the 20 cities the app started with keep their earlier names ("New York", not "New York City"). The result is `backend/app/data/airports.csv`, made by `backend/scripts/build_airports.py` (its docstring says how to refresh it). No lookup calls an API.

Live flights and prices come from Google Flights through [SerpApi](https://serpapi.com/google-flights-api), economy, in euros, when `SERPAPI_API_KEY` is set.

## What I would improve

1. **A draft trip owned by code.** Destination, dates, outbound, return and hotel as a saved draft (its own small table, one row per user, not a state of `trips`), shown in a side panel, each filled only after the user chose it and each changeable later. A proposal would be built from the draft, so what the user chose no longer lives only in the conversation, and the code would expose only the tool for the current step, so the order is enforced and not asked for.
2. **Real identity.** Today one key is both the conversation and the owner of the data. Split it: a user (owns trips and expenses), a channel identity (the web cookie, the Slack user) that points to a user, and a conversation per channel identity. Link the two with a short one-time code the web page shows and the user sends to the bot in Slack: both ends are already verified (a signed cookie, an event Slack signed), and nothing is linked by an email or an id that was only typed. Then one person has one trip list on both.
3. **A user profile.** Home city and time zone, so "I have a meeting in Berlin on Tuesday at 10" needs no extra question, and search can filter by arrival time.
4. **Policy-aware picks.** Prefer in-policy options and show an out-of-policy one only when it is clearly better.
5. **Real hotels and a price re-check** at confirm time (SerpApi also has a Google Hotels engine).
6. **Postgres and migrations**, then more than one server process; the locks and the rate limit move to the database or the proxy.
7. **Summarise old turns** instead of dropping them.
8. **Slack**: ignore a second click on Choose while the first is running; a manager approval flow as a real second user.
