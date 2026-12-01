"""Add a missing flight or hotel to a booked trip, change its hotel, or update several items in one proposal."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from app.domain.models import Trip, TripChange, TripPlan
from app.services.booking import Booking
from app.services.trip_rules import BookingError
from app.services.trip_text import trip_title
from app.storage.db import connect
from tests.booking_helpers import (
    ALICE, ARG, BACK, BACKWARDS_HOTEL, BUSINESS, CHEAPER_OUT, EARLY_BACK, EARLY_HOTEL, FROM_ROME, GONE, HOTEL, LANDING_BACK, LATE_HOTEL,
    LATE_OUT, LONG_HOTEL, MONTH_HOTEL, OTHER_HOTEL, OUT, PRICEY_HOTEL, ROME, ROME_HOTEL, USD_HOTEL, USD_OUT, book_round_trip, booking,
    clock, flight, store,
)

# Add a missing flight or hotel to a booked trip, or change its hotel

ROUND = {"flight_offer_id": OUT.id, "return_flight_offer_id": BACK.id}
ROUND_WITH_HOTEL = {**ROUND, "hotel_offer_id": HOTEL.id}
FIELD = {"outbound": "outbound", "return": "return_flight", "hotel": "hotel"}


def book(booking: Booking, **ids) -> Trip:
    return booking.confirm(ALICE, booking.propose_trip(ALICE, **ids).proposal.id).trip


def test_a_missing_return_flight_is_only_proposed_then_confirm_adds_it_to_the_same_trip(booking, store):
    trip = book(booking, flight_offer_id=OUT.id)
    outcome = booking.propose_trip_update(ALICE, trip.id, return_flight_offer_id=BACK.id)
    proposal = outcome.proposal
    assert (outcome.status, proposal.kind, proposal.trip_id, proposal.total_cents) == ("proposed", "flight_change", trip.id, 39_000)
    assert proposal.changes == [TripChange(item="return", previous=None)]
    assert proposal.plan == trip.plan.model_copy(update={"return_flight": BACK})
    assert store.trip(ALICE, trip.id)["total_cents"] == 21_000 and len(store.expenses(ALICE)) == 1  # proposing adds nothing
    done = booking.confirm(ALICE, proposal.id)
    assert (done.trip.id, done.trip.status, done.trip.total_cents, done.trip.confirmation_code) == (trip.id, "booked", 39_000, trip.confirmation_code)
    assert (done.trip.plan.outbound, done.trip.plan.return_flight) == (OUT, BACK)
    assert done.message == "Your return flight is added. The new trip total is €390 (+€180). It's a simulated change, so nothing was charged."
    assert [(e["trip_id"], e["description"], e["amount_cents"]) for e in store.expenses(ALICE)][1:] == [(trip.id, "Added flight BER-TLV", 18_000)]
    assert [t["id"] for t in store.trips(ALICE)] == [trip.id]  # no new trip


@pytest.mark.parametrize(
    ("booked", "item", "offer", "total", "message", "expense"),
    [
        ({"return_flight_offer_id": BACK.id}, "outbound", OUT, 39_000, "Your outbound flight is added. The new trip total is €390 (+€210).",
         ("Added flight TLV-BER", 21_000)),
        ({"hotel_offer_id": HOTEL.id}, "outbound", OUT, 29_000, "Your outbound flight is added. The new trip total is €290 (+€210).",
         ("Added flight TLV-BER", 21_000)),
        ({"hotel_offer_id": HOTEL.id}, "return", BACK, 26_000, "Your return flight is added. The new trip total is €260 (+€180).",
         ("Added flight BER-TLV", 18_000)),
        (ROUND, "hotel", HOTEL, 47_000, "Your hotel is added. The new trip total is €470 (+€80).", ("Added hotel Budget House Berlin", 8_000)),
        (ROUND_WITH_HOTEL, "hotel", OTHER_HOTEL, 49_000, "Your hotel is changed. The new trip total is €490 (+€20).",
         ("Hotel change: price difference", 2_000)),
    ],
    ids=["outbound to a return", "outbound to a hotel", "return to a hotel", "hotel to two flights", "hotel changed"],
)
def test_confirm_adds_the_item_or_changes_the_hotel_with_one_expense(booking, store, booked, item, offer, total, message, expense):
    trip = book(booking, **booked)
    done = booking.confirm(ALICE, booking.propose_trip_update(ALICE, trip.id, **{ARG[item]: offer.id}).proposal.id)
    assert (done.status, done.trip.id, done.trip.total_cents, getattr(done.trip.plan, FIELD[item])) == ("confirmed", trip.id, total, offer)
    assert done.message == f"{message} It's a simulated change, so nothing was charged."
    assert [(e["description"], e["amount_cents"]) for e in store.expenses(ALICE)][-1] == expense
    assert booking.expenses(ALICE)["total_cents"] == total


@pytest.mark.parametrize(
    ("booked", "first"),
    [(ROUND, "Your new hotel is sent to your manager for review. The new trip total is €880 (+€490)."),
     (ROUND_WITH_HOTEL, "Your hotel change is sent to your manager for review. The new trip total is €880 (+€410).")],
    ids=["added", "changed"],
)
def test_an_out_of_policy_hotel_needs_a_reason_then_the_update_is_sent_for_review(booking, store, booked, first):
    trip = book(booking, **booked)
    asked = booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=PRICEY_HOTEL.id)
    assert (asked.status, [v.rule for v in asked.violations], asked.proposal) == ("needs_reason", ["hotel_nightly_cap"], None)
    assert store.pending_proposals(ALICE) == []
    outcome = booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=PRICEY_HOTEL.id, business_reason="Conference hotel")
    assert (outcome.status, outcome.proposal.requires_review) == ("proposed", True)
    done = booking.confirm(ALICE, outcome.proposal.id)
    assert done.trip.status == "sent_for_review"
    assert done.message.startswith(first)


def test_a_business_class_added_flight_is_blocked_and_saves_nothing(booking, store):
    trip = book(booking, hotel_offer_id=HOTEL.id)
    outcome = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=BUSINESS.id, business_reason="The CEO said so")
    assert (outcome.status, [v.rule for v in outcome.violations], outcome.proposal) == ("blocked", ["economy_only"], None)
    assert store.pending_proposals(ALICE) == []


@pytest.mark.parametrize(
    ("booked", "item", "offer_id", "error"),
    [
        ({"flight_offer_id": OUT.id}, "return", CHEAPER_OUT.id, "Search flights BER-TLV"),
        ({"return_flight_offer_id": BACK.id}, "outbound", ROME.id, "Search flights TLV-BER"),
        ({"hotel_offer_id": HOTEL.id}, "outbound", ROME.id, "Search flights to Berlin"),
        ({"hotel_offer_id": HOTEL.id}, "return", FROM_ROME.id, "Search flights from Berlin"),
        ({"hotel_offer_id": HOTEL.id}, "outbound", USD_OUT.id, "in EUR"),
        ({"hotel_offer_id": HOTEL.id}, "outbound", GONE.id, "The new flight already departed"),
        ({"hotel_offer_id": HOTEL.id}, "return", "FL-MADE-UP", "Search again and use an id from the results."),
        ({"hotel_offer_id": HOTEL.id}, "return", HOTEL.id, '"HT-1" is not a flight offer'),
        ({"flight_offer_id": OUT.id}, "return", LANDING_BACK.id, r"before the outbound lands .* Search BER-TLV flights for a later time"),
        ({"flight_offer_id": OUT.id, "hotel_offer_id": HOTEL.id}, "return", EARLY_BACK.id,
         r"check-out 2026-12-09 is after the return flight .* Search BER-TLV flights for a later time"),
        ({"return_flight_offer_id": BACK.id}, "outbound", LATE_OUT.id, r"before the outbound lands .* Search TLV-BER flights for an earlier time"),
        ({"hotel_offer_id": HOTEL.id}, "outbound", LATE_OUT.id, r"check-in 2026-12-07 is before the outbound flight .* for an earlier time"),
    ],
    ids=["return not the reverse of the outbound", "outbound not the reverse of the return", "outbound not to the hotel's city",
         "return not from the hotel's city", "other currency", "already departed", "unknown offer", "hotel as flight",
         "return before the outbound lands", "return before the check-out", "outbound after the return", "outbound after the check-in"],
)
def test_an_added_flight_that_does_not_fit_the_trip_is_an_error(booking, store, booked, item, offer_id, error):
    trip = book(booking, **booked)
    with pytest.raises(BookingError, match=error):
        booking.propose_trip_update(ALICE, trip.id, **{ARG[item]: offer_id})
    assert store.pending_proposals(ALICE) == []


def test_an_added_return_may_leave_from_another_airport_of_the_same_city(booking):
    out = flight("FL-TO-CDG", 30_000, destination="CDG")
    back = flight("FL-FROM-ORY", 28_000, origin="ORY", destination="TLV")
    booking.remember_offers(ALICE, [out, back])
    trip = book(booking, flight_offer_id=out.id)
    assert booking.propose_trip_update(ALICE, trip.id, return_flight_offer_id=back.id).status == "proposed"


@pytest.mark.parametrize(
    ("booked", "offer_id", "error"),
    [
        (ROUND, ROME_HOTEL.id, "The hotel is in Rome, but the trip goes to Berlin. Search hotels in Berlin"),
        ({"return_flight_offer_id": BACK.id}, ROME_HOTEL.id, "Search hotels in Berlin"),
        (ROUND_WITH_HOTEL, USD_HOTEL.id, "in EUR"),
        (ROUND_WITH_HOTEL, BACKWARDS_HOTEL.id, "check-out 2026-12-07 is not after its check-in"),
        ({"flight_offer_id": OUT.id}, LONG_HOTEL.id, "at most 30 nights"),
        (ROUND_WITH_HOTEL, EARLY_HOTEL.id, "check-in 2026-12-06 is before the outbound flight"),
        (ROUND, LATE_HOTEL.id, "check-out 2026-12-10 is after the return flight"),
        (ROUND_WITH_HOTEL, HOTEL.id, "is already the hotel of trip"),
        (ROUND, OUT.id, '"FL-OUT" is not a hotel offer'),
    ],
    ids=["other city", "other city than the return leaves from", "other currency", "no nights", "too many nights",
         "check-in before the outbound", "check-out after the return", "same hotel", "flight as hotel"],
)
def test_a_hotel_that_does_not_fit_the_trip_is_an_error(booking, store, booked, offer_id, error):
    trip = book(booking, **booked)
    with pytest.raises(BookingError, match=error):
        booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=offer_id)
    assert store.pending_proposals(ALICE) == []


def test_an_added_hotel_may_stay_30_nights(booking):
    trip = book(booking, flight_offer_id=OUT.id)
    assert booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=MONTH_HOTEL.id).status == "proposed"


def test_a_hotel_stay_can_be_changed_until_its_check_in_day_ends(booking, clock):
    trip = book(booking, **ROUND_WITH_HOTEL)
    clock.at = datetime(2026, 12, 8, tzinfo=UTC)  # HOTEL checked in yesterday
    with pytest.raises(BookingError, match="already started"):
        booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=OTHER_HOTEL.id)
    clock.at -= timedelta(microseconds=1)
    proposal = booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=OTHER_HOTEL.id).proposal
    assert proposal.expires_at == datetime(2026, 12, 8, tzinfo=UTC)  # the day ends before the 30 minutes do


def test_a_hotel_whose_check_in_is_past_cannot_be_added(booking, clock):
    trip = book(booking, **ROUND)
    clock.at = datetime(2026, 12, 8, tzinfo=UTC)  # HOTEL checks in on Dec 7
    with pytest.raises(BookingError, match="check-in 2026-12-07 is in the past"):
        booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=HOTEL.id)


def test_an_added_flight_expires_when_it_departs(booking, clock, store):
    trip = book(booking, hotel_offer_id=HOTEL.id)
    clock.at = datetime(2026, 12, 7, 7, 50, tzinfo=UTC)
    proposal = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=OUT.id).proposal
    assert proposal.expires_at == datetime(2026, 12, 7, 8, tzinfo=UTC)
    clock.at += timedelta(minutes=10)
    assert booking.confirm(ALICE, proposal.id).state == "expired"
    assert store.trip(ALICE, trip.id)["total_cents"] == 8_000


def test_the_card_of_an_addition_has_no_previous_item_and_the_added_price_as_its_difference(booking):
    trip = book(booking, flight_offer_id=OUT.id)
    card = booking.card(ALICE, booking.propose_trip_update(ALICE, trip.id, return_flight_offer_id=BACK.id).proposal.id)
    assert {k: card[k] for k in ("proposal_kind", "variant", "changes", "difference_cents", "total_cents", "title", "dates")} == {
        "proposal_kind": "flight_change", "variant": "add_return", "changes": [{"item": "return", "previous": None}], "difference_cents": 18_000,
        "total_cents": 39_000, "title": "Tel Aviv to Berlin", "dates": "7–9 Dec 2026",
    }
    assert (card["outbound"], card["return_flight"]) == (OUT.model_dump(mode="json"), BACK.model_dump(mode="json"))


def test_the_card_of_a_hotel_change_shows_the_hotel_it_replaces(booking):
    trip = book(booking, **ROUND_WITH_HOTEL)
    card = booking.card(ALICE, booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=OTHER_HOTEL.id).proposal.id)
    assert {k: card[k] for k in ("variant", "changes", "difference_cents", "total_cents")} == {
        "variant": "hotel_change", "changes": [{"item": "hotel", "previous": HOTEL.model_dump(mode="json")}], "difference_cents": 2_000, "total_cents": 49_000,
    }
    assert card["hotel"] == OTHER_HOTEL.model_dump(mode="json")


def test_state_for_says_what_each_pending_update_does(booking):
    back_only, out_only = book(booking, return_flight_offer_id=BACK.id), book(booking, flight_offer_id=OUT.id)
    flights_only, hotel_only = book(booking, **ROUND), book(booking, hotel_offer_id=HOTEL.id)
    lines = {
        booking.propose_trip_update(ALICE, back_only.id, outbound_offer_id=OUT.id).proposal.id: f"adding an outbound flight to trip {back_only.id}, new total €390",
        booking.propose_trip_update(ALICE, out_only.id, return_flight_offer_id=BACK.id).proposal.id: f"adding a return flight to trip {out_only.id}, new total €390",
        booking.propose_trip_update(ALICE, flights_only.id, hotel_offer_id=HOTEL.id).proposal.id: f"adding a hotel to trip {flights_only.id}, new total €470",
        booking.propose_trip_update(ALICE, hotel_only.id, hotel_offer_id=OTHER_HOTEL.id).proposal.id: f"a hotel change on trip {hotel_only.id}, new total €100",
    }
    state = booking.state_for(ALICE)
    for proposal_id, line in lines.items():
        assert f"- Proposal {proposal_id}: {line}," in state
    assert [booking.card(ALICE, proposal_id)["variant"] for proposal_id in lines] == ["add_outbound", "add_return", "add_hotel", "hotel_change"]


@pytest.mark.parametrize("key", ["leg", "item"], ids=["before trip updates", "before several items"])
def test_a_flight_change_stored_in_an_older_shape_still_loads_renders_and_confirms(booking, store, tmp_path, key):
    trip = book_round_trip(booking)
    proposal_id = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).proposal.id
    conn = connect(tmp_path / "b.db")
    with conn:  # one change as an object, not a list: "leg" before trip updates, "item" before an update could set several items
        conn.execute(
            "UPDATE proposals SET change_json = ? WHERE id = ?",
            (json.dumps({key: "outbound", "previous": OUT.model_dump(mode="json")}), proposal_id),
        )
    card = booking.card(ALICE, proposal_id)
    assert (card["proposal_kind"], card["changes"], card["difference_cents"]) == (
        "flight_change", [{"item": "outbound", "previous": OUT.model_dump(mode="json")}], -4_000,
    )
    assert f"a flight change on trip {trip.id}, new total €430" in booking.state_for(ALICE)
    done = booking.confirm(ALICE, proposal_id)
    assert done.message.startswith("Your flight is changed. The new trip total is €430 (-€40).")
    assert store.expenses(ALICE)[-1]["description"] == "Flight change TLV-BER: fare difference"


# Cities whose OpenTravelData name differs from the one trips were stored with ("New York City", "Frankfurt am Main", "Zürich").
@pytest.mark.parametrize(
    ("airport", "city"),
    [("JFK", "New York"), ("FRA", "Frankfurt"), ("ZRH", "Zurich"), ("AMS", "Amsterdam"), ("YYZ", "Toronto"), ("ORD", "Chicago")],
)
def test_a_trip_stored_with_the_first_city_names_keeps_its_title_and_accepts_an_update(booking, airport, city):
    out = flight(f"FL-OUT-{airport}", 21_000, destination=airport)
    back = flight(f"FL-BACK-{airport}", 18_000, origin=airport, destination="TLV")
    stay = HOTEL.model_copy(update={"id": f"HT-{airport}", "city": city})  # a hotel offer stores its city as text
    booking.remember_offers(ALICE, [out, back, stay])
    trip = book(booking, flight_offer_id=out.id, hotel_offer_id=stay.id)
    assert trip_title(trip.plan) == f"Tel Aviv to {city}"
    assert booking.propose_trip_update(ALICE, trip.id, return_flight_offer_id=back.id).status == "proposed"


# Update several items of a booked trip in one proposal

# The trip from a real conversation: out on Sunday 6 Dec, back on Wednesday 9 Dec, the hotel 6-9 Dec (EARLY_HOTEL).
SUNDAY_OUT = OUT.model_copy(update={"id": "FL-OUT-SUN", "depart_at": datetime(2026, 12, 6, 8), "arrive_at": datetime(2026, 12, 6, 12)})
MOVE_HOTEL_TOO = "Or move the hotel too: search hotels in Berlin for the new dates and give every new id in one propose_trip_update call."


def book_sunday_trip(booking: Booking) -> Trip:
    booking.remember_offers(ALICE, [SUNDAY_OUT])
    return book(booking, flight_offer_id=SUNDAY_OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=EARLY_HOTEL.id)  # €470


def test_a_later_outbound_alone_is_refused_and_says_the_hotel_can_move_in_the_same_call(booking, store):
    trip = book_sunday_trip(booking)
    with pytest.raises(BookingError) as refused:
        booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id)  # Monday 7 Dec: lands after the hotel's check-in
    assert str(refused.value) == (
        "The hotel's check-in 2026-12-06 is before the outbound flight (2026-12-07). "
        f"Search TLV-BER flights for an earlier time that fits the rest of trip {trip.id}, and use an id from the results. {MOVE_HOTEL_TOO}"
    )
    assert store.pending_proposals(ALICE) == []


def test_a_later_outbound_and_its_hotel_are_one_proposal_and_one_confirm_applies_both(booking, store):
    trip = book_sunday_trip(booking)
    outcome = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id, hotel_offer_id=OTHER_HOTEL.id)
    proposal = outcome.proposal
    assert (outcome.status, proposal.kind, proposal.trip_id, proposal.total_cents) == ("proposed", "flight_change", trip.id, 45_000)
    assert proposal.changes == [TripChange(item="outbound", previous=SUNDAY_OUT), TripChange(item="hotel", previous=EARLY_HOTEL)]
    assert proposal.plan == TripPlan(outbound=CHEAPER_OUT, return_flight=BACK, hotel=OTHER_HOTEL)
    assert store.trip(ALICE, trip.id)["total_cents"] == 47_000 and len(store.expenses(ALICE)) == 3  # proposing changes nothing
    done = booking.confirm(ALICE, proposal.id)
    assert (done.status, done.trip.id, done.trip.total_cents, done.trip.plan) == ("confirmed", trip.id, 45_000, proposal.plan)
    assert done.message == "Your trip is updated. The new trip total is €450 (-€20). It's a simulated change, so nothing was charged."
    assert [(e["trip_id"], e["description"], e["amount_cents"]) for e in store.expenses(ALICE)][3:] == [
        (trip.id, "Flight change TLV-BER: fare difference", -4_000), (trip.id, "Hotel change: price difference", 2_000),
    ]
    assert booking.expenses(ALICE)["total_cents"] == 45_000
    again = booking.confirm(ALICE, proposal.id)
    assert (again.status, again.message) == ("already_confirmed", f"This trip update is already confirmed (confirmation {trip.confirmation_code}).")
    assert len(store.expenses(ALICE)) == 5


def test_an_update_of_several_items_out_of_policy_needs_a_reason_then_is_sent_for_review(booking, store):
    trip = book_sunday_trip(booking)
    ids = {"outbound_offer_id": CHEAPER_OUT.id, "hotel_offer_id": PRICEY_HOTEL.id}
    asked = booking.propose_trip_update(ALICE, trip.id, **ids)
    assert (asked.status, [v.rule for v in asked.violations], asked.proposal) == ("needs_reason", ["hotel_nightly_cap"], None)
    assert store.pending_proposals(ALICE) == []
    outcome = booking.propose_trip_update(ALICE, trip.id, **ids, business_reason="Conference hotel")
    assert (outcome.status, outcome.proposal.requires_review) == ("proposed", True)
    done = booking.confirm(ALICE, outcome.proposal.id)
    assert (done.trip.status, done.trip.plan.outbound, done.trip.plan.hotel) == ("sent_for_review", CHEAPER_OUT, PRICEY_HOTEL)
    assert done.message.startswith("Your trip update is sent to your manager for review. The new trip total is €840 (+€370).")


@pytest.mark.parametrize("reason", [None, "The CEO said so"])
def test_an_update_of_several_items_with_a_business_class_flight_is_blocked_and_saves_nothing(booking, store, reason):
    trip = book_sunday_trip(booking)
    outcome = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=BUSINESS.id, hotel_offer_id=OTHER_HOTEL.id, business_reason=reason)
    assert (outcome.status, [v.rule for v in outcome.violations], outcome.proposal) == ("blocked", ["economy_only"], None)
    assert store.pending_proposals(ALICE) == []


def test_an_update_needs_at_least_one_offer_id(booking):
    trip = book_round_trip(booking)
    with pytest.raises(BookingError, match="Give at least one offer id"):
        booking.propose_trip_update(ALICE, trip.id)


@pytest.mark.parametrize(
    ("booked", "ids", "error"),
    [
        (ROUND_WITH_HOTEL, {"return": EARLY_BACK.id}, r"check-out 2026-12-09 is after the return flight .* Or move the hotel too: search hotels in Berlin"),
        (ROUND_WITH_HOTEL, {"hotel": EARLY_HOTEL.id}, r"check-in 2026-12-06 is before the outbound flight .* Search hotels for the dates of the flights "
                                                       r"and use an id from the results\. Or move the outbound flight too: search TLV-BER flights"),
        (ROUND_WITH_HOTEL, {"hotel": LATE_HOTEL.id}, r"check-out 2026-12-10 is after the return flight .* Or move the return flight too: search BER-TLV flights"),
        (ROUND, {"outbound": LATE_OUT.id}, r"before the outbound lands .* Or move the return flight too: search BER-TLV flights"),
        (ROUND, {"outbound": LATE_OUT.id, "return": EARLY_BACK.id}, r"before the outbound lands \(2026-12-10 12:00\)\. Ask the user for the return date, then search again\.$"),
        ({"hotel_offer_id": HOTEL.id}, {"outbound": ROME.id, "return": FROM_ROME.id}, r"the hotel of trip \d+ is in Berlin\. Search flights to Berlin"),
        (ROUND_WITH_HOTEL, {"outbound": CHEAPER_OUT.id, "hotel": HOTEL.id}, "is already the hotel of trip"),
        (ROUND_WITH_HOTEL, {"outbound": CHEAPER_OUT.id, "hotel": USD_HOTEL.id}, "in EUR"),
    ],
    ids=["new return before the booked check-out", "new check-in before the booked outbound", "new check-out after the booked return",
         "new outbound after the booked return", "two new flights that clash: no other item to move", "two new flights away from the hotel",
         "one of them already booked", "one of them in another currency"],
)
def test_an_update_that_breaks_the_trip_says_what_to_search_and_what_else_can_move_in_the_same_call(booking, store, booked, ids, error):
    trip = book(booking, **booked)
    with pytest.raises(BookingError, match=error):
        booking.propose_trip_update(ALICE, trip.id, **{ARG[item]: offer_id for item, offer_id in ids.items()})
    assert store.pending_proposals(ALICE) == []


def test_an_update_of_several_items_expires_when_the_first_of_them_starts(booking, clock):
    trip = book_sunday_trip(booking)
    clock.at = datetime(2026, 12, 6, 7, 50, tzinfo=UTC)  # the booked outbound leaves at 08:00, before anything new
    proposal = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id, hotel_offer_id=OTHER_HOTEL.id).proposal
    assert proposal.expires_at == datetime(2026, 12, 6, 8, tzinfo=UTC)


def test_the_card_and_the_state_of_an_update_of_several_items(booking):
    trip, out_only = book_sunday_trip(booking), book(booking, flight_offer_id=OUT.id)
    proposal_id = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id, hotel_offer_id=OTHER_HOTEL.id).proposal.id
    additions = booking.propose_trip_update(ALICE, out_only.id, return_flight_offer_id=BACK.id, hotel_offer_id=HOTEL.id).proposal.id
    card = booking.card(ALICE, proposal_id)
    assert {k: card[k] for k in ("proposal_kind", "variant", "changes", "difference_cents", "total_cents", "title", "dates")} == {
        "proposal_kind": "flight_change", "variant": "trip_update",
        "changes": [{"item": "outbound", "previous": SUNDAY_OUT.model_dump(mode="json")}, {"item": "hotel", "previous": EARLY_HOTEL.model_dump(mode="json")}],
        "difference_cents": -2_000, "total_cents": 45_000, "title": "Tel Aviv to Berlin", "dates": "7–9 Dec 2026",
    }
    state = booking.state_for(ALICE)
    assert f"- Proposal {proposal_id}: an update of trip {trip.id} that changes the outbound flight and changes the hotel, new total €450," in state
    assert f"- Proposal {additions}: an update of trip {out_only.id} that adds the return flight and adds the hotel, new total €470," in state


def test_every_time_the_booking_code_saves_has_one_fixed_format(booking, store):
    # The database compares times as text (expires_at > now), which is only right when every one is written the same way.
    fixed = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}\+00:00")
    assert not fixed.fullmatch("2026-12-01T10:00:00+00:00")  # no microseconds: would sort before "…00.5" wrongly
    trip = book_sunday_trip(booking)
    booking.confirm(ALICE, booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=OTHER_HOTEL.id).proposal.id)
    booking.cancel(ALICE, booking.propose_trip_cancellation(ALICE, trip.id).proposal.id)
    columns = {
        "offers_seen": ["created_at"], "proposals": ["created_at", "expires_at", "decided_at"],
        "trips": ["created_at"], "expenses": ["created_at"],
    }
    saved = [row[0] for table, names in columns.items() for name in names for row in store._conn.execute(f"SELECT {name} FROM {table}")]
    assert len(saved) > 10 and all(fixed.fullmatch(moment) for moment in saved), saved


def test_replacing_the_only_out_of_policy_item_takes_the_trip_out_of_manager_review(booking):
    trip = book(booking, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=PRICEY_HOTEL.id, business_reason="Conference hotel")
    assert trip.status == "sent_for_review"
    done = booking.confirm(ALICE, booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=HOTEL.id).proposal.id)
    assert done.trip.status == "booked"  # nothing on the trip breaks the policy any more


def test_an_in_policy_update_keeps_a_trip_in_review_while_another_item_is_out_of_policy(booking):
    trip = book(booking, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=PRICEY_HOTEL.id, business_reason="Conference hotel")
    done = booking.confirm(ALICE, booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).proposal.id)
    assert done.trip.status == "sent_for_review"  # the hotel is still over the cap


def test_a_new_update_of_a_trip_replaces_its_older_pending_update_but_not_its_pending_cancellation(booking, store):
    trip = book(booking, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=HOTEL.id)
    cancellation = booking.propose_trip_cancellation(ALICE, trip.id).proposal
    first = booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=OTHER_HOTEL.id).proposal
    second = booking.propose_trip_update(ALICE, trip.id, hotel_offer_id=OTHER_HOTEL.id).proposal
    assert sorted(row["id"] for row in store.pending_proposals(ALICE)) == sorted([cancellation.id, second.id])
    assert booking.card(ALICE, first.id)["status"] == "cancelled"
