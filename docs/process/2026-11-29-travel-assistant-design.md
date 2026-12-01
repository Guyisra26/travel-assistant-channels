# Design: a business-travel assistant across web and Slack

> **Historical document.** The design as written on 29 Nov 2026, before the build. It is kept to show how the project was planned. Parts of it changed during the build (for example: old turns are dropped, not summarised; the tests grew far past the table in 2.9; milestones 8 and 9 were built only in part). The current description is the [README](../../README.md).

Date: 2026-11-29. Status: draft, awaiting Guy's approval.
Source brief: `The_Channels_Challenge__Build_an_AI_Experience_Across_Web___Messaging.pdf`.

Decisions marked **(Guy)** were made by Guy in conversation. Decisions marked
**(call)** are the designer's calls; Guy has seen them but may still change them.
Items marked **(open)** are not settled.

---

## Part 1. Intent and product

### 1.1 Why this exists

A take-home for Navan's Ava Channels team. The brief asks for one small AI
assistant reachable from a web UI and one real messaging platform, on a shared
backend. Reviewers grade integration quality, user experience, conversation
handling, code clarity and the ability to explain decisions. They will try the
live link themselves and will likely ask Guy to modify the code.

The single ranking criterion for every choice below: **Guy must be able to
explain and change anything that ships.**

### 1.2 What we are building

A business-travel assistant that follows one trip through its life:
plan it, book it, see what it cost, change it. The organising idea is
**one trip, one conversation**; the central object is the `Trip`, as in Navan.

It mirrors what Navan says Ava does: a conversational front door over travel
booking, policy and expenses, in whichever channel the traveller is in.

### 1.3 Goals

- All five core requirements of the brief work on both channels.
- A traveller can go from one sentence ("I need to be in Berlin Mon-Wed") to a
  complete, policy-checked trip proposal, adjust it, and confirm it.
- A traveller can change or cancel a flight on an existing trip and see the cost
  before confirming.
- The cost of a confirmed booking shows up as an expense.
- The same proposal renders as a card with buttons on web and in Slack.
- Every failure the user can hit ends in a clear sentence and a way forward.
- The experience feels like a real system: live flight and hotel search, not a
  canned demo. **(Guy)**

### 1.4 Non-goals

- Real purchases or charges. Booking, changing and cancelling are simulated; the
  system never calls a provider's booking endpoint.
- Receipt upload, payments/cards, a manager or finance user, enterprise sign-in.
- Hotel changes and cancellations (flights only for change/cancel). **(call)**
- Multiple agents, supervisors, RAG.
- Postgres and an external job queue (documented as the production path).

### 1.5 Anti-goals (would make this a failure even if it works)

- The model books, changes or cancels anything without a user's confirmation.
- A price, fee or total that the model produced rather than code.
- One user seeing another user's conversation, trips or proposals.
- A live link that is down or asleep when a reviewer opens it.
- Shipping a layer Guy cannot explain.

### 1.6 Capabilities

| Group | Capability |
|---|---|
| Ask | Plan a whole trip (flight + hotel + policy check) from one sentence |
| Ask | Adjust part of a proposal before confirming ("a hotel closer to X") |
| Ask | Change or cancel a flight on an existing trip, with the cost shown |
| Ask | Ask about my trips and my expenses |
| Behaviour | Asks a clarifying question when a required detail is missing |
| Behaviour | Never executes; it proposes, the user confirms |
| Behaviour | Never invents prices; every number comes from a tool result computed by code |
| Behaviour | Holds a long conversation (summary, falling back to a window) |
| Channels | The same proposal is a card with buttons on web and in Slack, with a text fallback |
| Channels | Live progress ("searching flights...") |
| Channels | Web also shows a side panel with the trip and expenses, and hotels on a map |
| Reliability | Model or tool failure becomes a clear sentence with a next step |
| Reliability | Confirm works even when the model is down |
| Reliability | A duplicate Slack event never produces a duplicate reply |

### 1.7 Tools the model can call

The model has **no tool that executes an action**. It can read and it can propose.

| Tool | Kind | What it does |
|---|---|---|
| `search_flights` | read | Search flights; each result is marked in-policy or out-of-policy |
| `search_hotels` | read | Search hotels (with coordinates); each result policy-marked |
| `get_my_trips` | read | The caller's trips |
| `get_my_expenses` | read | The caller's expenses |
| `propose_trip` | propose | Create a pending proposal to book a flight and/or hotel |
| `propose_change` | propose | Create a pending proposal to move a flight, with the change fee |
| `propose_cancellation` | propose | Create a pending proposal to cancel a flight, with the refund |

Search tools return **three ranked picks** (best overall, most convenient,
cheapest, each with a reason), not a long list. **(call)**

City names are resolved to airport codes by code against an airport list, never
guessed by the model. A city with several airports is handled in code. **(call)**

### 1.8 Propose and confirm

```
model -> propose_*(...) -> code saves proposal (pending) with a snapshot and computed totals
user  -> clicks Confirm  -> code applies it in one transaction, marks it done  (no model)
```

- One mechanism for booking, change and cancellation.
- A proposal stores a **snapshot** of the offer. Confirm acts on the snapshot.
  With a live provider, price is re-checked at confirm; if it moved, the user is
  shown the new price and asked again.
- Confirm is idempotent: a double click applies once. A button for a proposal
  that is no longer pending is rejected with a clear message.
- On confirm, the booking cost is recorded as an expense under the trip.

### 1.9 Travel policy **(Guy)**

Policy is a small set of fixed rules in code (for example: flight price cap,
hotel nightly cap, economy only). The model does not decide policy. Two levels,
mirroring Navan's review flows:

| Level | Example | Behaviour |
|---|---|---|
| Soft violation | Flight above the price cap | Marked out-of-policy. If the user wants it, the assistant asks for a business reason, drafts an exception request, and after the user confirms the booking is recorded as "sent for manager review" |
| Hard block | Business class | Refused; the assistant names the rule and offers an in-policy alternative |

There is no real manager and no email; "under review" is a status. Documented.

### 1.10 Seeded data **(call)**

Every new user starts with one existing trip, so a reviewer has something to
change from the first message. They can also book a new one.

---

## Part 2. Architecture

### 2.1 Stack

| Layer | Choice | By |
|---|---|---|
| Backend | Python, FastAPI | Guy |
| Agent | Pydantic AI 2.x (installed in the spike: 2.77.0), typed tools | Guy, after a spike |
| Model | Claude Opus 5.5 (`claude-opus-5-5`), model id in an env var | Guy |
| Web channel | AG-UI over SSE for a turn; REST for history and confirm | Guy / call |
| Slack channel | Events API over HTTP, Bolt for Python, DM, one continuous conversation | Guy |
| Background work | In-process async task with a run record | Guy |
| Storage | SQLite behind a repository layer, on a persistent disk | Guy |
| Frontend | React, TypeScript, Vite, Tailwind, Leaflet + OpenStreetMap, Vitest | call |
| Hosting | One paid Render web service serving API and built web app | Guy / call |
| Observability | Tracing of model and tool calls; a run id on every log line | call |
| CI | Tests on every push | call |

A README paragraph maps this structure to Java/Spring (controllers, services,
repositories), since the role prefers Java.

### 2.2 Dependency rule

```
channels  ->  assistant  ->  services  ->  domain
                                 |
                              storage
```

Dependencies point one way. `domain` does not know a model exists. `assistant`
does not know Slack exists.

### 2.3 Backend layout

```
backend/app/
  main.py            wires all parts; the only file that knows everything
  config.py          settings from env; a missing required value stops the boot
  domain/            pure rules: no database, no model, no HTTP
    models.py          Trip, Proposal, Expense, PolicyResult
    policy.py          soft and hard rules
    pricing.py         change fee, refund, totals
  services/          the actions; code decides and remembers
    catalog.py         search via a provider, rank to three picks, resolve airports
    providers/         provider interface; live provider(s); fallback inventory; cache
    proposals.py       create pending, confirm or cancel (atomic)
    trips.py           book, change, cancel
    expenses.py        record and list
  storage/           SQL only
    db.py, schema.sql
    conversations.py, runs.py, trips.py, proposals.py, expenses.py, usage.py
  assistant/         the agent; knows nothing about Slack or HTTP
    agent.py           agent definition and instructions
    tools.py           thin tool functions that call services
    history.py         summary and window, applied before each model request
    runner.py          one turn: load history, run, map failures to stop codes, save
    events.py          channel-neutral events: progress, text, card, error
    cards.py           card types: trip proposal, hotel list, ...
  channels/
    web/               routes.py (AG-UI endpoint, history, confirm), identity.py
    slack/             app.py (Bolt handlers, dedupe, instant ack), render.py (card -> blocks + text)
backend/tests/
web/src/
  api/         agui.ts, rest.ts
  state/       chatReducer.ts (pending / running / completed / failed)
  components/  Chat, Message, Composer, ProgressLine, ErrorState
  cards/       TripProposalCard, HotelMapCard, ...
```

Abstract interfaces exist only where there are two real implementations:
channel (web, Slack), model (real, fake), repository (SQLite, per-test temp DB),
provider (live, fallback). Everywhere else: plain functions. **(call)**

### 2.4 The journey of one message (Slack)

1. **Door.** Slack POSTs the event. Bolt verifies the signature.
2. **Gatekeeper.** The event id is inserted under a unique index. If it already
   exists, stop. Otherwise write a run row (`queued`), ack within the 3-second
   limit, and start the turn as a background task.
3. **Memory.** `runner` loads this user's conversation from the store. If it is
   over the threshold, `history` replaces the old part with a summary.
4. **Loop.** The agent sends history and tools to the model; the model asks for tools.
5. **Hands.** `tools` call `services`; `policy` marks results; results return to the model.
6. **Proposal.** The model calls `propose_trip`; `proposals` computes totals and
   stores a pending proposal. The assistant emits a channel-neutral card.
7. **Display.** `slack/render` turns the card into a message with buttons. The
   turn is saved; the run row becomes `completed` or `failed`.

Confirm is a separate short path: button -> `slack/app` -> `services/proposals`
in one transaction. The model is not involved.

On web only steps 1, 2 and 7 differ: `web/routes` instead of Slack, React
components instead of blocks. Steps 3 to 6 are the same code.

### 2.5 Conversation model and identity

- **Slack: DM, one continuous conversation per user**, plus a "new conversation"
  command that resets context. **(Guy)** Reasons: trip details are personal; it
  behaves like the web chat; the cost (unbounded history) is handled by the
  reset command and by summarisation.
- **Web identity:** the server issues a random id on first visit, kept in a
  cookie. No sign-up. Limit: clearing the browser starts a new user. **(call)**
- **Conversation key:** `slack:<user id>` or `web:<issued id>`. Linking a Slack
  user and a web user is out of scope.
- **History is server-held on both channels.** The AG-UI adapter must run with
  server-managed history; the client-sent message list is not trusted. The spike
  verified that a forged client history is dropped. This is a permanent test.

### 2.6 Context management **(Guy)**

The full transcript is always stored and shown. What is sent to the model is
rebuilt per request:

- When the request exceeds a threshold, the oldest part is summarised by the
  model and the summary replaces it; the last K turns stay verbatim.
- If the summary call fails, fall back to a plain sliding window of whole turns
  and answer normally. A summary failure is never a conversation failure.
- Pending proposals live in code, not in the summary.
- Old tool results are replaced by a short placeholder.

Limit to document: summary *quality* cannot be checked by an ordinary test; that
needs an evaluation set ("with more time").

### 2.7 Search providers **(Guy: live search; provider choice open)**

```
tool -> catalog -> provider interface -> live provider
                                      -> cache (same query within N minutes)
                                      -> fallback inventory (quota exhausted or provider down)
```

- Every result carries its source: `live` or `fallback`. Fallback results are
  labelled to the user; a simulated price is never shown as a live one.
- The fallback inventory is generated by code (many cities and dates), built in
  milestone 1, so the core never depends on an external provider.
- Tests use recorded provider responses; they never call a live provider.
- Candidates seen so far: SerpApi (real prices, search only, small free quota),
  LetsFG (live search needs an account with a payment method; open sandbox with
  deterministic fake data), Duffel test mode (synthetic). Amadeus self-service
  closed in July 2026. **(open)** Guy is researching providers. For each: real or
  synthetic prices, free quota, hotels with coordinates.

### 2.8 Reliability

- **One error classifier** around the model call and tool calls. Each ending has
  a named stop code written to the run row: model unavailable, model timeout,
  step limit, tool failure, usage limit, unknown.
- **Each stop code maps to one user sentence** with a next step, rendered on both
  channels.
- **Run record:** written `queued` before work starts, then `running`, then
  `completed` or `failed`. On startup, any row still `running` is marked failed
  and the user is told.
- **Delivery failure** (posting to Slack fails): recorded; the answer stays in
  the history.
- **A failure switch** (config or a special message) triggers each failure on
  purpose, for the demo video.
- **Usage limits:** per-user and app-wide daily request caps, because the link is public.
- **Limits on a turn:** max steps and a deadline.
- **Web recovery:** if the SSE connection drops mid-turn, the run continues on
  the server; a reloaded page fetches history and run status.

### 2.9 Testing

Tests are few and tied to behaviour, run with a fake model and a temp database.
Real model calls are blocked in tests.

| Test | Brief requirement |
|---|---|
| Two users, two histories; neither sees the other | isolation |
| A follow-up runs a search using context from the previous message | follow-up context |
| A duplicate Slack event starts one run | duplicate events |
| A bad Slack signature is rejected | integration |
| Model failure -> clear sentence, run marked failed | failure handling |
| Tool failure -> returned to the model, user gets an explanation | failure handling |
| After a model turn there is a pending proposal and no new trip | no action without confirm |
| Confirm twice applies once; a stale button is rejected | action confirmation |
| Long conversation triggers a summary; summary failure does not break the reply | context |
| Forged client history on the AG-UI endpoint is dropped | isolation |
| Provider down -> fallback results, labelled | failure handling |
| Frontend reducer: pending -> running -> completed / failed | UI states |

Tests are labelled by the brief requirement they cover.

### 2.10 Clarifications after the builder check **(all calls)**

- **Shape of a trip.** A trip has an outbound flight leg, an optional return leg,
  and an optional hotel stay. A change or cancellation targets **one leg**. If
  the user says "change my flight" and the trip has two legs, the assistant asks
  which one. Cancelling a leg does not cancel the hotel.
- **Policy scope.** Rules are global: the same caps for every city and trip
  length. "Sent for manager review" is a terminal status in this build: the
  booking is recorded, nothing blocks, nothing auto-approves.
- **Provider interface.** Designed around our own domain types (`FlightOffer`,
  `HotelOffer`), not around any provider's shape. Each provider is an adapter
  that maps into them. Hotel coordinates are optional on `HotelOffer`: a hotel
  without them is listed but gets no map pin. The fallback inventory always has
  coordinates.
- **How a card travels.** A card is produced by code as the result of a search or
  propose tool, and stored with the assistant message as structured data next to
  a text version that always makes sense on its own. Web receives it in the turn
  stream and again from the history endpoint; Slack renders the same stored card
  to blocks. The model never writes card markup.
- **Reset.** "New conversation" clears only the chat context sent to the model.
  Trips, proposals and expenses stay. The seeded trip is created once, when the
  user is first seen.
- **Cookie.** Same-origin, `HttpOnly`, `Secure`, `SameSite=Lax`. A link opened in
  another browser (including Slack's in-app browser) is a different web user;
  documented as a limit.

---

## Part 3. Approaches, milestones, open items

### 3.1 Approaches considered

**Product.** (a) A policy-aware trip booker; (b) an assistant for changing an
existing trip; (c) trip approvals between employee and manager. Guy chose (a)+(b)
together as one trip lifecycle, with hotels and an expense link added. (c) was
dropped: it needs two people to try.

**Agent loop.** A hand-written loop over the SDK; the SDK tool runner; Managed
Agents; an agent framework. The designer first recommended a hand-written loop
(easiest to explain). Guy asked for a widely used standard and for an AG-UI
front end; a spike then confirmed Pydantic AI + AG-UI keeps server-held history,
runs the same agent from Slack, supports a fake model, and lets us keep our own
proposal store. Guy chose Pydantic AI + AG-UI. Cost: one more layer to explain.

**Storage.** In-memory; SQLite; Postgres. SQLite chosen: unique index and
transactions are needed for dedupe and atomic confirm; it is consistent with a
single process; Postgres pays off only with several instances.

**Background work.** In-process task vs external queue. In-process chosen with a
run record; a queue is the production path.

**Data.** Sample data only; live provider; both. Guy chose live search; the
fallback inventory stays as the safety net.

### 3.2 Milestones **(Guy: core first, local first; deploy before Slack)**

Guy's ordering principle: the project is an agent with a prompt and tools.
Build and understand that core first, locally; everything after it is a shell
around the core. Deployment waits until there is something worth deploying, but
happens before Slack, because Slack's Events API needs a public address.

After every milestone: a short walkthrough for Guy of what was built and how to check it.

| # | Built | Done when | Covers |
|---|---|---|---|
| 0 | The core, in a terminal: agent, instructions, two search tools over the fallback inventory, fake-model tests | Guy talks to the agent in a terminal, sees it call a tool, and can explain each file | req 4 |
| 1 | Memory: conversation store, the turn runner, conversation key per user | A follow-up works across two separate runs; two users are isolated; still terminal | req 3 |
| 2 | Web shell, local: FastAPI endpoint, React chat, history, loading / success / error states | The same conversation works in a local browser; two browsers are isolated | req 2 |
| 3 | First deploy to Render | The live link serves the web chat | live link |
| 4 | Slack: DM, instant ack, background run, dedupe, run records | The same conversation works in the bot; a duplicate event gives one reply | req 1 |
| 5 | Reliability: error classes, stop codes, failure switch, usage limits, summary with fallback | Each failure gives a clear sentence on both channels; tests pass | req 5 |
| 6 | Propose and confirm: trips, two-level policy, flight change and cancel, expenses, cards on both channels | Book a trip, change it, see the expense, on web and Slack | main enhancement |
| 7 | Submission material: README with the journey story, `.env.example`, video, "with more time" | A stranger can try it from the README alone | deliverables |
| | **Submission line: must be reached by Monday evening** | | |
| 8 | Live search: flight and hotel provider, cache, price re-check before confirm | Search returns live prices; provider failure falls back, labelled | real-system feel |
| 9 | Web experience: streamed progress, trip side panel, hotel map | "Searching flights..." in real time; hotels on a map | polish |

Milestones 8-9 only on Tuesday morning and only if 0-7 are green. Hotel-to-meeting
distance and attractions are out. Milestone 7 is repeated at the very end.

### 3.3 Open items

| Item | Why it matters | Owner |
|---|---|---|
| Submission deadline: target Monday 30 Nov 2026 evening, hard limit Tuesday 1 Dec afternoon **(Guy)** | Milestones 0-7 must be done by Monday evening. Milestones 8-9 only on Tuesday morning and only if 0-7 are green | settled |
| Search provider(s) for flights and hotels | Milestone 8 | Guy (researching) |
| Real Anthropic model not yet exercised (spike used a fake model) | First real run is milestone 1 | builder |
| Thin AG-UI client in React not verified; fallback is reading the SSE stream directly | Milestone 1 / 7 | builder |
| How outside reviewers reach the Slack bot (workspace invite link) not verified against Slack docs | Milestone 2 and the README access instructions | builder |
| Bolt Socket Mode for local development not verified | Developer convenience | builder |
| Render persistent-disk details and cost not verified | Milestone 0 | builder |
| Terms for showing third-party place data on a non-Google map | Only if Google place data is used (milestone 8) | builder |
| Exact policy numbers, change fee and refund rules | Milestone 4; simple fixed values | builder |

### 3.4 Left to the builder

Database schema details, exact prompt wording, card visual design, thresholds
(summary trigger, K turns, step limit, deadline, daily caps), the generated
fallback inventory, and the choice between plain SQL and a thin query library in
the repository layer.

### 3.5 Prior work reviewed

Three Navan take-home submissions and three travel-related repos were read.
Taken from them: prompts as files and honest "not measured" notes; a unique index
for dedupe and tests labelled by requirement; a "try it in two minutes" README,
confirm that bypasses the model, and usage caps; three ranked picks, price
re-check before confirm, and a source label; exposing only the tools needed;
resolving airport codes in code. The spike code in `spike/` is throwaway and
does not enter the product.
