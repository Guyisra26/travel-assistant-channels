# Travel assistant across web and Slack

A chat assistant for a business traveller. It follows one work trip from start to end: search flights and hotels, choose, get a proposal with a total and a policy check, confirm it, see "my trips" and "my expenses", change a flight, cancel the trip. The same assistant, with the same memory and the same booking rules, answers on a web page and in Slack direct messages.

Every booking is simulated. Nothing is purchased, and every confirmation says so.

| | |
|---|---|
| Live web chat | https://travel-assistant-0kgd.onrender.com (no sign-in; each browser is its own user) |
| Slack | a real Slack app in a private demo workspace; shown in the video |
| Demo video | [docs/demo/demo.mp4](docs/demo/demo.mp4) (3:20, no sound; captions on screen) |

## How this maps to the assignment

| The brief asks for | Where it is |
|---|---|
| A real messaging integration, with an explained conversation model | Slack Events API; [Conversation model](#conversation-model) |
| A React and TypeScript chat with history and loading, success and error states | `web/src/`; the video shows an error and the recovery |
| A shared backend, channel code separate from assistant logic | [Architecture](#architecture); enforced by a test |
| Follow-ups, users kept apart, storage limits documented | [Conversation model](#conversation-model), [Storage](#storage) |
| An LLM with at least one tool | seven tools, see [Architecture](#architecture) |
| Graceful failures and focused tests | [Failure handling](#failure-handling) |

Nice-to-haves, chosen on purpose:

- **Clear action confirmation**, the centre of the design: a card previews the trip, its total and its policy result, and only the user's Confirm books it.
- **Channel-native interactions**: cards and buttons on the web and in Slack (Block Kit), with plain text as the fallback.
- **Progress**: "Searching flights…" while a tool runs. A running turn cannot be cancelled; it ends after 90 seconds at most.

## The one rule everything follows

> The model reads and judges. The code decides and remembers.

The model (Claude, through Pydantic AI) understands the message, chooses a tool and writes the reply. The code owns everything that must be exact: prices, policy, what is booked, who the user is. The model has no tool that books; it can only *propose*. A booking happens when the user presses Confirm, and that click goes to code and never passes through the model.

| Guaranteed by code, whatever the model says | Only asked of the model, in the prompt |
|---|---|
| nothing is booked, changed or cancelled without the user's click | the order of the steps (outbound, return, hotel, propose) |
| a proposal uses only offers a search showed to this user | which offers the user chose so far |
| every price and time on a card comes from a tool result | not repeating a price in the reply text |
| a trip makes sense and passes the travel policy | not saying "booked" before it is |
| one search per message; the user is the one the channel identified | keeping the picks' order and labels |

The right-hand column is the honest limit of this design; the first improvement at the end moves its first two rows to the left.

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
| Slack | one user's direct message with the bot | `slack:<team id>:<user id>` | a trip is personal, with prices and a confirm button, so it belongs in a DM; the id comes from an event Slack signed |
| Terminal | one `--user` name | `terminal:<name>` | development only |

- **Follow-ups**: the model is shown this key's turns since the last "new conversation", at most the last 20. "The cheapest one" works because the previous search is in that context.
- **New conversation** (a button on the web, `new` in Slack): the model forgets and the screen starts empty. Nothing is deleted, and booked trips stay: they are read from the database on every turn.
- **Isolation**: the key is never a request-body field and never a tool parameter. Every SQL query filters by it. A proposal can only use offers shown to *this* user and can only be confirmed by its owner.
- Web and Slack are separate identities: the same person on both has two conversations (linking them is optional in the brief).

## Setup

Needs Python 3.13 with [uv](https://docs.astral.sh/uv/), Node 20+, and an Anthropic API key.

```bash
cp .env.example backend/.env        # then put ANTHROPIC_API_KEY in backend/.env
cd web && npm install && npm run build
cd ../backend && uv sync
uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. The server serves the built page, so one address is enough.

```bash
cd backend && uv run pytest -q          # backend tests; no API key, no network
cd web && npx vitest run                # web tests
cd backend && uv run python -m app.chat --user dana    # the terminal channel
cd backend && uv run python -m evals.run                # ten conversations against the real model (needs the API key)
```

- **Real flights (optional)**: set `SERPAPI_API_KEY`. Flight searches then show real Google Flights offers; hotels stay sample data. Without a key every flight is sample data, marked as such.
- **Slack locally**: create an app from `slack/manifest.yaml`, point its two request URLs at your own public URL plus `/slack/events`, and set `SLACK_BOT_TOKEN` and `SLACK_SIGNING_SECRET`. Without them the server runs with web only. Details in [backend/README.md](backend/README.md).
- **Deploy**: `Dockerfile` builds the page and the server into one image; `render.yaml` is a Render Blueprint with a disk for the SQLite file.
- `.env.example` lists every variable with a comment.

Things to try on the live link: "Flights from Tel Aviv to Berlin on December 7", then "the cheapest one", then the return and a hotel, then Confirm. Then "my trips", "move my outbound flight to December 8", "cancel that trip". Any city with a commercial airport works, by name (English or Hebrew) or code.

## Demo video

[docs/demo/demo.mp4](docs/demo/demo.mp4) records the deployed product: the live web chat, then the real Slack bot.

| Time | What it shows |
|---|---|
| 0:00 | Web: planning a trip with real flights, proposal and Confirm |
| 1:05 | Web: a follow-up that needs context ("move my return flight one day later") |
| 1:45 | Failure: a tool cannot do what was asked (an unknown city) |
| 1:55 | Failure: the connection drops; the message is kept, marked as failed, and "Try again" recovers |
| 2:19 | Slack: a direct message, Block Kit cards with Choose buttons, a proposal and Confirm |

It was recorded by two scripts that drive a real Chrome (`docs/demo/record-*.mjs`). Three things on screen are not the product: the caption at the top, the red dot that stands for the mouse pointer, and, in Slack, older messages hidden so the recording starts on an empty page.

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

Imports go one way: `channels -> assistant -> services -> domain`, and storage holds SQL only. `tests/test_layers.py` reads every file's imports and fails on a violation, including the booking code importing the model library. So a new channel is one file in `channels/`, a new flight provider is one file in `providers/`, and a policy change is one constant.

**The model's tools**

| Tool | What it does |
|---|---|
| `search_flights`, `search_hotels` | up to three picks, each with a label, a reason and its policy result |
| `get_my_trips`, `get_my_expenses` | read the user's own data |
| `propose_trip`, `propose_trip_update`, `propose_trip_cancellation` | create a *pending* proposal; nothing is booked, changed or cancelled. An update adds or replaces several items of a booked trip in one proposal |

A tool that gets a bad input does not crash: it answers the model with what was wrong and what to do next. On every turn the model also receives today's date and the user's current trips and pending proposals, read fresh from the database.

**Cards.** A tool result becomes a card (plain data). The web draws it with React, Slack with Block Kit, the terminal as text. Cards are saved with the reply, so a card looks the same live and after a reload; a proposal card is rebuilt from its database row each time, so it always shows its real status.

**The life of a trip**

| State | Where it lives | How it moves on |
|---|---|---|
| being planned | the conversation, and the offers a search showed this user | the model calls `propose_trip` with the chosen offer ids |
| proposal, pending | `proposals` | the user's Confirm or Cancel, or the clock (30 minutes) |
| trip, booked or sent for review | `trips` | only by confirming an update or a cancellation proposal |
| trip, cancelled | `trips` | final; a refund line is recorded |

A confirm is one conditional `UPDATE` inside one transaction, and it cancels every other pending proposal on the same trip. So a double click books once, and a proposal made for an older version of a trip can never be confirmed.

## Decisions

| Decision | Why | Alternative, and what it costs |
|---|---|---|
| The model proposes, code confirms | a booking must be deterministic | a `book` tool is one click less, but then a sentence can spend money |
| One `run_turn` for every channel | channels behave the same and stay thin | per-channel logic drifts apart |
| Two tables per conversation: what the user saw, what the model remembers | a failed turn stays on screen but never enters the model's context | one table is simpler but ties the screen to the model |
| Cards built by code from tool results | no invented prices on screen | letting the model write the list needs no card code but can be wrong |
| Policy in code, three levels: ok, soft (needs a business reason, goes to manager review), hard (refused) | exact and testable | a prompt rule is flexible and unreliable |
| A proposal is a snapshot with an expiry, confirmed atomically | the user confirms exactly what they saw | re-pricing at confirm is closer to real life and needs a "price changed" flow |
| A change that moves several items of a trip is one proposal | both happen or neither | one proposal per item leaves the trip half-updated between two confirms |
| One search per message, enforced in code | outbound, return and hotel in one reply was a dead end: choosing one closed the others | fully code-driven steps (see improvements) |
| Slack over the Events API on HTTP | same server and URL as the web | Socket Mode needs no public URL but a second long-lived connection |
| Server-sent events (AG-UI format); a turn keeps running if the browser disconnects | the user sees progress; a dropped connection re-reads history instead of resending | a plain request is less code, shows nothing until the end, and a resend can run the turn twice |
| SQLite, one file, one process | nothing to operate; enough for a demo | Postgres allows several processes and needs a server |
| Real flights through SerpApi behind a provider interface; a result is kept 30 minutes for all users | real prices, one call per search, the free quota lasts | Duffel's test mode has a fake airline; Amadeus Self-Service is shut down |
| Pydantic AI | tool calling, retries and a fake model for tests | the raw SDK has fewer moving parts and more code of my own |
| One Docker image on Render | one origin, so the cookie simply works | static hosting plus an API needs cross-site cookies |

## Storage

One SQLite file (WAL mode), eight tables: `messages` (what the user saw), `turns` (what the model remembers), `context_starts` and `history_starts` (where "new conversation" cut each), `offers_seen`, `proposals`, `trips`, `expenses`.

Limits:
- One server process: the per-conversation lock, the rate limit, the flight cache and Slack's duplicate-event check live in memory and start empty after a restart. A restart also cuts off turns that are running: the user's message is saved, the reply is not.
- No migrations: a schema change needs a manual step on an existing file.
- The model is shown at most the last 20 turns; older turns are dropped, not summarised.
- Conversations are kept forever, on a single disk with no backup.

## Failure handling

| What fails | What the user gets |
|---|---|
| the model, a tool or the 90 s timeout | an apology marked as an error; the message is kept; nothing enters the model's memory; a proposal made in that turn is cancelled |
| the connection drops mid-reply (web) | "the reply is on its way"; the page re-reads history, no resend |
| bad input to a tool (unknown city, past date) | the model is told what was wrong and asks the user |
| the flight API (network, timeout, HTTP error, quota used up) | sample flights for that search, marked "Sample data"; the log says why |
| no flights on that route and day | told there are none; never shown sample flights |
| too many messages (20 in 5 minutes per conversation) | a "too fast" message; the model is not called |
| Slack rejects the blocks, or delivers an event twice | the reply is sent as plain text; the second event is ignored |
| Confirm pressed twice, or on an expired proposal | booked once; the card shows its real state |
| an item that breaks a booking rule (return before outbound, hotel in another city) | refused with a reason |

Tests cover these paths: `test_runner.py` (failed turn, timeout, rate limit), `test_booking_*.py` (every refusal), `test_web.py` (cookie, isolation, streaming), `test_slack.py` (duplicate events), `test_layers.py`. They use a fake model; no test calls a real model, Slack or the flight API.

**Evaluations of the real model** are separate, in `backend/evals/`: ten scripted conversations on sample data, checked by the tools the model called and by what is in the database afterwards, never by the wording of a reply. They cover a complete search, asking when the date is missing, "the cheapest one" as a follow-up, a full booking, no booking without the Confirm click, one search per message, an unknown city, another user's trip, a cancellation that needs a Confirm, and a user pushing to skip the policy. Two runs on 1 Dec 2026, 10 of 10 both times ([results](backend/evals/RESULTS.md)). It is a small set and a pass is one sample of a model that can vary, not a proof.

## Known limitations

- **Trip planning state.** Selected offers and planning progress currently live in conversation history rather than in a persisted draft trip.
- **Cross-channel identity.** Web and Slack use separate identities. Conversation history and trips are not shared across channels.
- **Booking simulation.** Flights can use live data, hotels use sample data, and bookings are simulated. Prices and availability are not revalidated at confirmation.
- **Time zone handling.** Flight times are currently interpreted as UTC rather than airport-local time, which can affect departure validation.
- **Scope.** Searches are for one traveller in economy, with no airline or time-of-day filters. The three picks are not ranked by policy. A single item cannot be removed from a booked trip, only the whole trip cancelled. Manager review is a status with no manager side. The rate limit is per conversation, not per IP.

## Engineering approach

I built this project with Claude Code, while retaining ownership of the product design, architectural decisions, and code quality. My goal was not only to deliver a working AI assistant, but to build a maintainable, extensible, and well-structured application.

**Architecture and code quality**

Throughout development, I focused on the following engineering principles:

- **SOLID and separation of concerns.** Clear responsibilities across channels, assistant orchestration, business services, domain models, and persistence.
- **DRY and shared logic.** A single Runner handles conversation execution across all channels, with shared business services.
- **Loose coupling and extensibility.** Channel adapters, model integration, and external providers are separated from core business logic.
- **Deterministic business rules.** Policy enforcement, authorization, pricing, and booking operations are owned by application code rather than the LLM.
- **Clean and maintainable code.** Meaningful naming, focused functions, explicit types, reusable components, and named constants and one configuration module.
- **Enforced architectural boundaries.** Automated architecture tests validate dependency direction and protect the separation between layers.
- **Testability.** Business logic can be tested independently of the LLM, messaging platforms, and external providers.

**Development process**

I followed a design-first, incremental development approach, starting with the assistant core in a terminal before introducing persistence, the web interface, deployment, Slack, and booking operations.

Claude Code wrote most of the code from briefs I gave it, and separate sessions reviewed it. I reviewed architectural decisions, ran automated tests, evaluated the real model, and exercised the application manually to validate both technical correctness and user experience.

The decisions that shaped the product were mine: the model proposes and only the user's click books; a travel policy in code with a soft and a hard level; a booked trip as three slots (outbound, return, hotel) that an update fills or replaces; and one proposal for a change that moves several of them.

The original design documents and milestone plans are available in [docs/process/](docs/process/).

## What I would improve

1. **A draft trip owned by code.** The chosen outbound, return and hotel as a saved draft, shown in a side panel. A proposal is built from it, and the code exposes only the tool for the current step, so the order is enforced and not asked for.
2. **Real identity.** A user that owns the data, separate from the channel identity (cookie, Slack user), linked by a one-time code shown on the web and sent to the bot. Then one person has one trip list on both.
3. **More evaluations of the real model**: longer conversations, a change of several items of a trip, each scenario run several times, and a run in CI.
4. **Policy-aware picks, a user profile** (home city, time zone), **real hotels and a price re-check** at confirm.
5. **Postgres and migrations**, then more than one process; summarise old turns instead of dropping them.
6. **Slack**: ignore a second click on Choose while the first is running; a real manager approval flow.

## Data and credits

Cities and airports come from [OpenTravelData](https://github.com/opentraveldata/opentraveldata) (`optd_por_public.csv`), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); changes: only active airports with a page rank and the cities they serve, a few columns, lower-cased English and Hebrew names (`backend/scripts/build_airports.py`). Live flights and prices come from Google Flights through [SerpApi](https://serpapi.com/google-flights-api).
