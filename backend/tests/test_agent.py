from datetime import UTC, date, datetime

import pytest
from pydantic_ai.messages import RetryPromptPart, ToolCallPart, ToolReturnPart

from app.assistant.agent import build_agent
from app.assistant.deps import Deps
from app.domain.models import FlightOffer, HotelOffer, Trip
from app.domain.policy import check_flight, check_hotel
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from app.storage.bookings import Bookings
from app.storage.db import connect
from tests.fakes import scripted

TODAY = date(2026, 11, 29)
NOW = datetime(2026, 11, 29, 10, tzinfo=UTC)


def deps(booking: Booking | None = None) -> Deps:
    booking = booking or Booking(Bookings(connect(":memory:")), now=lambda: NOW)
    return Deps(user_id="u1", channel="web", catalog=Catalog(FallbackProvider()), booking=booking, today=TODAY)


def tool_returns(result) -> list[ToolReturnPart]:
    """Tool results that succeeded."""
    return [p for m in result.all_messages() for p in m.parts
            if isinstance(p, ToolReturnPart) and p.outcome != "retried"]


def retry_prompts(result) -> list[str]:
    """Messages a tool sent back to the model because its input was rejected.

    In this library version a rejected call comes back as a tool return whose
    outcome is "retried" (older versions used a separate RetryPromptPart).
    """
    return [str(p.content) for m in result.all_messages() for p in m.parts
            if isinstance(p, RetryPromptPart) or (isinstance(p, ToolReturnPart) and p.outcome == "retried")]


HOTELS_BERLIN = ToolCallPart("search_hotels", {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2026-12-09"})


async def test_agent_exposes_exactly_seven_tools_and_none_executes():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    assert script.tool_names_seen == {
        "search_flights", "search_hotels", "propose_trip", "propose_trip_update", "propose_trip_cancellation",
        "get_my_trips", "get_my_expenses",
    }
    # The user is never an argument: the two read tools take none at all.
    assert script.tool_schemas_seen["get_my_trips"]["properties"] == {}
    assert script.tool_schemas_seen["get_my_expenses"]["properties"] == {}


async def test_propose_trip_takes_offer_ids_and_a_reason_and_no_user():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    schema = script.tool_schemas_seen["propose_trip"]
    assert set(schema["properties"]) == {"flight_offer_id", "return_flight_offer_id", "hotel_offer_id", "business_reason"}
    assert schema.get("additionalProperties") is False
    assert "does not book" in script.tool_descriptions_seen["propose_trip"]


async def test_change_and_cancel_take_a_trip_id_and_no_user_and_change_nothing_themselves():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    change, cancel = script.tool_schemas_seen["propose_trip_update"], script.tool_schemas_seen["propose_trip_cancellation"]
    assert set(change["properties"]) == {"trip_id", "outbound_offer_id", "return_flight_offer_id", "hotel_offer_id", "business_reason"}
    assert change["required"] == ["trip_id"]
    assert set(cancel["properties"]) == {"trip_id"}
    for name in ("propose_trip_update", "propose_trip_cancellation"):
        assert "until the user confirms" in script.tool_descriptions_seen[name]
    assert "whole trip" in script.tool_descriptions_seen["propose_trip_cancellation"]
    for words in ("adds", "replaces", "several", "same call", "search_flights", "search_hotels", "exactly", "whole trip",
                  "proposed", "needs_reason", "blocked"):
        assert words in script.tool_descriptions_seen["propose_trip_update"]


async def test_the_instructions_say_how_to_change_or_add_to_a_trip():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    text = script.instructions_seen[0]
    assert "propose_trip_update" in text and "propose_flight_change" not in text
    assert "separate" in text and "whole trip" in text
    assert "One search per message" in text
    assert "ONE propose_trip_update" in text and "half-updated" in text and '"booked": true' in text


@pytest.mark.parametrize(
    "call",
    [ToolCallPart("propose_trip_update", {"trip_id": 99, "outbound_offer_id": "FL-X"}),
     ToolCallPart("propose_trip_cancellation", {"trip_id": 99})],
)
async def test_a_trip_id_the_user_does_not_have_is_sent_back_to_the_model(call):
    result = await build_agent(scripted(call, "Which trip?").model).run("change it", deps=deps())
    assert "get_my_trips" in retry_prompts(result)[0]
    assert result.output == "Which trip?"


async def test_model_is_told_todays_date():
    script = scripted("hello")
    await build_agent(script.model).run("hi", deps=deps())
    assert "2026-11-29" in script.instructions_seen[0]


async def test_model_calls_search_hotels_and_gets_three_fallback_picks():
    script = scripted(HOTELS_BERLIN, "done")
    result = await build_agent(script.model).run("hotels in Berlin", deps=deps())
    returned = tool_returns(result)[0].content
    assert len(returned) == 3
    assert all(p["offer"]["source"] == "fallback" for p in returned)
    assert returned[0]["label"] == "best_overall"
    assert result.output == "done"


async def test_model_calls_search_flights_and_gets_picks():
    call = ToolCallPart("search_flights", {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"})
    result = await build_agent(scripted(call, "done").model).run("flights", deps=deps())
    returned = tool_returns(result)[0].content
    assert len(returned) == 3 and returned[0]["offer"]["destination"] == "BER"
    for pick in returned:  # the card shows each flight's duration without working it out
        offer = FlightOffer.model_validate(pick["offer"])
        assert pick["offer"]["duration_minutes"] == (offer.arrive_at - offer.depart_at).total_seconds() // 60


async def test_each_pick_carries_the_policy_code_decided():
    flights = ToolCallPart("search_flights", {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"})
    flight_picks, hotel_picks = [  # one search per turn, so one run each
        tool_returns(await build_agent(scripted(call, "done").model).run("search", deps=deps()))[0].content
        for call in (flights, HOTELS_BERLIN)
    ]
    for pick in flight_picks:
        assert set(pick) == {"label", "reason", "offer", "policy", "booked"}
        assert pick["policy"] == check_flight(FlightOffer.model_validate(pick["offer"])).model_dump()
    for pick in hotel_picks:
        assert pick["policy"] == check_hotel(HotelOffer.model_validate(pick["offer"])).model_dump()
    # The Berlin picks include one above the nightly cap, so a soft result is really there.
    assert {p["policy"]["level"] for p in hotel_picks} == {"ok", "soft"}
    soft = next(p["policy"] for p in hotel_picks if p["policy"]["level"] == "soft")
    assert soft["rule"] == "hotel_nightly_cap" and "€200" in soft["message"]


async def test_searched_offers_can_be_proposed_and_nothing_is_booked():
    booking = Booking(Bookings(connect(":memory:")), now=lambda: NOW)
    script = scripted(HOTELS_BERLIN, "searched")
    await build_agent(script.model).run("hotels", deps=deps(booking))
    [hotel_id] = [p.offer.id for p in Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))
                  if p.label == "best_overall"]
    propose = ToolCallPart("propose_trip", {"hotel_offer_id": hotel_id})
    result = await build_agent(scripted(propose, "Please confirm.").model).run("book it", deps=deps(booking))
    returned = tool_returns(result)[0].content
    assert returned["status"] == "proposed"
    card = returned["proposal"]
    assert (card["kind"], card["status"], card["hotel"]["id"]) == ("trip_proposal", "pending", hotel_id)
    assert booking.state_for("u1").startswith("Pending proposals")  # a proposal, and no trip


async def test_a_pick_already_on_one_of_the_users_trips_is_marked_booked_and_no_other_is():
    booking = Booking(Bookings(connect(":memory:")), now=lambda: NOW)
    flights = [p.offer for p in Catalog(FallbackProvider()).flights("Tel Aviv", "Berlin", date(2026, 12, 7))]
    hotels = [p.offer for p in Catalog(FallbackProvider()).hotels("Berlin", date(2026, 12, 7), date(2026, 12, 9))]
    flight, hotel = (next(o for o in offers if check(o).level == "ok") for offers, check in ((flights, check_flight), (hotels, check_hotel)))
    searches = (ToolCallPart("search_flights", {"origin": "Tel Aviv", "destination": "Berlin", "day": "2026-12-07"}), HOTELS_BERLIN)

    async def marked() -> list[list[bool]]:  # one search per turn, so one run each
        runs = [await build_agent(scripted(call, "done").model).run("search", deps=deps(booking)) for call in searches]
        return [[p["booked"] for p in tool_returns(run)[0].content] for run in runs]

    def book(user: str) -> Trip:
        booking.remember_offers(user, [flight, hotel])
        return booking.confirm(user, booking.propose_trip(user, flight_offer_id=flight.id, hotel_offer_id=hotel.id).proposal.id).trip

    nothing = [[False] * len(flights), [False] * len(hotels)]
    book("u2")
    assert await marked() == nothing  # another user's trip is not this user's
    trip = book("u1")
    assert await marked() == [[o.id == flight.id for o in flights], [o.id == hotel.id for o in hotels]]
    booking.confirm("u1", booking.propose_trip_cancellation("u1", trip.id).proposal.id)
    assert await marked() == nothing  # a cancelled trip has nothing on it


async def test_an_out_of_policy_proposal_asks_for_a_reason_or_is_blocked():
    booking = Booking(Bookings(connect(":memory:")), now=lambda: NOW)
    pricey = HotelOffer(id="H-PRICEY", name="Grand", city="Berlin", check_in=date(2026, 12, 7), check_out=date(2026, 12, 8),
                        nightly_cents=30_000, total_cents=30_000, currency="EUR", rating=4.8, distance_to_center_km=0.2,
                        lat=None, lng=None, source="fallback")
    business = FlightOffer(id="F-BIZ", origin="TLV", destination="BER", depart_at="2026-12-07T08:00:00",
                           arrive_at="2026-12-07T12:00:00", airline="El Al", flight_number="LY 1", stops=0,
                           cabin="business", price_cents=90_000, currency="EUR", source="fallback")
    booking.remember_offers("u1", [pricey, business])
    calls = (ToolCallPart("propose_trip", {"hotel_offer_id": "H-PRICEY"}),
             ToolCallPart("propose_trip", {"flight_offer_id": "F-BIZ", "business_reason": "I like legroom"}))
    result = await build_agent(scripted(*calls, "done").model).run("book", deps=deps(booking))
    needs_reason, blocked = (r.content for r in tool_returns(result))
    assert needs_reason == {
        "status": "needs_reason",
        "violations": [{"rule": "hotel_nightly_cap", "message": "Hotels are capped at €200 a night; this one is €300 a night."}],
        "next": "Ask the user for a business reason, then call propose_trip again with business_reason.",
    }
    assert blocked["status"] == "blocked"
    assert [v["rule"] for v in blocked["violations"]] == ["economy_only"]  # hard wins over the price cap
    assert blocked["next"] == "Tell the user which rule blocks this and offer an in-policy alternative."
    assert booking.state_for("u1") == ""


async def test_an_offer_id_never_shown_is_sent_back_to_the_model():
    propose = ToolCallPart("propose_trip", {"flight_offer_id": "FL-INVENTED"})
    result = await build_agent(scripted(propose, "Let me search first.").model).run("book", deps=deps())
    assert "Search again and use an id from the results." in retry_prompts(result)[0]
    assert result.output == "Let me search first."


async def test_unknown_city_is_sent_back_to_the_model_not_raised():
    call = ToolCallPart("search_hotels", {"city": "Atlantis", "check_in": "2026-12-07", "check_out": "2026-12-09"})
    result = await build_agent(scripted(call, "Which city did you mean?").model).run("hotels in Atlantis", deps=deps())
    assert 'Unknown location: "Atlantis"' in retry_prompts(result)[0]
    assert "is not a city or airport code we know. Ask the user which city or airport they mean." in retry_prompts(result)[0]
    assert result.output == "Which city did you mean?"


async def test_past_date_is_rejected():
    call = ToolCallPart("search_flights", {"origin": "TLV", "destination": "BER", "day": "2026-11-01"})
    result = await build_agent(scripted(call, "When?").model).run("flights", deps=deps())
    assert "is in the past" in retry_prompts(result)[0]


async def test_same_origin_and_destination_is_rejected():
    call = ToolCallPart("search_flights", {"origin": "Berlin", "destination": "BER", "day": "2026-12-07"})
    result = await build_agent(scripted(call, "Where to?").model).run("flights", deps=deps())
    assert "Origin and destination are the same" in retry_prompts(result)[0]


async def test_a_stay_over_30_nights_is_rejected():
    call = ToolCallPart("search_hotels", {"city": "Berlin", "check_in": "2026-12-07", "check_out": "2027-01-07"})
    result = await build_agent(scripted(call, "Shorter?").model).run("hotels", deps=deps())
    assert "at most 30 nights" in retry_prompts(result)[0]


async def test_checkout_before_checkin_is_rejected():
    call = ToolCallPart("search_hotels", {"city": "Berlin", "check_in": "2026-12-09", "check_out": "2026-12-07"})
    result = await build_agent(scripted(call, "Which dates?").model).run("hotels", deps=deps())
    assert "check_out must be after check_in" in retry_prompts(result)[0]
