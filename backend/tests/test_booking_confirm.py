"""Confirm and cancel a proposal, cancel a trip, and what the cards, the state, the trips and the expenses show."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest

from app.assistant.cards import refresh
from app.services.booking import PROPOSAL_TTL, Booking
from app.services.catalog import Catalog
from app.services.trip_rules import BookingError
from app.storage.bookings import Bookings
from app.storage.db import connect
from tests.booking_helpers import (
    ALICE, ALL, BACK, BOB, CHEAPER_OUT, HOTEL, OUT, PRICEY, PRICEY_HOTEL, START, USD_HOTEL, book_round_trip, booking, clock, flight,
    propose_round_trip, store,
)

# confirm


def test_confirm_books_the_trip_with_one_expense_per_item(booking, store):
    proposal_id = propose_round_trip(booking)
    outcome = booking.confirm(ALICE, proposal_id)
    assert outcome.status == "confirmed"
    trip = outcome.trip
    assert (trip.status, trip.user_id, trip.total_cents, trip.currency) == ("booked", ALICE, 47_000, "EUR")
    assert re.fullmatch(r"[A-Z0-9]{6}", trip.confirmation_code)
    assert outcome.message == (
        f"Your trip is booked, confirmation {trip.confirmation_code}, total €470. It's a simulated booking, so nothing was purchased."
    )
    expenses = [(e["trip_id"], e["description"], e["amount_cents"], e["currency"]) for e in store.expenses(ALICE)]
    assert expenses == [
        (trip.id, "Flight TLV-BER, El Al LY 303", 21_000, "EUR"),
        (trip.id, "Flight BER-TLV, El Al LY 304", 18_000, "EUR"),
        (trip.id, "Hotel Budget House Berlin, 2 nights", 8_000, "EUR"),
    ]
    assert sum(e[2] for e in expenses) == trip.total_cents
    assert [t["id"] for t in store.trips(ALICE)] == [trip.id]


def test_confirm_twice_books_once_and_returns_the_same_trip(booking, store):
    proposal_id = propose_round_trip(booking)
    first, second = booking.confirm(ALICE, proposal_id), booking.confirm(ALICE, proposal_id)
    assert (first.status, second.status) == ("confirmed", "already_confirmed")
    assert second.trip == first.trip
    assert first.trip.confirmation_code in second.message
    assert len(store.trips(ALICE)) == 1 and len(store.expenses(ALICE)) == 3


def test_two_concurrent_confirms_on_two_connections_book_once(tmp_path, clock, store):
    first = Booking(Bookings(connect(tmp_path / "b.db")), now=clock)
    second = Booking(Bookings(connect(tmp_path / "b.db")), now=clock)
    first.remember_offers(ALICE, ALL)
    for i in range(10):
        out = flight(f"FL-OUT-C{i}", 21_000)  # a new trip each time: the same one cannot be booked twice
        first.remember_offers(ALICE, [out])
        proposal_id = first.propose_trip(ALICE, flight_offer_id=out.id, return_flight_offer_id=BACK.id, hotel_offer_id=HOTEL.id).proposal.id
        barrier = threading.Barrier(2)

        def confirm(service: Booking):
            barrier.wait()  # both start together
            return service.confirm(ALICE, proposal_id)

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(confirm, [first, second]))
        assert sorted(o.status for o in outcomes) == ["already_confirmed", "confirmed"]
        assert outcomes[0].trip == outcomes[1].trip
    assert len(store.trips(ALICE)) == 10
    assert len(store.expenses(ALICE)) == 30


def test_confirm_uses_the_snapshot_not_a_new_search(tmp_path, clock):
    class Provider:
        price = 21_000

        def search_flights(self, origins, destinations, day):
            return [flight("FL-LIVE", self.price)]

        def search_hotels(self, city, check_in, check_out):
            return []

    provider = Provider()
    catalog = Catalog(provider)
    booking = Booking(Bookings(connect(tmp_path / "b.db")), now=clock)
    booking.remember_offers(ALICE, [p.offer for p in catalog.flights("TLV", "BER", date(2026, 12, 7))])
    proposal_id = booking.propose_trip(ALICE, flight_offer_id="FL-LIVE").proposal.id
    # The provider's price moves and the user searches again before confirming.
    provider.price = 59_000
    booking.remember_offers(ALICE, [p.offer for p in catalog.flights("TLV", "BER", date(2026, 12, 7))])
    trip = booking.confirm(ALICE, proposal_id).trip
    assert trip.total_cents == 21_000
    assert trip.plan.outbound.price_cents == 21_000


def test_an_expired_proposal_cannot_be_confirmed(booking, clock, store):
    proposal_id = propose_round_trip(booking)
    clock.at = START + PROPOSAL_TTL  # expires exactly now
    outcome = booking.confirm(ALICE, proposal_id)
    assert (outcome.status, outcome.state, outcome.trip) == ("not_pending", "expired", None)
    assert "expired" in outcome.message
    assert store.trips(ALICE) == [] and store.expenses(ALICE) == []


def test_a_proposal_just_before_it_expires_can_be_confirmed(booking, clock):
    proposal_id = propose_round_trip(booking)
    clock.at = START + PROPOSAL_TTL - timedelta(microseconds=1)
    assert booking.confirm(ALICE, proposal_id).status == "confirmed"


def test_a_cancelled_proposal_cannot_be_confirmed(booking, store):
    proposal_id = propose_round_trip(booking)
    assert booking.cancel(ALICE, proposal_id).status == "cancelled"
    outcome = booking.confirm(ALICE, proposal_id)
    assert (outcome.status, outcome.state) == ("not_pending", "cancelled")
    assert "cancelled" in outcome.message
    assert store.trips(ALICE) == []


def test_a_soft_violation_with_a_reason_is_sent_for_review_on_confirm(booking):
    proposal_id = booking.propose_trip(ALICE, flight_offer_id=PRICEY.id, business_reason="Only flight that day").proposal.id
    outcome = booking.confirm(ALICE, proposal_id)
    assert (outcome.status, outcome.trip.status) == ("confirmed", "sent_for_review")
    assert outcome.message.startswith("Sent to your manager for review, confirmation ")
    assert booking.card(ALICE, proposal_id)["status"] == "sent_for_review"


# cancel


def test_cancel_is_idempotent_and_cannot_undo_a_confirmed_proposal(booking):
    proposal_id = propose_round_trip(booking)
    first, again = booking.cancel(ALICE, proposal_id), booking.cancel(ALICE, proposal_id)
    assert (first.status, again.status) == ("cancelled", "already_cancelled")
    assert first.message == "Proposal cancelled."
    confirmed_id = propose_round_trip(booking)
    booking.confirm(ALICE, confirmed_id)
    outcome = booking.cancel(ALICE, confirmed_id)
    assert outcome.status == "not_pending"
    assert "already confirmed" in outcome.message
    assert booking.card(ALICE, confirmed_id)["status"] == "confirmed"


# Rule 5: a user only reaches their own proposals


def test_another_users_proposal_behaves_exactly_like_an_unknown_id(booking, store):
    proposal_id = propose_round_trip(booking)
    for user, pid in [(BOB, proposal_id), (ALICE, "no-such-id")]:
        assert booking.confirm(user, pid).status == "not_found"
        assert booking.cancel(user, pid).status == "not_found"
        assert booking.card(user, pid) is None
    assert booking.confirm(BOB, proposal_id).message == booking.confirm(ALICE, "no-such-id").message
    assert booking.cancel(BOB, proposal_id).message == booking.cancel(ALICE, "no-such-id").message
    assert booking.state_for(BOB) == ""
    assert store.trips(BOB) == [] and store.trips(ALICE) == []
    assert booking.card(ALICE, proposal_id)["status"] == "pending"  # untouched


# card


def test_the_card_of_a_pending_proposal(booking):
    proposal_id = propose_round_trip(booking)
    assert booking.card(ALICE, proposal_id) == {
        "kind": "trip_proposal",
        "proposal_id": proposal_id,
        "status": "pending",
        "outbound": OUT.model_dump(mode="json"),
        "return_flight": BACK.model_dump(mode="json"),
        "hotel": HOTEL.model_dump(mode="json"),
        "total_cents": 47_000,
        "currency": "EUR",
        "policy": {"level": "ok", "violations": []},
        "business_reason": None,
        "expires_at": (START + PROPOSAL_TTL).isoformat(),
        "confirmation_code": None,
        "simulated": True,
        "proposal_kind": "trip",
        "variant": "trip",
        "trip_id": None,
        "difference_cents": None,
        "changes": [],
        "title": "Tel Aviv to Berlin",
        "dates": "7–9 Dec 2026",
    }
    assert OUT.model_dump(mode="json")["duration_minutes"] == 240  # so the card shows each flight's duration


def test_the_card_status_follows_the_database_and_the_clock(booking, clock):
    pending, cancelled, confirmed = (
        booking.propose_trip(ALICE, **ids).proposal.id
        for ids in ({"hotel_offer_id": HOTEL.id}, {"flight_offer_id": OUT.id}, {"flight_offer_id": CHEAPER_OUT.id})
    )
    booking.cancel(ALICE, cancelled)
    code = booking.confirm(ALICE, confirmed).trip.confirmation_code
    assert [booking.card(ALICE, p)["status"] for p in (pending, cancelled, confirmed)] == ["pending", "cancelled", "confirmed"]
    assert booking.card(ALICE, confirmed)["confirmation_code"] == code
    clock.at = START + PROPOSAL_TTL
    assert [booking.card(ALICE, p)["status"] for p in (pending, cancelled, confirmed)] == ["expired", "cancelled", "confirmed"]


def test_the_card_of_a_soft_violation_shows_the_policy_and_the_reason(booking):
    proposal_id = booking.propose_trip(ALICE, hotel_offer_id=PRICEY_HOTEL.id, business_reason="Conference hotel").proposal.id
    card = booking.card(ALICE, proposal_id)
    assert card["policy"] == {
        "level": "soft",
        "violations": [{"rule": "hotel_nightly_cap", "message": "Hotels are capped at €200 a night; this one is €245 a night."}],
    }
    assert card["business_reason"] == "Conference hotel"
    assert (card["outbound"], card["return_flight"], card["total_cents"]) == (None, None, 49_000)


# state_for


def test_state_for_lists_pending_proposals_then_the_trip_after_confirm(booking, clock):
    assert booking.state_for(ALICE) == ""
    proposal_id = propose_round_trip(booking)
    before = booking.state_for(ALICE)
    assert proposal_id in before and "€470" in before and "2026-11-29 10:30" in before
    assert "Trip" not in before
    trip = booking.confirm(ALICE, proposal_id).trip
    after = booking.state_for(ALICE)
    assert proposal_id not in after
    for text in (f"Trip {trip.id}", "TLV-BER", "BER-TLV", "Budget House Berlin", "2026-12-07", "2026-12-09",
                 "booked", "€470", trip.confirmation_code):
        assert text in after
    assert booking.state_for(BOB) == ""


def test_state_for_leaves_out_expired_and_cancelled_proposals(booking, clock):
    cancelled = propose_round_trip(booking)
    booking.cancel(ALICE, cancelled)
    propose_round_trip(booking)
    clock.at = START + PROPOSAL_TTL
    assert booking.state_for(ALICE) == ""


def test_newest_pending_is_the_latest_proposal_still_pending(booking):
    assert booking.newest_pending(ALICE) is None
    older, newer = propose_round_trip(booking), booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal.id
    assert booking.newest_pending(ALICE) == newer
    booking.cancel(ALICE, newer)
    assert booking.newest_pending(ALICE) == older
    assert booking.newest_pending(BOB) is None


# trips and expenses, as the model and the cards see them


def test_trips_are_this_users_newest_first_with_their_snapshot(booking, clock):
    hotel_only = booking.confirm(ALICE, booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal.id).trip
    clock.at = START + timedelta(minutes=5)
    round_trip = booking.confirm(ALICE, propose_round_trip(booking)).trip
    assert booking.trips(ALICE) == [
        {
            "id": round_trip.id, "status": "booked", "confirmation_code": round_trip.confirmation_code,
            "total_cents": 47_000, "currency": "EUR",
            "outbound": OUT.model_dump(mode="json"), "return_flight": BACK.model_dump(mode="json"),
            "hotel": HOTEL.model_dump(mode="json"), "created_at": "2026-11-29T10:05:00Z",
            "title": "Tel Aviv to Berlin", "dates": "7–9 Dec 2026",
        },
        {
            "id": hotel_only.id, "status": "booked", "confirmation_code": hotel_only.confirmation_code,
            "total_cents": 8_000, "currency": "EUR",
            "outbound": None, "return_flight": None, "hotel": HOTEL.model_dump(mode="json"),
            "created_at": "2026-11-29T10:00:00Z", "title": "Berlin", "dates": "7–9 Dec 2026",
        },
    ]
    assert booking.trips(BOB) == []


def test_expenses_are_this_users_with_their_total(booking):
    assert booking.expenses(ALICE) == {"expenses": [], "total_cents": 0, "currency": None}
    trip = booking.confirm(ALICE, propose_round_trip(booking)).trip
    assert booking.expenses(ALICE) == {
        "expenses": [
            {"id": e_id, "trip_id": trip.id, "description": description, "amount_cents": amount, "currency": "EUR",
             "created_at": "2026-11-29T10:00:00Z"}
            for e_id, (description, amount) in enumerate(
                [("Flight TLV-BER, El Al LY 303", 21_000), ("Flight BER-TLV, El Al LY 304", 18_000),
                 ("Hotel Budget House Berlin, 2 nights", 8_000)], start=1,
            )
        ],
        "total_cents": 47_000,
        "currency": "EUR",
    }
    assert booking.expenses(BOB) == {"expenses": [], "total_cents": 0, "currency": None}


def test_expenses_in_two_currencies_have_no_single_total(booking):
    booking.confirm(ALICE, booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal.id)
    booking.confirm(ALICE, booking.propose_trip(ALICE, hotel_offer_id=USD_HOTEL.id).proposal.id)
    mixed = booking.expenses(ALICE)
    assert [e["currency"] for e in mixed["expenses"]] == ["EUR", "USD"]
    assert (mixed["total_cents"], mixed["currency"]) == (0, None)


# Cancel a booked trip


def test_a_cancellation_is_only_proposed_then_confirm_cancels_the_trip_and_refunds_it(booking, store):
    trip = book_round_trip(booking)
    outcome = booking.propose_trip_cancellation(ALICE, trip.id)
    proposal = outcome.proposal
    assert outcome.status == "proposed"
    assert (proposal.kind, proposal.trip_id, proposal.total_cents, proposal.plan) == ("trip_cancellation", trip.id, 47_000, trip.plan)
    assert (proposal.violations, proposal.requires_review, proposal.changes) == ([], False, [])
    assert store.trip(ALICE, trip.id)["status"] == "booked"  # proposing cancels nothing
    done = booking.confirm(ALICE, proposal.id)
    assert (done.status, done.trip.id, done.trip.status) == ("confirmed", trip.id, "cancelled")
    assert (done.trip.plan, done.trip.total_cents) == (trip.plan, 47_000)  # kept as the record
    assert done.message == "Your trip is cancelled, with a refund of €470. It's a simulated cancellation, so no money moves."
    assert [(e["description"], e["amount_cents"]) for e in store.expenses(ALICE)][3:] == [("Refund: trip cancelled", -47_000)]
    assert booking.expenses(ALICE)["total_cents"] == 0
    assert [(t["id"], t["status"]) for t in booking.trips(ALICE)] == [(trip.id, "cancelled")]
    again = booking.confirm(ALICE, proposal.id)
    assert (again.status, again.trip) == ("already_confirmed", done.trip)
    assert "cancellation is already confirmed" in again.message
    assert len(store.expenses(ALICE)) == 4


def test_two_changes_then_a_cancellation_keep_the_total_and_the_expenses_in_step(booking):
    trip = book_round_trip(booking)  # €470
    later_out = flight("FL-OUT-4", 23_500, number="LY 309")
    booking.remember_offers(ALICE, [later_out])
    for new, total in ((CHEAPER_OUT, 43_000), (later_out, 49_500)):
        done = booking.confirm(ALICE, booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=new.id).proposal.id)
        assert (done.status, done.trip.total_cents, booking.expenses(ALICE)["total_cents"]) == ("confirmed", total, total)
    done = booking.confirm(ALICE, booking.propose_trip_cancellation(ALICE, trip.id).proposal.id)
    assert (done.trip.status, done.trip.total_cents) == ("cancelled", 49_500)
    assert done.message.startswith("Your trip is cancelled, with a refund of €495.")
    assert sum(e["amount_cents"] for e in booking.expenses(ALICE)["expenses"]) == 0


def test_a_cancelled_trip_cannot_be_cancelled_or_changed_again(booking):
    trip = book_round_trip(booking)
    booking.confirm(ALICE, booking.propose_trip_cancellation(ALICE, trip.id).proposal.id)
    with pytest.raises(BookingError, match="is cancelled"):
        booking.propose_trip_cancellation(ALICE, trip.id)
    with pytest.raises(BookingError, match="is cancelled"):
        booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id)


def test_a_trip_that_already_started_cannot_be_cancelled(booking, clock):
    trip = book_round_trip(booking)
    hotel_only = booking.confirm(ALICE, booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal.id).trip
    clock.at = datetime(2026, 12, 7, tzinfo=UTC)  # the hotel's check-in day starts; OUT departs at 08:00
    assert booking.propose_trip_cancellation(ALICE, trip.id).status == "proposed"
    with pytest.raises(BookingError, match="already started"):
        booking.propose_trip_cancellation(ALICE, hotel_only.id)
    clock.at = datetime(2026, 12, 7, 8, tzinfo=UTC)
    with pytest.raises(BookingError, match="already started"):
        booking.propose_trip_cancellation(ALICE, trip.id)


@pytest.mark.parametrize("first", ["change", "cancellation"])
def test_confirming_one_proposal_on_a_trip_makes_the_others_on_it_unconfirmable(booking, store, first):
    trip = book_round_trip(booking)
    proposals = {
        "change": booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).proposal.id,
        "cancellation": booking.propose_trip_cancellation(ALICE, trip.id).proposal.id,
    }
    new_trip = booking.propose_trip(ALICE, hotel_offer_id=HOTEL.id).proposal.id  # not on this trip: untouched
    [second] = set(proposals) - {first}
    assert booking.confirm(ALICE, proposals[first]).status == "confirmed"
    stale = booking.confirm(ALICE, proposals[second])
    assert (stale.status, stale.state) == ("not_pending", "cancelled")
    assert booking.card(ALICE, proposals[second])["status"] == "cancelled"
    assert booking.card(ALICE, new_trip)["status"] == "pending"
    assert len(store.expenses(ALICE)) == 4


# The cards and the state of a change and a cancellation


def test_the_card_of_a_flight_change_shows_the_plan_after_it_and_what_it_replaces(booking):
    trip = book_round_trip(booking)
    proposal_id = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).proposal.id
    card = booking.card(ALICE, proposal_id)
    assert {k: card[k] for k in ("kind", "status", "proposal_kind", "variant", "trip_id", "difference_cents", "changes")} == {
        "kind": "trip_proposal", "status": "pending", "proposal_kind": "flight_change", "variant": "flight_change", "trip_id": trip.id,
        "difference_cents": -4_000, "changes": [{"item": "outbound", "previous": OUT.model_dump(mode="json")}],
    }
    assert (card["outbound"], card["return_flight"], card["hotel"]) == (
        CHEAPER_OUT.model_dump(mode="json"), BACK.model_dump(mode="json"), HOTEL.model_dump(mode="json"),
    )
    assert (card["total_cents"], card["confirmation_code"]) == (43_000, trip.confirmation_code)
    assert card["changes"][0]["previous"]["duration_minutes"] == 240
    assert (card["title"], card["dates"]) == ("Tel Aviv to Berlin", "7–9 Dec 2026")
    booking.confirm(ALICE, proposal_id)
    assert refresh([card], booking, ALICE)[0]["status"] == "confirmed"


def test_the_card_of_a_cancellation_shows_the_trip_and_its_refund(booking):
    trip = book_round_trip(booking)
    proposal_id = booking.propose_trip_cancellation(ALICE, trip.id).proposal.id
    card = booking.card(ALICE, proposal_id)
    assert {k: card[k] for k in ("proposal_kind", "variant", "trip_id", "difference_cents", "changes")} == {
        "proposal_kind": "trip_cancellation", "variant": "trip_cancellation", "trip_id": trip.id, "difference_cents": -47_000, "changes": [],
    }
    assert (card["outbound"], card["hotel"], card["total_cents"]) == (OUT.model_dump(mode="json"), HOTEL.model_dump(mode="json"), 47_000)
    assert card["policy"] == {"level": "ok", "violations": []}
    assert (card["title"], card["dates"]) == ("Tel Aviv to Berlin", "7–9 Dec 2026")
    booking.cancel(ALICE, proposal_id)
    assert refresh([card], booking, ALICE)[0]["status"] == "cancelled"


def test_state_for_says_what_each_pending_proposal_does_and_shows_a_cancelled_trip(booking):
    trip = book_round_trip(booking)
    new_trip = booking.propose_trip(ALICE, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id).proposal.id
    change = booking.propose_trip_update(ALICE, trip.id, outbound_offer_id=CHEAPER_OUT.id).proposal.id
    cancellation = booking.propose_trip_cancellation(ALICE, trip.id).proposal.id
    state = booking.state_for(ALICE)
    assert f"- Proposal {new_trip}: a new trip, total €390," in state
    assert f"- Proposal {change}: a flight change on trip {trip.id}, new total €430," in state
    assert f"- Proposal {cancellation}: a cancellation of trip {trip.id}, refund €470," in state
    booking.confirm(ALICE, cancellation)
    state = booking.state_for(ALICE)
    assert f"Trip {trip.id}:" in state and "Status: cancelled." in state
    assert change not in state  # no longer pending
