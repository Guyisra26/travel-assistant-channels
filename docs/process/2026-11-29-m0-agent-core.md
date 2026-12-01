# Milestone 0: Agent Core in a Terminal - Implementation Plan

> **Historical document.** The work plan for the first milestone (the agent in a terminal), written for the coding agent that built it. Kept to show the process; the current description is the [README](../../README.md).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A travel agent Guy can talk to in a terminal: it calls two search tools over generated sample inventory and never invents a price.

**Architecture:** `assistant` (agent + tools) depends on `services` (catalog, provider, airports), which depends on `domain` (plain data types). No server, no database, no Slack, no web. The model is injected, so tests run with a fake model and no API key.

**Tech Stack:** Python 3.13, uv, `pydantic-ai-slim[anthropic,ag-ui]==2.77.0`, pytest. Model `anthropic:claude-opus-5-5`.

**Spec:** `docs/superpowers/specs/2026-11-29-travel-assistant-design.md` (sections 1.7, 2.2, 2.3, 2.7, 3.2 milestone 0).

## Global Constraints

- Dependencies point one way: `assistant -> services -> domain`. `domain` imports nothing from the other two.
- Money is integer cents plus a currency code (`EUR`). No floats for money.
- Every offer carries `source: "live" | "fallback"`. In this milestone it is always `"fallback"`.
- The model never produces a price. Every number in a reply comes from a tool result.
- City names are resolved to airport codes by code, never by the model.
- Search returns at most three ranked picks, each with a label and a reason.
- Model id comes from the `MODEL_ID` env var, default `anthropic:claude-opus-5-5`.
- Tests never call a real model: `pydantic_ai.models.ALLOW_MODEL_REQUESTS = False` in `conftest.py`.
- Instructions (the prompt) live in a file, not in a Python string.
- No secrets in the repo. `.env` is git-ignored; `.env.example` lists names only.
- Abstract interface only for the provider (live later, fallback now). Everything else: plain functions and classes.
- `spike/` is throwaway and is not imported by product code.

## Review Focus

1. A city the airport list does not know ("Atlantis") - the tool tells the model which input was unknown; the user gets a question, not a crash. (Task 2, Task 4)
2. A city with several airports ("London") - all of them are searched; results are merged. (Task 2, Task 3)
3. A date in the past, or check-out not after check-in - rejected with a message the model can act on. (Task 4)
4. Origin equals destination - rejected with a clear message. (Task 4)
5. The same query asked twice - identical results, so a follow-up refers to the same offers. (Task 3)

---

### Task 1: Project skeleton

**Files:**
- Create: `.gitignore`, `.env.example`, `backend/pyproject.toml`, `backend/app/__init__.py`, `backend/app/config.py`, `backend/tests/__init__.py`, `backend/tests/conftest.py`, `backend/tests/test_config.py`

**Interfaces:**
- Produces: `app.config.Settings` (frozen dataclass: `model_id: str`) and `app.config.load_settings() -> Settings`.

- [ ] **Step 1:** `git init` in the repo root. `.gitignore`: `.env`, `.venv/`, `__pycache__/`, `*.db`, `spike/.venv/`, `node_modules/`, `.pytest_cache/`.
- [ ] **Step 2:** `backend/pyproject.toml`: project `travel-assistant`, `requires-python = ">=3.13"`, deps `pydantic-ai-slim[anthropic,ag-ui]==2.77.0`, `python-dotenv`; dev deps `pytest`, `pytest-asyncio`; pytest `asyncio_mode = "auto"`, `pythonpath = ["."]`. Run `uv sync` in `backend/`.
- [ ] **Step 3:** `.env.example` with `ANTHROPIC_API_KEY=` and `MODEL_ID=anthropic:claude-opus-5-5`, each with a one-line comment.
- [ ] **Step 4: Failing test** `backend/tests/test_config.py`:

```python
def test_model_id_defaults_to_opus(monkeypatch):
    monkeypatch.delenv("MODEL_ID", raising=False)
    assert load_settings().model_id == "anthropic:claude-opus-5-5"

def test_model_id_comes_from_env(monkeypatch):
    monkeypatch.setenv("MODEL_ID", "anthropic:claude-haiku-5-5")
    assert load_settings().model_id == "anthropic:claude-haiku-5-5"
```

- [ ] **Step 5:** Implement `load_settings()`. `conftest.py` sets `models.ALLOW_MODEL_REQUESTS = False`.
- [ ] **Step 6:** `uv run pytest -q` -> 2 passed. Commit.

### Task 2: Domain types and airport resolution

**Files:**
- Create: `backend/app/domain/__init__.py`, `backend/app/domain/models.py`, `backend/app/services/__init__.py`, `backend/app/services/airports.py`, `backend/tests/test_airports.py`

**Interfaces:**
- Produces (all pydantic `BaseModel`, frozen):
  - `FlightOffer(id: str, origin: str, destination: str, depart_at: datetime, arrive_at: datetime, airline: str, flight_number: str, stops: int, cabin: Literal["economy","business"], price_cents: int, currency: str, source: Literal["live","fallback"])`
  - `HotelOffer(id: str, name: str, city: str, check_in: date, check_out: date, nightly_cents: int, total_cents: int, currency: str, rating: float, distance_to_center_km: float, lat: float | None, lng: float | None, source: Literal["live","fallback"])`
  - `Pick[OfferT](label: Literal["best_overall","most_convenient","cheapest"], reason: str, offer: OfferT)`
  - `Airport(code: str, city: str, country: str, lat: float, lng: float)`
- Produces: `airports.resolve(text: str) -> list[Airport]`, `airports.city_center(city: str) -> tuple[float, float]`, `class UnknownLocation(ValueError)` with attribute `text`.
- Built-in list: at least 20 cities, including Tel Aviv (TLV), Berlin (BER), London (LHR, LGW, STN), New York (JFK, EWR, LGA), Paris (CDG, ORY), Rome (FCO), Amsterdam (AMS), Madrid (MAD), Barcelona (BCN), Lisbon (LIS), Vienna (VIE), Zurich (ZRH), Munich (MUC), Frankfurt (FRA), Athens (ATH), Dubai (DXB), San Francisco (SFO), Boston (BOS), Chicago (ORD), Toronto (YYZ).

- [ ] **Step 1: Failing tests** `test_airports.py`:

```python
def test_city_name_resolves_case_insensitively():
    assert [a.code for a in resolve("berlin")] == ["BER"]

def test_code_resolves_to_itself():
    assert [a.code for a in resolve("TLV")] == ["TLV"]

def test_city_with_several_airports_returns_all():
    assert {a.code for a in resolve("London")} == {"LHR", "LGW", "STN"}

def test_unknown_location_names_the_input():
    with pytest.raises(UnknownLocation) as e:
        resolve("Atlantis")
    assert e.value.text == "Atlantis"

def test_blank_input_is_unknown():
    with pytest.raises(UnknownLocation):
        resolve("   ")
```

- [ ] **Step 2:** Run -> fail. Implement models and `airports.py` (matching trims and ignores case).
- [ ] **Step 3:** Run -> pass. Commit.

### Task 3: Fallback provider and catalog

**Files:**
- Create: `backend/app/services/providers/__init__.py`, `backend/app/services/providers/base.py`, `backend/app/services/providers/fallback.py`, `backend/app/services/catalog.py`, `backend/tests/test_catalog.py`

**Interfaces:**
- Consumes: Task 2 types and `airports`.
- Produces:
  - `class SearchProvider(Protocol)`: `search_flights(origin: str, destination: str, day: date) -> list[FlightOffer]` (airport codes), `search_hotels(city: str, check_in: date, check_out: date) -> list[HotelOffer]`.
  - `class FallbackProvider` implementing it. Deterministic: seeded on the query arguments, so equal queries give equal offers. 6-10 flights per route and day, 6-10 hotels per city. Prices plausible (flights 80-900 EUR by distance; hotels 70-320 EUR per night). Hotel coordinates within ~4 km of `city_center`. `source="fallback"`.
  - `class Catalog(provider: SearchProvider)`: `flights(origin_text: str, destination_text: str, day: date) -> list[Pick[FlightOffer]]`, `hotels(city_text: str, check_in: date, check_out: date) -> list[Pick[HotelOffer]]`.
- Ranking: `cheapest` = lowest price. `most_convenient` = flights: fewest stops, then shortest duration; hotels: smallest `distance_to_center_km`. `best_overall` = best combined rank of price and convenience. Picks are three **distinct** offers: when one offer wins two labels it keeps the first in the order best_overall, most_convenient, cheapest, and the next-best takes the other. Fewer than three offers -> fewer picks. `reason` is one short sentence built by code from the offer's numbers.
- `Catalog.flights` resolves both texts, searches every airport pair, merges, then ranks.

- [ ] **Step 1: Failing tests** `test_catalog.py` (fixture `catalog = Catalog(FallbackProvider())`, `DAY = date(2026, 12, 7)`):

```python
def test_same_query_twice_gives_identical_picks(catalog):
    assert catalog.flights("Tel Aviv", "Berlin", DAY) == catalog.flights("Tel Aviv", "Berlin", DAY)

def test_three_distinct_labelled_picks(catalog):
    picks = catalog.flights("Tel Aviv", "Berlin", DAY)
    assert [p.label for p in picks] == ["best_overall", "most_convenient", "cheapest"]
    assert len({p.offer.id for p in picks}) == 3

def test_no_offer_is_cheaper_than_the_cheapest_or_already_picked(catalog):
    picks = catalog.hotels("Berlin", DAY, date(2026, 12, 9))
    all_offers = FallbackProvider().search_hotels("Berlin", DAY, date(2026, 12, 9))
    picked_before = {p.offer.id for p in picks[:2]}
    cheapest = picks[2].offer
    assert all(o.total_cents >= cheapest.total_cents for o in all_offers if o.id not in picked_before)

def test_every_offer_is_marked_fallback_and_priced_in_cents(catalog):
    for p in catalog.flights("Tel Aviv", "Berlin", DAY):
        assert p.offer.source == "fallback" and isinstance(p.offer.price_cents, int) and p.reason

def test_hotel_total_is_nightly_times_nights(catalog):
    for p in catalog.hotels("Berlin", DAY, date(2026, 12, 9)):
        assert p.offer.total_cents == p.offer.nightly_cents * 2 and p.offer.lat is not None

def test_city_with_several_airports_searches_all(catalog):
    picks = catalog.flights("London", "Berlin", DAY)
    assert picks and all(p.offer.origin in {"LHR", "LGW", "STN"} for p in picks)

def test_unknown_city_raises(catalog):
    with pytest.raises(UnknownLocation):
        catalog.hotels("Atlantis", DAY, date(2026, 12, 9))
```

- [ ] **Step 2:** Run -> fail. Implement provider and catalog.
- [ ] **Step 3:** Run -> pass. Commit.

### Task 4: The agent and its two tools

**Files:**
- Create: `backend/app/assistant/__init__.py`, `backend/app/assistant/deps.py`, `backend/app/assistant/prompts/instructions.md`, `backend/app/assistant/tools.py`, `backend/app/assistant/agent.py`, `backend/tests/fakes.py`, `backend/tests/test_agent.py`

**Interfaces:**
- Consumes: `Catalog`, `Pick`, `UnknownLocation`, `load_settings`.
- Produces:
  - `@dataclass Deps(user_id: str, catalog: Catalog, today: date)`
  - `tools.search_flights(ctx: RunContext[Deps], origin: str, destination: str, day: date) -> list[dict]`
  - `tools.search_hotels(ctx: RunContext[Deps], city: str, check_in: date, check_out: date) -> list[dict]`
  - `agent.build_agent(model: Model | str | None = None) -> Agent[Deps, str]`; `None` means `load_settings().model_id`. Registers exactly the two tools above.
  - `tests/fakes.py`: `scripted(*steps) -> FunctionModel`, where each step is either a `ToolCallPart` or a text string, played in order, one per model request; supports streaming.
- Tool results are the picks as plain dicts (`model_dump(mode="json")`).
- Invalid input raises `pydantic_ai.ModelRetry` with a message the model can act on. Exact messages:
  - unknown location: `Unknown location: "<text>". Ask the user which city or airport they mean.`
  - past date: `<field> <date> is in the past (today is <today>). Ask the user for a future date.`
  - same origin and destination: `Origin and destination are the same. Ask the user where they are travelling to.`
  - check-out not after check-in: `check_out must be after check_in. Ask the user for the dates.`
- `instructions.md` states, in short plain sentences: you are a business-travel assistant; use the tools for every flight, hotel and price; never state a price that did not come from a tool result; ask one clarifying question when the destination or dates are missing; present the three picks with their labels and reasons; you cannot book anything yet. Today's date is supplied at run time through an agent instructions function reading `ctx.deps.today`.

- [ ] **Step 1: Failing tests** `test_agent.py` (`deps = Deps("u1", Catalog(FallbackProvider()), date(2026, 11, 29))`):

```python
async def test_agent_exposes_exactly_two_tools():
    # run once with a model that records AgentInfo.function_tools
    assert tool_names == {"search_flights", "search_hotels"}

async def test_model_calls_search_hotels_and_gets_three_fallback_picks():
    model = scripted(ToolCallPart("search_hotels", {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"}), "done")
    result = await build_agent(model).run("hotels in Berlin", deps=deps)
    returned = tool_returns(result)[0].content
    assert len(returned) == 3 and all(p["offer"]["source"] == "fallback" for p in returned)
    assert result.output == "done"

async def test_unknown_city_is_sent_back_to_the_model_not_raised():
    model = scripted(ToolCallPart("search_hotels", {"city": "Atlantis", "check_in": "2026-12-07", "check_out": "2026-12-09"}), "Which city did you mean?")
    result = await build_agent(model).run("hotels in Atlantis", deps=deps)
    assert 'Unknown location: "Atlantis"' in retry_prompts(result)[0]
    assert result.output == "Which city did you mean?"

async def test_past_date_is_rejected():
    ... search_flights TLV -> BER on 2026-11-01 ...
    assert "is in the past" in retry_prompts(result)[0]

async def test_same_origin_and_destination_is_rejected():
    assert "Origin and destination are the same" in retry_prompts(result)[0]

async def test_checkout_before_checkin_is_rejected():
    assert "check_out must be after check_in" in retry_prompts(result)[0]
```

`tool_returns` and `retry_prompts` are small helpers in the test file that scan `result.all_messages()`.

- [ ] **Step 2:** Run -> fail. Implement `deps.py`, `tools.py`, `instructions.md`, `agent.py`, `fakes.py`.
- [ ] **Step 3:** Run -> pass. Commit.

### Task 5: Terminal chat

**Files:**
- Create: `backend/app/chat.py`, `backend/README.md`
- Test: `backend/tests/test_chat.py`

**Interfaces:**
- Consumes: `build_agent`, `Deps`, `Catalog`, `FallbackProvider`.
- Produces: `async chat.run_turn(agent, deps, text: str, history: list[ModelMessage], on_tool: Callable[[str, dict], None]) -> tuple[str, list[ModelMessage]]` - runs one turn with the given history, calls `on_tool(name, args)` when a tool call starts, returns the reply and the new full history. `python -m app.chat` loads `.env`, loops on input, prints `[tool] name(args)` lines and the reply, keeps history in memory, exits on `exit` or EOF. A missing `ANTHROPIC_API_KEY` prints one line saying which variable to set and exits with code 1.

- [ ] **Step 1: Failing tests** `test_chat.py`:

```python
async def test_run_turn_reports_the_tool_call_and_returns_the_reply():
    seen = []
    reply, history = await run_turn(agent, deps, "hotels in Berlin", [], lambda n, a: seen.append((n, a)))
    assert seen == [("search_hotels", {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"})]
    assert reply == "done" and history

async def test_second_turn_is_sent_with_the_first_turns_history():
    # model records the user texts it was shown on each request
    assert "hotels in Berlin" in shown_on_second_turn
```

- [ ] **Step 2:** Run -> fail. Implement `chat.py`.
- [ ] **Step 3:** Run -> pass. `backend/README.md`: how to install, run tests, run the chat (3 commands).
- [ ] **Step 4:** Manual check with the real model (needs Guy's key in `.env`): `uv run python -m app.chat`, ask "hotels in Berlin next Monday for two nights", confirm a `[tool]` line and three picks. Commit.
