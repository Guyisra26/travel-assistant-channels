import asyncio
from datetime import UTC, date, datetime

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

from app.assistant.agent import build_agent
from app.assistant.runner import APOLOGY, TOO_FAST, CardReady, Reply, Runner, ToolCalled
from app.assistant.tools import SECOND_SEARCH
from app.domain.policy import check_flight, check_hotel
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect
from tests.fakes import broken_model, scripted, slow_model

HOTEL_ARGS = {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"}
FLIGHT_ARGS = {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"}
ATLANTIS = {**HOTEL_ARGS, "city": "Atlantis"}


def flight_picks() -> list[dict]:
    """What search_flights returns for FLIGHT_ARGS: the catalog's own picks, dumped as the tool dumps them, for a user with no trips."""
    picks = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))
    assert picks  # otherwise comparing with them proves nothing
    return [{**pick.model_dump(mode="json"), "policy": check_flight(pick.offer).model_dump(), "booked": False} for pick in picks]


def hotel_picks() -> list[dict]:
    """What search_hotels returns for HOTEL_ARGS."""
    picks = Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))
    assert picks
    return [{**pick.model_dump(mode="json"), "policy": check_hotel(pick.offer).model_dump(), "booked": False} for pick in picks]


def make_runner(tmp_path, model, **options) -> Runner:
    return Runner(
        agent=build_agent(model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(FallbackProvider()),
        booking=booking_of(tmp_path),
        today=lambda: date(2026, 11, 29),
        **options,
    )


def booking_of(tmp_path) -> Booking:
    """The booking service over the runner's database, on its own connection, at a fixed time before the searched flights."""
    return Booking(Bookings(connect(tmp_path / "t.db")), now=lambda: datetime(2026, 11, 29, 10, tzinfo=UTC))


def stored(tmp_path) -> Conversations:
    """A separate connection to the runner's database, to check what it committed."""
    return Conversations(connect(tmp_path / "t.db"))


async def test_turn_reports_the_tool_call_and_returns_the_reply(tmp_path):
    runner = make_runner(tmp_path, scripted(ToolCallPart("search_hotels", HOTEL_ARGS), "done").model)
    seen = []
    reply = await runner.run_turn("slack:U1", "hotels in Berlin", seen.append)
    card = {"kind": "hotel_picks", "picks": hotel_picks()}
    assert [type(e) for e in seen] == [ToolCalled, CardReady]
    called, ready = seen
    assert (called.name, called.args) == ("search_hotels", HOTEL_ARGS)
    assert ready == CardReady(tool_call_id=called.id, card=card)
    assert reply == Reply("done", ok=True, cards=[card])


async def test_a_flight_search_returns_a_card_with_the_tools_own_picks(tmp_path):
    runner = make_runner(tmp_path, scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "Three picks.").model)
    reply = await runner.run_turn("slack:U1", "flights to Berlin on Dec 7")
    assert reply.cards == [{"kind": "flight_picks", "picks": flight_picks()}]


async def test_a_flight_search_that_finds_nothing_gives_the_model_an_empty_list_and_the_turn_ends_normally(tmp_path):
    class NoFlights(FallbackProvider):
        def search_flights(self, origins, destinations, day):
            return []

    script = scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "No flights that day. Try the 8th?")
    runner = Runner(
        agent=build_agent(script.model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(NoFlights()),
        booking=booking_of(tmp_path),
        today=lambda: date(2026, 11, 29),
    )
    reply = await runner.run_turn("web:u1", "flights to Berlin on Dec 7")
    assert reply == Reply("No flights that day. Try the 8th?", ok=True, cards=[{"kind": "flight_picks", "picks": []}])
    assert tool_results(tmp_path, "web:u1") == {"search_flights": []}
    assert "An empty list means no flights" in script.tool_descriptions_seen["search_flights"]


@pytest.mark.parametrize(
    "call",
    [
        ToolCallPart("search_hotels", ATLANTIS),  # the tool raises ModelRetry: its message is a string
        ToolCallPart("search_flights", {**FLIGHT_ARGS, "day": "not a date"}),  # bad arguments: a list of errors
    ],
    ids=["unknown location", "invalid arguments"],
)
async def test_a_rejected_tool_call_yields_no_card(tmp_path, call):
    runner = make_runner(tmp_path, scripted(call, "Which one did you mean?").model)
    seen = []
    reply = await runner.run_turn("slack:U1", "search", seen.append)
    assert [(type(e), e.name) for e in seen] == [(ToolCalled, call.tool_name)]  # called, and no CardReady
    assert reply == Reply("Which one did you mean?", ok=True, cards=[])


# One step of the trip per message: the outbound flight, then the return flight, then the hotel.
OUTBOUND = ToolCallPart("search_flights", FLIGHT_ARGS)
RETURN = ToolCallPart("search_flights", {"origin": "Berlin", "destination": "Tel Aviv", "day": "2026-12-09"})
HOTEL = ToolCallPart("search_hotels", HOTEL_ARGS)


def refusals_seen(script) -> list[str]:
    """What the model was shown for the tool calls that did not run, in its last request."""
    return [p.content for m in script.messages_seen[-1] if isinstance(m, ModelRequest) for p in m.parts
            if isinstance(p, ToolReturnPart) and p.outcome != "success"]


@pytest.mark.parametrize(
    "steps",
    [([OUTBOUND, RETURN],), ([OUTBOUND, RETURN, HOTEL],), (OUTBOUND, RETURN)],
    ids=["two at once", "three at once", "one after the other"],
)
async def test_only_the_first_search_of_a_turn_runs_and_the_turn_ends_normally(tmp_path, steps):
    script = scripted(*steps, "Which outbound flight?")
    seen = []
    reply = await make_runner(tmp_path, script.model).run_turn("web:u1", "out on the 7th, back on the 9th, and a hotel", seen.append)
    flights = {"kind": "flight_picks", "picks": flight_picks()}
    assert reply == Reply("Which outbound flight?", ok=True, cards=[flights])
    assert [e.card for e in seen if isinstance(e, CardReady)] == [flights]
    searches = sum(len(s) if isinstance(s, list) else 1 for s in steps)
    assert refusals_seen(script) == [SECOND_SEARCH] * (searches - 1)


def test_the_refusal_tells_the_model_what_to_do_next():
    assert "ask the user to choose one" in SECOND_SEARCH
    assert "search the next step only after they chose" in SECOND_SEARCH


async def test_each_turn_may_search_once(tmp_path):
    script = scripted(OUTBOUND, "Which outbound flight?", RETURN, "Which return flight?")
    runner = make_runner(tmp_path, script.model)
    first = await runner.run_turn("web:u1", "out on the 7th, back on the 9th")
    second = await runner.run_turn("web:u1", "the first one")
    assert [c["kind"] for c in first.cards] == [c["kind"] for c in second.cards] == ["flight_picks"]
    assert second.cards[0]["picks"][0]["offer"]["destination"] == "TLV"


@pytest.mark.parametrize(
    "wrong", [{**FLIGHT_ARGS, "destination": "Atlantis"}, {**FLIGHT_ARGS, "destination": "TLV"}], ids=["unknown city", "same city"]
)
async def test_a_search_sent_back_for_its_input_can_be_corrected_in_the_same_turn(tmp_path, wrong):
    script = scripted(ToolCallPart("search_flights", wrong), OUTBOUND, "Three picks.")
    reply = await make_runner(tmp_path, script.model).run_turn("web:u1", "flights to Berlin on Dec 7")
    assert reply == Reply("Three picks.", ok=True, cards=[{"kind": "flight_picks", "picks": flight_picks()}])
    assert SECOND_SEARCH not in refusals_seen(script)  # the corrected search ran; the first one did not count


async def test_tool_called_and_card_ready_carry_the_models_own_tool_call_id(tmp_path):
    runner = make_runner(tmp_path, scripted(ToolCallPart("search_flights", FLIGHT_ARGS), "Three picks.").model)
    seen = []
    await runner.run_turn("slack:U1", "flights to Berlin on Dec 7", seen.append)
    called, ready = seen
    # The id pydantic-ai gave the call, as saved in the model's context; not one made up by the runner.
    [saved_call] = [p for m in stored(tmp_path).context("slack:U1") if isinstance(m, ModelResponse) for p in m.parts
                    if isinstance(p, ToolCallPart)]
    assert called.id == ready.tool_call_id == saved_call.tool_call_id


async def test_a_failed_turn_returns_no_cards_even_after_a_successful_search(tmp_path):
    # A search succeeds, then the model keeps proposing an offer it never saw until the tool's retries run out.
    script = scripted(ToolCallPart("search_flights", FLIGHT_ARGS), ToolCallPart("propose_trip", {"hotel_offer_id": "made-up"}))
    seen = []
    reply = await make_runner(tmp_path, script.model).run_turn("slack:U1", "flights, and book that hotel", seen.append)
    assert any(isinstance(e, CardReady) for e in seen)  # the search did produce a card before the turn failed
    assert reply == Reply(APOLOGY, ok=False, cards=[])
    assert [m.cards for m in stored(tmp_path).history("slack:U1")] == [[], []]


async def test_follow_up_sees_the_previous_turn_even_after_a_restart(tmp_path):
    script = scripted("first reply", "second reply")
    await make_runner(tmp_path, script.model).run_turn("slack:U1", "hotels in Berlin")
    restarted = make_runner(tmp_path, script.model)  # a new Runner and a new DB connection
    reply = await restarted.run_turn("slack:U1", "and in Rome?")
    assert reply == Reply("second reply", ok=True)
    assert script.user_texts_seen[1] == ["hotels in Berlin", "and in Rome?"]


async def test_two_users_never_see_each_others_messages(tmp_path):
    script = scripted("a", "b", "c")
    runner = make_runner(tmp_path, script.model)
    await runner.run_turn("slack:ALICE", "alice secret plan")
    await runner.run_turn("web:bob", "bob question")
    await runner.run_turn("slack:ALICE", "alice again")
    assert script.user_texts_seen[1] == ["bob question"]
    assert script.user_texts_seen[2] == ["alice secret plan", "alice again"]


async def test_new_conversation_makes_the_model_forget(tmp_path):
    script = scripted("a", "b")
    runner = make_runner(tmp_path, script.model)
    await runner.run_turn("slack:U1", "old topic")
    runner.start_new_conversation("slack:U1")
    await runner.run_turn("slack:U1", "new topic")
    assert script.user_texts_seen[1] == ["new topic"]


async def test_a_successful_turn_shows_the_users_text_then_the_reply(tmp_path):
    await make_runner(tmp_path, scripted("three picks").model).run_turn("slack:U1", "hotels in Berlin")
    assert [(m.role, m.text, m.status) for m in stored(tmp_path).history("slack:U1")] == [
        ("user", "hotels in Berlin", "ok"),
        ("assistant", "three picks", "ok"),
    ]


async def test_a_failed_turn_is_shown_with_an_apology_but_kept_out_of_the_context(tmp_path):
    reply = await make_runner(tmp_path, broken_model()).run_turn("slack:U1", "this one fails")
    assert reply == Reply(APOLOGY, ok=False)
    store = stored(tmp_path)
    assert [(m.role, m.text, m.status) for m in store.history("slack:U1")] == [
        ("user", "this one fails", "ok"),
        ("assistant", APOLOGY, "error"),
    ]
    assert store.context("slack:U1") == []


async def test_the_model_never_sees_a_failed_turn(tmp_path):
    good = scripted("first reply", "third reply")
    await make_runner(tmp_path, good.model).run_turn("slack:U1", "hotels in Berlin")
    reply = await make_runner(tmp_path, broken_model()).run_turn("slack:U1", "this one fails")
    assert reply == Reply(APOLOGY, ok=False)
    await make_runner(tmp_path, good.model).run_turn("slack:U1", "and in Rome?")
    assert good.user_texts_seen[1] == ["hotels in Berlin", "and in Rome?"]


async def test_a_turn_that_takes_too_long_gets_the_apology_and_frees_the_conversation(tmp_path):
    runner = make_runner(tmp_path, slow_model(seconds=2, reply="back to normal"), turn_timeout=0.05)
    reply = await runner.run_turn("slack:U1", "this one hangs")
    assert reply == Reply(APOLOGY, ok=False)
    store = stored(tmp_path)
    assert [(m.role, m.text, m.status) for m in store.history("slack:U1")] == [
        ("user", "this one hangs", "ok"),
        ("assistant", APOLOGY, "error"),
    ]
    assert store.context("slack:U1") == []
    # The conversation's lock was released: the next turn runs.
    assert await runner.run_turn("slack:U1", "hello again") == Reply("back to normal", ok=True)


async def test_the_21st_turn_in_five_minutes_is_refused_without_calling_the_model(tmp_path):
    clock = [0.0]
    script = scripted("ok")
    runner = make_runner(tmp_path, script.model, now=lambda: clock[0])
    for n in range(20):
        assert (await runner.run_turn("slack:U1", f"message {n}")).ok
    store = stored(tmp_path)
    context = store.context("slack:U1")
    clock[0] = 299.9  # all 20 are still within the last five minutes
    assert await runner.run_turn("slack:U1", "one too many") == Reply(TOO_FAST, ok=False)
    assert len(script.messages_seen) == 20  # the model was not called
    assert [(m.role, m.text, m.status) for m in store.history("slack:U1")][-2:] == [
        ("user", "one too many", "ok"),
        ("assistant", TOO_FAST, "error"),
    ]
    assert store.context("slack:U1") == context
    assert (await runner.run_turn("slack:U2", "hi")).ok  # another conversation has its own count
    clock[0] = 300.0  # the first 20 are now five minutes old
    assert (await runner.run_turn("slack:U1", "calm again")).ok


async def test_two_rejected_tool_calls_in_a_row_do_not_end_the_conversation(tmp_path):
    atlantis = ToolCallPart("search_hotels", {**HOTEL_ARGS, "city": "Atlantis"})
    mars = ToolCallPart("search_hotels", {**HOTEL_ARGS, "city": "Mars"})
    runner = make_runner(tmp_path, scripted(atlantis, mars, "Which city did you mean?").model)
    assert await runner.run_turn("slack:U1", "hotels") == Reply("Which city did you mean?", ok=True)


async def test_two_messages_sent_at_once_are_answered_one_after_the_other(tmp_path):
    script = scripted("a", "b")
    runner = make_runner(tmp_path, script.model)
    await asyncio.gather(
        runner.run_turn("slack:U1", "first message"),
        runner.run_turn("slack:U1", "second message"),
    )
    # The second turn waited for the first, so it was shown the first turn's message too.
    assert script.user_texts_seen == [["first message"], ["first message", "second message"]]


def in_policy_hotel_id() -> str:
    """The id of a hotel pick that HOTEL_ARGS returns and the policy allows."""
    return next(p["offer"]["id"] for p in hotel_picks() if p["policy"]["level"] == "ok")


async def test_a_proposal_built_from_a_search_yields_a_trip_proposal_card_and_books_nothing(tmp_path):
    hotel_id = in_policy_hotel_id()
    script = scripted(
        ToolCallPart("search_hotels", HOTEL_ARGS),
        ToolCallPart("propose_trip", {"hotel_offer_id": hotel_id}),
        "Proposed. Please confirm.",
    )
    seen = []
    reply = await make_runner(tmp_path, script.model).run_turn("slack:U1", "book the best hotel", seen.append)
    assert [c["kind"] for c in reply.cards] == ["hotel_picks", "trip_proposal"]
    proposal = reply.cards[1]
    assert (proposal["status"], proposal["hotel"]["id"]) == ("pending", hotel_id)
    assert proposal in [e.card for e in seen if isinstance(e, CardReady)]
    assert stored(tmp_path).history("slack:U1")[-1].cards == reply.cards
    # Rule 2: a pending proposal, and no trip or expense.
    store = Bookings(connect(tmp_path / "t.db"))
    assert store.proposal("slack:U1", proposal["proposal_id"])["status"] == "pending"
    assert store.trips("slack:U1") == [] and store.expenses("slack:U1") == []


async def test_the_proposal_belongs_to_the_conversation_key_and_the_model_cannot_choose_another(tmp_path):
    hotel_id = in_policy_hotel_id()
    script = scripted(
        ToolCallPart("search_hotels", HOTEL_ARGS),
        ToolCallPart("propose_trip", {"hotel_offer_id": hotel_id, "user_id": "slack:EVE"}),  # not a parameter: rejected
        ToolCallPart("propose_trip", {"hotel_offer_id": hotel_id}),
        "Proposed.",
    )
    reply = await make_runner(tmp_path, script.model).run_turn("slack:U1", "book it")
    [proposal] = [c for c in reply.cards if c["kind"] == "trip_proposal"]
    booking = booking_of(tmp_path)
    assert booking.card("slack:U1", proposal["proposal_id"]) == proposal
    assert booking.card("slack:EVE", proposal["proposal_id"]) is None
    assert booking.state_for("slack:EVE") == ""
    # An offer shown to U1 cannot be proposed in another conversation either.
    other = scripted(ToolCallPart("propose_trip", {"hotel_offer_id": hotel_id}), "Let me search first.")
    reply = await make_runner(tmp_path, other.model).run_turn("slack:EVE", "book it")
    assert reply == Reply("Let me search first.", ok=True, cards=[])


async def test_after_a_confirm_the_next_turn_tells_the_model_the_current_state(tmp_path):
    script = scripted(
        ToolCallPart("search_hotels", HOTEL_ARGS),
        ToolCallPart("propose_trip", {"hotel_offer_id": in_policy_hotel_id()}),
        "Proposed.",
        "Your trip is booked.",
    )
    runner = make_runner(tmp_path, script.model)
    reply = await runner.run_turn("slack:U1", "book the hotel")
    [proposal] = [c for c in reply.cards if c["kind"] == "trip_proposal"]
    assert "Current state" not in (script.instructions_seen[0] or "")
    assert proposal["proposal_id"] in script.instructions_seen[-1]  # pending, by the end of the first turn
    trip = booking_of(tmp_path).confirm("slack:U1", proposal["proposal_id"]).trip
    await runner.run_turn("slack:U1", "is it booked?")
    last = script.instructions_seen[-1]
    assert "Current state (from the system, always trust this over the conversation):" in last
    assert f"Trip {trip.id}" in last and trip.confirmation_code in last and "Status: booked" in last


async def test_a_failed_turn_leaves_no_pending_proposal_behind(tmp_path):
    # The proposal is made, then the model keeps proposing an offer it never saw until the tool's retries run out.
    script = scripted(
        ToolCallPart("search_hotels", HOTEL_ARGS),
        "Which hotel?",
        ToolCallPart("propose_trip", {"hotel_offer_id": in_policy_hotel_id()}),
        ToolCallPart("propose_trip", {"hotel_offer_id": "made-up"}),
    )
    runner = make_runner(tmp_path, script.model)
    await runner.run_turn("web:u1", "hotels in Berlin")
    seen = []
    reply = await runner.run_turn("web:u1", "book the best one", seen.append)
    [proposal] = [e.card for e in seen if isinstance(e, CardReady) and e.card["kind"] == "trip_proposal"]
    assert reply == Reply(APOLOGY, ok=False, cards=[])
    # The user has no card to confirm it with, so it must not wait as pending.
    booking = booking_of(tmp_path)
    assert booking.card("web:u1", proposal["proposal_id"])["status"] == "cancelled"
    assert booking.newest_pending("web:u1") is None
    assert "Pending proposals" not in booking.state_for("web:u1")


async def test_a_failed_turn_still_gets_the_apology_when_cancelling_its_proposal_fails(tmp_path):
    class BrokenCancel(Booking):
        def cancel(self, user_id, proposal_id):
            raise RuntimeError("database is locked")

    script = scripted(
        ToolCallPart("search_hotels", HOTEL_ARGS),
        ToolCallPart("propose_trip", {"hotel_offer_id": in_policy_hotel_id()}),
        ToolCallPart("propose_trip", {"hotel_offer_id": "made-up"}),
    )
    runner = Runner(
        agent=build_agent(script.model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(FallbackProvider()),
        booking=BrokenCancel(Bookings(connect(tmp_path / "t.db")), now=lambda: datetime(2026, 11, 29, 10, tzinfo=UTC)),
        today=lambda: date(2026, 11, 29),
    )
    assert await runner.run_turn("web:u1", "book the best hotel") == Reply(APOLOGY, ok=False)
    assert [(m.text, m.status) for m in stored(tmp_path).history("web:u1")][-1] == (APOLOGY, "error")


async def test_tools_run_on_the_event_loop_thread_so_the_database_is_never_used_from_two_threads(tmp_path):
    # A real model may call two tools in one step. Tools that ran in worker threads
    # would then use the one SQLite connection at the same time, which fails.
    import threading

    threads = []

    class RecordingProvider(FallbackProvider):
        def search_hotels(self, city, check_in, check_out):
            threads.append(threading.get_ident())
            return super().search_hotels(city, check_in, check_out)

    runner = Runner(
        agent=build_agent(scripted(ToolCallPart("search_hotels", HOTEL_ARGS), "done").model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(RecordingProvider()),
        booking=booking_of(tmp_path),
        today=lambda: date(2026, 11, 29),
    )
    reply = await runner.run_turn("slack:U1", "hotels in Berlin")
    assert reply.ok
    assert threads == [threading.get_ident()]


async def test_a_flight_search_waits_for_its_provider_in_a_worker_thread_and_saves_its_offers_on_the_event_loop(tmp_path):
    # A live search can take seconds: on the event loop it would freeze every other web and Slack user meanwhile.
    import threading

    threads = {}

    class RecordingProvider(FallbackProvider):
        def search_flights(self, origins, destinations, day):
            threads["search"] = threading.get_ident()
            return super().search_flights(origins, destinations, day)

    class RecordingBooking(Booking):
        def remember_offers(self, user_id, offers):
            threads["save"] = threading.get_ident()
            super().remember_offers(user_id, offers)

    runner = Runner(
        agent=build_agent(scripted(OUTBOUND, "done").model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(RecordingProvider()),
        booking=RecordingBooking(Bookings(connect(tmp_path / "t.db")), now=lambda: datetime(2026, 11, 29, 10, tzinfo=UTC)),
        today=lambda: date(2026, 11, 29),
    )
    reply = await runner.run_turn("slack:U1", "flights to Berlin on Dec 7")
    assert reply.cards == [{"kind": "flight_picks", "picks": flight_picks()}]
    assert threads["search"] != threading.get_ident()
    assert threads["save"] == threading.get_ident()  # the database is only ever used from the event loop


# How the channel shows results, and how the user confirms

BUTTON = "To book, change or cancel a trip, the user clicks the Confirm button on the card."
TYPE_CONFIRM = "To book, change or cancel a trip, the user types `confirm`"


@pytest.mark.parametrize(
    ("key", "said", "not_said"),
    [("web:u1", BUTTON, TYPE_CONFIRM), ("slack:T1:U1", BUTTON, TYPE_CONFIRM), ("terminal:dana", TYPE_CONFIRM, BUTTON)],
)
async def test_the_model_is_told_how_its_channel_shows_results_and_books(tmp_path, key, said, not_said):
    script = scripted("hi")
    await make_runner(tmp_path, script.model).run_turn(key, "hello")
    [instructions] = script.instructions_seen
    assert said in instructions
    assert not_said not in instructions


# The user's trips and expenses


def tool_results(tmp_path, key: str) -> dict[str, object]:
    """What each tool returned in this conversation, as saved in the model's context."""
    return {
        p.tool_name: p.content for m in stored(tmp_path).context(key) if isinstance(m, ModelRequest)
        for p in m.parts if isinstance(p, ToolReturnPart)
    }


def book(booking: Booking, key: str, **offer_ids: str) -> str:
    """Propose and confirm a trip of these offers for this user. Returns its confirmation code."""
    catalog = Catalog(FallbackProvider())
    offers = [p.offer for p in catalog.flights("Tel Aviv", "Berlin", date(2026, 12, 7))]
    offers += [p.offer for p in catalog.hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))]
    booking.remember_offers(key, offers)
    return booking.confirm(key, booking.propose_trip(key, **offer_ids).proposal.id).trip.confirmation_code


MY_TRIPS, MY_EXPENSES = ToolCallPart("get_my_trips", {}), ToolCallPart("get_my_expenses", {})


async def test_with_nothing_booked_trips_and_expenses_are_empty_and_have_no_card(tmp_path):
    book(booking_of(tmp_path), "web:bob", hotel_offer_id=in_policy_hotel_id())  # someone else's trip
    reply = await make_runner(tmp_path, scripted(MY_TRIPS, MY_EXPENSES, "Nothing yet.").model).run_turn("web:u1", "my trips?")
    assert reply == Reply("Nothing yet.", ok=True, cards=[])
    assert tool_results(tmp_path, "web:u1") == {
        "get_my_trips": [], "get_my_expenses": {"expenses": [], "total_cents": 0, "currency": None},
    }


async def test_after_confirms_my_trips_and_expenses_show_this_users_rows_newest_trip_first(tmp_path):
    booking = booking_of(tmp_path)
    hotel = in_policy_hotel_id()
    flight = flight_picks()[0]["offer"]
    hotel_total = next(p["offer"]["total_cents"] for p in hotel_picks() if p["offer"]["id"] == hotel)
    bobs = book(booking, "web:bob", hotel_offer_id=hotel)
    older = book(booking, "web:u1", hotel_offer_id=hotel)
    newer = book(booking, "web:u1", flight_offer_id=flight["id"], hotel_offer_id=hotel)
    seen = []
    reply = await make_runner(tmp_path, scripted(MY_TRIPS, MY_EXPENSES, "Here they are.").model).run_turn(
        "web:u1", "my trips and expenses?", seen.append
    )
    trips_card, expenses_card = reply.cards
    assert [e.card for e in seen if isinstance(e, CardReady)] == reply.cards
    assert trips_card == {"kind": "trips", "trips": tool_results(tmp_path, "web:u1")["get_my_trips"]}
    assert [(t["confirmation_code"], t["status"], t["total_cents"]) for t in trips_card["trips"]] == [
        (newer, "booked", flight["price_cents"] + hotel_total), (older, "booked", hotel_total),
    ]
    assert trips_card["trips"][0]["outbound"] == flight and trips_card["trips"][0]["hotel"]["id"] == hotel
    assert expenses_card["kind"] == "expenses"
    assert [e["amount_cents"] for e in expenses_card["expenses"]] == [hotel_total, flight["price_cents"], hotel_total]
    assert (expenses_card["total_cents"], expenses_card["currency"]) == (flight["price_cents"] + 2 * hotel_total, "EUR")
    assert bobs not in repr(reply.cards)
    assert len({e["trip_id"] for e in expenses_card["expenses"]}) == 2


# Change a flight and cancel a trip


async def test_a_flight_change_and_a_cancellation_each_yield_a_proposal_card_and_change_nothing(tmp_path):
    booking = booking_of(tmp_path)
    book(booking, "web:u1", flight_offer_id=flight_picks()[0]["offer"]["id"])
    [trip] = booking.trips("web:u1")
    next_day = {**FLIGHT_ARGS, "day": "2026-12-08"}
    new_flight = Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 8))[0].offer
    script = scripted(
        ToolCallPart("search_flights", next_day),
        ToolCallPart("propose_trip_update", {"trip_id": trip["id"], "outbound_offer_id": new_flight.id}),
        ToolCallPart("propose_trip_cancellation", {"trip_id": trip["id"]}),
        "Confirm the one you want.",
    )
    seen = []
    reply = await make_runner(tmp_path, script.model).run_turn("web:u1", "move it a day, or cancel it", seen.append)
    picks, change, cancellation = reply.cards
    assert (picks["kind"], change["kind"], cancellation["kind"]) == ("flight_picks", "trip_proposal", "trip_proposal")
    assert (change["proposal_kind"], change["trip_id"], change["outbound"]["id"]) == ("flight_change", trip["id"], new_flight.id)
    assert (cancellation["proposal_kind"], cancellation["trip_id"]) == ("trip_cancellation", trip["id"])
    assert [e.card for e in seen if isinstance(e, CardReady)] == reply.cards
    assert booking.trips("web:u1") == [trip]  # nothing changed until the user confirms


async def test_each_tool_call_and_each_refusal_is_logged(tmp_path, caplog):
    caplog.set_level("INFO", logger="app.assistant.runner")
    runner = make_runner(tmp_path, scripted(ToolCallPart("search_hotels", ATLANTIS), "Which city?").model)
    await runner.run_turn("web:u1", "hotels in Atlantis")
    assert "tool_call conversation=web:u1 tool=search_hotels" in caplog.text
    assert "tool_refused conversation=web:u1 tool=search_hotels said=" in caplog.text and "Unknown location" in caplog.text
