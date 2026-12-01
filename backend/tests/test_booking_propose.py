"""New trips: propose_trip, the policy, and the rules a trip must keep."""

from datetime import UTC, datetime, timedelta

import pytest

from app.services.booking import PROPOSAL_TTL, Booking
from app.services.trip_rules import BookingError
from app.storage.bookings import Bookings
from app.storage.db import connect
from tests.booking_helpers import (
    ALICE, ALL, BACK, BACKWARDS_HOTEL, BOB, BUSINESS, CHEAPER_OUT, EARLY_HOTEL, HOTEL, LANDING_BACK, LATE_HOTEL, LONG_HOTEL,
    MONTH_HOTEL, OUT, PRICEY, PRICEY_HOTEL, ROME_HOTEL, START, USD_HOTEL, book_round_trip, booking, clock, flight, propose_round_trip,
    store,
)

# propose_trip


def test_an_in_policy_trip_is_saved_as_a_pending_proposal_and_nothing_is_booked(booking, store):
    outcome = booking.propose_trip(ALICE, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=HOTEL.id)
    assert outcome.status == "proposed"
    assert outcome.violations == []
    proposal = outcome.proposal
    assert (proposal.status, proposal.user_id, proposal.kind) == ("pending", ALICE, "trip")
    assert (proposal.plan.outbound, proposal.plan.return_flight, proposal.plan.hotel) == (OUT, BACK, HOTEL)
    assert proposal.total_cents == 21_000 + 18_000 + 8_000
    assert proposal.currency == "EUR"
    assert proposal.requires_review is False and proposal.business_reason is None
    assert proposal.expires_at == START + PROPOSAL_TTL
    assert len(proposal.id) >= 20
    # Rule 2: proposing books nothing.
    assert store.trips(ALICE) == [] and store.expenses(ALICE) == []
    assert store.proposal(ALICE, proposal.id)["status"] == "pending"


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_a_soft_violation_without_a_reason_asks_for_one_and_saves_nothing(booking, reason):
    outcome = booking.propose_trip(ALICE, flight_offer_id=PRICEY.id, business_reason=reason)
    assert outcome.status == "needs_reason"
    assert [(v.level, v.rule) for v in outcome.violations] == [("soft", "flight_price_cap")]
    assert "€742" in outcome.violations[0].message
    assert outcome.proposal is None
    assert booking.state_for(ALICE) == ""


def test_a_soft_violation_with_a_reason_is_proposed_for_review(booking):
    outcome = booking.propose_trip(ALICE, hotel_offer_id=PRICEY_HOTEL.id, business_reason=" Client meeting next door ")
    assert outcome.status == "proposed"
    assert outcome.proposal.requires_review is True
    assert outcome.proposal.business_reason == "Client meeting next door"
    assert [v.rule for v in outcome.proposal.violations] == ["hotel_nightly_cap"]


@pytest.mark.parametrize("reason", [None, "The CEO said so"])
def test_a_hard_violation_is_blocked_even_with_a_reason_and_saves_nothing(booking, reason):
    outcome = booking.propose_trip(ALICE, flight_offer_id=BUSINESS.id, hotel_offer_id=HOTEL.id, business_reason=reason)
    assert outcome.status == "blocked"
    assert [(v.level, v.rule) for v in outcome.violations] == [("hard", "economy_only")]
    assert outcome.proposal is None
    assert booking.state_for(ALICE) == ""


def test_hard_wins_when_there_are_soft_violations_too(booking):
    outcome = booking.propose_trip(ALICE, flight_offer_id=BUSINESS.id, hotel_offer_id=PRICEY_HOTEL.id)
    assert outcome.status == "blocked"
    assert {v.rule for v in outcome.violations} == {"economy_only", "hotel_nightly_cap"}


def test_an_unknown_offer_id_is_an_error_that_tells_the_model_what_to_do(booking):
    with pytest.raises(BookingError, match="Search again and use an id from the results.") as error:
        booking.propose_trip(ALICE, flight_offer_id="FL-MADE-UP")
    assert "FL-MADE-UP" in str(error.value)


def test_another_users_offer_id_is_exactly_like_an_unknown_one(tmp_path, clock):
    booking = Booking(Bookings(connect(tmp_path / "b.db")), now=clock)
    booking.remember_offers(BOB, [OUT])  # shown to Bob only
    with pytest.raises(BookingError) as theirs:
        booking.propose_trip(ALICE, flight_offer_id=OUT.id)
    with pytest.raises(BookingError) as unknown:
        booking.propose_trip(ALICE, flight_offer_id="FL-MADE-UP")
    assert str(theirs.value) == str(unknown.value).replace("FL-MADE-UP", OUT.id)


@pytest.mark.parametrize(
    "ids",
    [{"flight_offer_id": HOTEL.id}, {"return_flight_offer_id": HOTEL.id}, {"hotel_offer_id": OUT.id}],
    ids=["hotel as flight", "hotel as return", "flight as hotel"],
)
def test_an_offer_id_of_the_wrong_kind_is_an_error(booking, ids):
    with pytest.raises(BookingError, match="Search again and use an id from the results."):
        booking.propose_trip(ALICE, **ids)


def test_no_offer_id_at_all_is_an_error(booking):
    with pytest.raises(BookingError, match="at least one"):
        booking.propose_trip(ALICE, business_reason="anything")


def test_offers_in_two_currencies_are_an_error(booking):
    with pytest.raises(BookingError, match="currenc"):
        booking.propose_trip(ALICE, flight_offer_id=OUT.id, hotel_offer_id=USD_HOTEL.id)


@pytest.mark.parametrize(
    ("ids", "error"),
    [
        ({"flight_offer_id": OUT.id, "return_flight_offer_id": OUT.id}, "the same offer"),
        ({"flight_offer_id": OUT.id, "return_flight_offer_id": CHEAPER_OUT.id}, "Search flights BER-TLV"),
        ({"flight_offer_id": OUT.id, "return_flight_offer_id": LANDING_BACK.id}, "before the outbound lands"),
        ({"hotel_offer_id": BACKWARDS_HOTEL.id}, "check-out .* is not after its check-in"),
        ({"flight_offer_id": OUT.id, "hotel_offer_id": ROME_HOTEL.id}, "Search hotels in Berlin"),
        ({"flight_offer_id": OUT.id, "hotel_offer_id": EARLY_HOTEL.id}, "check-in 2026-12-06 is before the outbound flight"),
        ({"return_flight_offer_id": BACK.id, "hotel_offer_id": LATE_HOTEL.id}, "check-out 2026-12-10 is after the return flight"),
    ],
    ids=["same flight twice", "return not the reverse route", "return before landing", "check-out not after check-in",
         "hotel in another city", "check-in before the outbound", "check-out after the return"],
)
def test_a_trip_that_does_not_hang_together_is_an_error_and_saves_nothing(booking, store, ids, error):
    with pytest.raises(BookingError, match=error):
        booking.propose_trip(ALICE, **ids)
    assert store.pending_proposals(ALICE) == []


def test_a_hotel_stay_is_at_most_30_nights(booking):
    with pytest.raises(BookingError, match="at most 30 nights"):
        booking.propose_trip(ALICE, hotel_offer_id=LONG_HOTEL.id)
    assert booking.propose_trip(ALICE, hotel_offer_id=MONTH_HOTEL.id).status == "proposed"


@pytest.mark.parametrize(("ids", "departs"), [
    ({"flight_offer_id": OUT.id}, OUT.depart_at), ({"return_flight_offer_id": BACK.id}, BACK.depart_at),
], ids=["outbound", "return"])
def test_a_flight_that_departs_now_or_earlier_cannot_be_proposed(booking, clock, ids, departs):
    clock.at = departs.replace(tzinfo=UTC)
    with pytest.raises(BookingError, match="already departed"):
        booking.propose_trip(ALICE, **ids)
    clock.at -= timedelta(microseconds=1)
    assert booking.propose_trip(ALICE, **ids).status == "proposed"


def test_a_hotel_can_be_proposed_until_its_check_in_day_ends(booking, clock):
    clock.at = datetime(2026, 12, 8, tzinfo=UTC)  # HOTEL checks in on Dec 7
    with pytest.raises(BookingError, match="in the past"):
        booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id)
    clock.at -= timedelta(microseconds=1)
    proposal = booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal
    assert proposal.expires_at == datetime(2026, 12, 8, tzinfo=UTC)  # the day ends before the 30 minutes do
    assert booking.card(ALICE, proposal.id)["status"] == "pending"


# The same trip twice


def test_proposing_the_same_trip_again_cancels_the_pending_one(booking, store):
    first, second = propose_round_trip(booking), propose_round_trip(booking)
    assert store.proposal(ALICE, first)["status"] == "cancelled"
    assert booking.confirm(ALICE, first).state == "cancelled"
    assert booking.confirm(ALICE, second).status == "confirmed"
    assert len(store.trips(ALICE)) == 1


def test_a_trip_already_booked_cannot_be_proposed_again(booking, store):
    trip = book_round_trip(booking)
    with pytest.raises(BookingError, match=f"already booked \\(confirmation {trip.confirmation_code}\\)"):
        propose_round_trip(booking)
    assert store.pending_proposals(ALICE) == []


def test_proposals_for_different_trips_or_users_all_stay_pending(booking, store):
    booking.remember_offers(BOB, ALL)
    round_trip, hotel_only = propose_round_trip(booking), booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal.id
    bobs = propose_round_trip(booking, BOB)
    assert [store.proposal(user, p)["status"] for user, p in ((ALICE, round_trip), (ALICE, hotel_only), (BOB, bobs))] == ["pending"] * 3


def test_a_round_trip_may_use_two_airports_of_the_same_city(booking):
    # Paris has CDG and ORY: out to one and back from the other is still one round trip.
    out = flight("FL-TO-CDG", 30_000, destination="CDG")
    back = flight("FL-FROM-ORY", 28_000, origin="ORY", destination="TLV")
    booking.remember_offers(ALICE, [out, back])
    assert booking.propose_trip(ALICE, flight_offer_id=out.id, return_flight_offer_id=back.id).status == "proposed"
