"""Change a flight of a booked trip: propose_trip_update with a flight it replaces."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.models import TripChange
from app.services.trip_rules import BookingError
from tests.booking_helpers import (
    ALICE, ALL, ARG, BACK, BOB, BUSINESS, CHEAPER_OUT, EARLY_BACK, GONE, HOTEL, LATE_OUT, OUT, PRICEY, ROME, USD_OUT, book_round_trip,
    booking, clock, flight, store,
)

# Change a flight of a booked trip


def test_a_flight_change_is_only_proposed_then_confirm_applies_it_to_the_same_trip(booking, store):
    trip = book_round_trip(booking)
    outcome = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id)
    assert outcome.status == "proposed"
    proposal = outcome.proposal
    assert (proposal.kind, proposal.trip_id, proposal.total_cents, proposal.requires_review) == ("flight_change", trip.id, 43_000, False)
    assert proposal.plan == trip.plan.model_copy(update={"outbound": CHEAPER_OUT})
    assert proposal.changes == [TripChange(item="outbound", previous=OUT)]
    # Proposing changes nothing.
    assert store.trip(ALICE, trip.id)["total_cents"] == 47_000 and len(store.expenses(ALICE)) == 3
    done = booking.confirm(ALICE, proposal.id)
    assert done.status == "confirmed"
    changed = done.trip
    assert (changed.id, changed.status, changed.total_cents, changed.confirmation_code) == (trip.id, "booked", 43_000, trip.confirmation_code)
    assert (changed.plan.outbound, changed.plan.return_flight, changed.plan.hotel) == (CHEAPER_OUT, BACK, HOTEL)
    assert done.message == (
        "Your flight is changed. The new trip total is €430 (-€40). "
        "It's a simulated change, so nothing was charged."
    )
    expenses = [(e["trip_id"], e["description"], e["amount_cents"]) for e in store.expenses(ALICE)]
    assert expenses[3:] == [(trip.id, "Flight change TLV-BER: fare difference", -4_000)]
    assert booking.expenses(ALICE)["total_cents"] == changed.total_cents
    assert store.proposal(ALICE, proposal.id)["status"] == "confirmed"
    assert [t["id"] for t in store.trips(ALICE)] == [trip.id]  # no new trip


def test_a_change_at_the_same_fare_adds_no_expense(booking, store):
    trip = book_round_trip(booking)
    same_fare = flight("FL-OUT-3", 21_000, number="LY 307")
    booking.remember_offers(ALICE, [same_fare])
    done = booking.confirm(ALICE, booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=same_fare.id).proposal.id)
    assert "(€0)" in done.message
    assert len(store.expenses(ALICE)) == 3


def test_confirming_a_change_twice_applies_it_once(booking, store):
    trip = book_round_trip(booking)
    proposal_id = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).proposal.id
    first, second = booking.confirm(ALICE, proposal_id), booking.confirm(ALICE, proposal_id)
    assert (first.status, second.status) == ("confirmed", "already_confirmed")
    assert second.trip == first.trip
    assert "flight change is already confirmed" in second.message
    assert len(store.expenses(ALICE)) == 4


def test_an_out_of_policy_new_flight_needs_a_reason_then_the_change_is_sent_for_review(booking, store):
    trip = book_round_trip(booking)
    asked = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=PRICEY.id)
    assert (asked.status, [v.rule for v in asked.violations], asked.proposal) == ("needs_reason", ["flight_price_cap"], None)
    assert store.pending_proposals(ALICE) == []
    outcome = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=PRICEY.id, business_reason=" Only seat that day ")
    assert (outcome.status, outcome.proposal.requires_review, outcome.proposal.business_reason) == ("proposed", True, "Only seat that day")
    done = booking.confirm(ALICE, outcome.proposal.id)
    assert done.trip.status == "sent_for_review"
    assert done.message.startswith("Your flight change is sent to your manager for review. The new trip total is €1002 (+€532).")
    assert booking.card(ALICE, outcome.proposal.id)["status"] == "sent_for_review"


@pytest.mark.parametrize("reason", [None, "The CEO said so"])
def test_a_business_class_new_flight_is_blocked_and_saves_nothing(booking, store, reason):
    trip = book_round_trip(booking)
    outcome = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=BUSINESS.id, business_reason=reason)
    assert (outcome.status, [v.rule for v in outcome.violations], outcome.proposal) == ("blocked", ["economy_only"], None)
    assert store.pending_proposals(ALICE) == []


@pytest.mark.parametrize(
    ("leg", "offer_id", "error"),
    [
        ("outbound", "FL-MADE-UP", "Search again and use an id from the results."),
        ("outbound", HOTEL.id, "Search again and use an id from the results."),
        ("outbound", ROME.id, "Search flights on the same route"),
        ("return", CHEAPER_OUT.id, "Search flights on the same route"),
        ("outbound", USD_OUT.id, "in EUR"),
        ("outbound", OUT.id, "already the outbound flight of trip"),
        ("outbound", GONE.id, "The new flight already departed"),
        ("outbound", LATE_OUT.id, r"before the outbound lands .* Search TLV-BER flights for an earlier time"),
        ("return", EARLY_BACK.id, r"check-out 2026-12-09 is after the return flight .* Search BER-TLV flights for a later time"),
    ],
    ids=["unknown offer", "hotel as flight", "other destination", "wrong direction", "other currency", "same flight",
         "new flight departed", "new outbound after the return", "new return before the check-out"],
)
def test_a_new_flight_that_does_not_fit_the_leg_is_an_error(booking, store, leg, offer_id, error):
    trip = book_round_trip(booking)
    with pytest.raises(BookingError, match=error):
        booking.propose_trip_update(ALICE, trip.id, **{ARG[leg]: offer_id})
    assert store.pending_proposals(ALICE) == []


def test_the_return_can_still_be_changed_after_the_outbound_departed(booking, clock):
    trip = book_round_trip(booking)
    later_back = BACK.model_copy(update={"id": "FL-BACK-LATE", "depart_at": datetime(2026, 12, 9, 21), "arrive_at": datetime(2026, 12, 10, 1)})
    booking.remember_offers(ALICE, [later_back])
    clock.at = datetime(2026, 12, 8, tzinfo=UTC)  # OUT flew yesterday; the hotel's check-in day is past
    outcome = booking.propose_trip_update(ALICE, trip.id, return_flight_offer_id=later_back.id)
    assert outcome.status == "proposed"
    assert outcome.proposal.plan == trip.plan.model_copy(update={"return_flight": later_back})


def test_a_flight_that_already_departed_cannot_be_changed(booking, clock):
    trip = book_round_trip(booking)
    clock.at = datetime(2026, 12, 7, 8, tzinfo=UTC)  # OUT departs now
    with pytest.raises(BookingError, match="already departed"):
        booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id)
    clock.at -= timedelta(microseconds=1)
    assert booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).status == "proposed"


@pytest.mark.parametrize("kind", ["trip", "flight_change", "trip_cancellation"])
def test_a_proposal_expires_when_its_first_flight_departs(booking, clock, store, kind):
    trip = None if kind == "trip" else book_round_trip(booking)
    clock.at = datetime(2026, 12, 7, 7, 50, tzinfo=UTC)  # OUT (and CHEAPER_OUT) depart at 08:00
    proposal = {
        "trip": lambda: booking.propose_trip(ALICE, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=HOTEL.id),
        "flight_change": lambda: booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id),
        "trip_cancellation": lambda: booking.propose_trip_cancellation(ALICE, trip.id),
    }[kind]().proposal
    assert proposal.expires_at == datetime(2026, 12, 7, 8, tzinfo=UTC)
    before = [dict(r) for r in store.trips(ALICE)], [dict(r) for r in store.expenses(ALICE)]
    clock.at += timedelta(minutes=20)
    outcome = booking.confirm(ALICE, proposal.id)
    assert (outcome.status, outcome.state) == ("not_pending", "expired")
    assert ([dict(r) for r in store.trips(ALICE)], [dict(r) for r in store.expenses(ALICE)]) == before
    assert booking.card(ALICE, proposal.id)["status"] == "expired"


def test_another_users_trip_id_is_exactly_like_an_unknown_one(booking):
    booking.remember_offers(BOB, ALL)
    bobs = book_round_trip(booking, BOB)
    unknown = bobs.id + 1
    for propose in (
        lambda trip_id: booking.propose_trip_update(ALICE, trip_id, outbound_offer_id=CHEAPER_OUT.id),
        lambda trip_id: booking.propose_trip_cancellation(ALICE, trip_id),
    ):
        with pytest.raises(BookingError) as theirs:
            propose(bobs.id)
        with pytest.raises(BookingError) as missing:
            propose(unknown)
        assert str(theirs.value) == str(missing.value).replace(str(unknown), str(bobs.id))
        assert "get_my_trips" in str(theirs.value)
    assert booking.state_for(ALICE) == ""
