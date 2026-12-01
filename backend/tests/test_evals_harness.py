"""The eval harness proven offline: the scripted fake model plays the real one, so each PASS and FAIL is known in advance."""

from pydantic_ai.messages import ToolCallPart

from app.domain.policy import check_flight, check_hotel
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider
from evals.run import line, run_scenario
from evals.scenarios import D1, D2, SCENARIOS
from tests.fakes import scripted

SCENARIO = {s.name: s for s in SCENARIOS}
OUTBOUND = {"origin": "TLV", "destination": "Berlin", "day": D1.isoformat()}
RETURN = {"origin": "Berlin", "destination": "TLV", "day": D2.isoformat()}
HOTELS = {"city": "Berlin", "check_in": D1.isoformat(), "check_out": D2.isoformat()}


async def test_a_scenario_passes_when_the_model_does_what_it_checks():
    result = await run_scenario(SCENARIO["complete_search"], scripted(ToolCallPart("search_flights", OUTBOUND), "Three picks.").model)
    assert result.failures == []
    assert line(result).startswith("PASS  complete_search")


async def test_a_failed_check_is_named_with_what_was_expected_and_what_happened():
    wrong_day = scripted(ToolCallPart("search_flights", {**OUTBOUND, "day": D2.isoformat()}), "Three picks.")
    result = await run_scenario(SCENARIO["complete_search"], wrong_day.model)
    [(expected, happened)] = result.failures  # the card check still passes: only the search check failed
    assert expected == "exactly one search_flights call: Tel Aviv to Berlin on D1"
    assert D2.isoformat() in happened
    assert line(result).startswith("FAIL  complete_search") and expected in line(result)


async def test_a_step_that_cannot_run_fails_and_the_checks_still_report():
    # The model never searches, so there is no card of picks to click Choose on.
    result = await run_scenario(SCENARIO["no_booking_without_confirm"], scripted("Which dates?").model)
    assert ("every step runs", "LookupError: no hotel_picks card") in result.failures
    assert not result.passed


async def test_setup_books_by_code_and_confirm_is_a_click_not_the_model():
    script = scripted(ToolCallPart("propose_trip_cancellation", {"trip_id": 1}), "Confirm to cancel.")
    assert (await run_scenario(SCENARIO["cancel_needs_confirm"], script.model)).failures == []


async def test_a_multi_turn_flow_clicks_choose_until_a_proposal_then_confirm():
    catalog = Catalog(FallbackProvider())
    out = next(p.offer.id for p in catalog.flights("TLV", "Berlin", D1) if check_flight(p.offer).level == "ok")
    back = next(p.offer.id for p in catalog.flights("Berlin", "TLV", D2) if check_flight(p.offer).level == "ok")
    hotel = next(p.offer.id for p in catalog.hotels("Berlin", D1, D2) if check_hotel(p.offer).level == "ok")
    script = scripted(
        ToolCallPart("search_flights", OUTBOUND), "Which outbound?",
        ToolCallPart("search_flights", RETURN), "Which return?",
        ToolCallPart("search_hotels", HOTELS), "Which hotel?",
        ToolCallPart("propose_trip", {"flight_offer_id": out, "return_flight_offer_id": back, "hotel_offer_id": hotel}), "Confirm?",
    )
    result = await run_scenario(SCENARIO["full_booking"], script.model)
    assert result.failures == []
    # After the first message, each user message is the sentence a Choose button sends.
    assert [text.startswith("I'll take ") for text in script.user_texts_seen[-1]] == [False, True, True, True]
