import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest

from app.assistant.cards import refresh
from app.domain.models import FlightOffer, HotelOffer, Trip, TripChange, TripPlan
from app.services.booking import PROPOSAL_TTL, Booking, BookingError, trip_dates, trip_title
from app.services.catalog import Catalog
from app.storage.bookings import Bookings
from app.storage.db import connect

ALICE, BOB = "web:alice", "slack:T1:BOB"
START = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)


class Clock:
    """A clock a test moves by hand."""

    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


def flight(id: str, price_cents: int, origin: str = "TLV", destination: str = "BER", cabin: str = "economy",
           currency: str = "EUR", number: str = "LY 303") -> FlightOffer:
    depart = datetime(2026, 12, 7, 8) if origin == "TLV" else datetime(2026, 12, 9, 18)
    return FlightOffer(
        id=id, origin=origin, destination=destination, depart_at=depart, arrive_at=depart + timedelta(hours=4),
        airline="El Al", flight_number=number, stops=0, cabin=cabin, price_cents=price_cents, currency=currency,
        source="fallback",
    )


def hotel(id: str, nightly_cents: int, currency: str = "EUR") -> HotelOffer:
    return HotelOffer(
        id=id, name="Budget House Berlin", city="Berlin", check_in=date(2026, 12, 7), check_out=date(2026, 12, 9),
        nightly_cents=nightly_cents, total_cents=nightly_cents * 2, currency=currency, rating=4.1,
        distance_to_center_km=1.2, lat=52.5, lng=13.4, source="fallback",
    )


OUT = flight("FL-OUT", 21_000)
BACK = flight("FL-BACK", 18_000, origin="BER", destination="TLV", number="LY 304")
HOTEL = hotel("HT-1", 4_000)  # 2 nights: €80
PRICEY = flight("FL-PRICEY", 74_200)
BUSINESS = flight("FL-BIZ", 30_000, cabin="business")
PRICEY_HOTEL = hotel("HT-PRICEY", 24_500)
USD_HOTEL = hotel("HT-USD", 4_000, currency="USD")
CHEAPER_OUT = flight("FL-OUT-2", 17_000, number="LY 305")
ROME = flight("FL-ROME", 20_000, destination="FCO")
USD_OUT = flight("FL-USD", 20_000, currency="USD")
GONE = flight("FL-GONE", 20_000, number="LY 301").model_copy(  # departs at START
    update={"depart_at": datetime(2026, 11, 29, 10), "arrive_at": datetime(2026, 11, 29, 14)}
)
# Offers that do not make one trip with OUT, BACK or each other.
LANDING_BACK = BACK.model_copy(update={"id": "FL-BACK-0", "depart_at": OUT.arrive_at})  # leaves the minute OUT lands
ROME_HOTEL = HOTEL.model_copy(update={"id": "HT-ROME", "city": "Rome"})
EARLY_HOTEL = HOTEL.model_copy(update={"id": "HT-EARLY", "check_in": date(2026, 12, 6)})  # the day before OUT
LATE_HOTEL = HOTEL.model_copy(update={"id": "HT-LATE", "check_out": date(2026, 12, 10)})  # the day after BACK
BACKWARDS_HOTEL = HOTEL.model_copy(update={"id": "HT-BACKWARDS", "check_out": date(2026, 12, 7)})
MONTH_HOTEL = HOTEL.model_copy(update={"id": "HT-30", "check_out": date(2027, 1, 6)})  # 30 nights
LONG_HOTEL = HOTEL.model_copy(update={"id": "HT-31", "check_out": date(2027, 1, 7)})  # 31 nights
# New flights that do not fit the round trip of OUT, BACK and HOTEL.
LATE_OUT = OUT.model_copy(update={"id": "FL-OUT-LATE", "depart_at": datetime(2026, 12, 10, 8), "arrive_at": datetime(2026, 12, 10, 12)})
EARLY_BACK = BACK.model_copy(update={"id": "FL-BACK-EARLY", "depart_at": datetime(2026, 12, 8, 18), "arrive_at": datetime(2026, 12, 8, 22)})
# For adding to a booked trip, or changing its hotel.
OTHER_HOTEL = HOTEL.model_copy(update={"id": "HT-2", "name": "Hotel Mitte", "nightly_cents": 5_000, "total_cents": 10_000})
FROM_ROME = flight("FL-FROM-FCO", 19_000, origin="FCO", destination="TLV")
ALL = [
    OUT, BACK, HOTEL, PRICEY, BUSINESS, PRICEY_HOTEL, USD_HOTEL, CHEAPER_OUT, ROME, USD_OUT, GONE,
    LANDING_BACK, ROME_HOTEL, EARLY_HOTEL, LATE_HOTEL, BACKWARDS_HOTEL, MONTH_HOTEL, LONG_HOTEL, LATE_OUT, EARLY_BACK,
    OTHER_HOTEL, FROM_ROME,
]


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path) -> Bookings:
    """A separate connection to the service's database, to check what it committed."""
    return Bookings(connect(tmp_path / "b.db"))


@pytest.fixture
def booking(tmp_path, clock) -> Booking:
    service = Booking(Bookings(connect(tmp_path / "b.db")), now=clock)
    service.remember_offers(ALICE, ALL)
    return service


def propose_round_trip(booking: Booking, user: str = ALICE) -> str:
    outcome = booking.propose_trip(user, flight_offer_id=OUT.id, return_flight_offer_id=BACK.id, hotel_offer_id=HOTEL.id)
    assert outcome.status == "proposed"
    return outcome.proposal.id


def book_round_trip(booking: Booking, user: str = ALICE) -> Trip:
    return booking.confirm(user, propose_round_trip(booking, user)).trip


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


# Change a flight of a booked trip

ARG = {"outbound": "outbound_offer_id", "return": "return_flight_offer_id", "hotel": "hotel_offer_id"}  # an item's argument of propose_trip_update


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


# A trip's title and dates


NOV_OUT = OUT.model_copy(update={"depart_at": datetime(2026, 11, 28, 8), "arrive_at": datetime(2026, 11, 28, 12)})
DEC_BACK = BACK.model_copy(update={"depart_at": datetime(2026, 12, 2, 18), "arrive_at": datetime(2026, 12, 2, 22)})
NEW_YEAR_HOTEL = HOTEL.model_copy(update={"check_in": date(2026, 12, 30), "check_out": date(2027, 1, 2)})
UNKNOWN_AIRPORT = OUT.model_copy(update={"destination": "XXX"})


@pytest.mark.parametrize(
    ("plan", "title", "dates"),
    [
        (TripPlan(outbound=OUT, return_flight=BACK, hotel=HOTEL), "Tel Aviv to Berlin", "7–9 Dec 2026"),
        (TripPlan(outbound=OUT, hotel=HOTEL), "Tel Aviv to Berlin", "7–9 Dec 2026"),
        (TripPlan(outbound=OUT), "Tel Aviv to Berlin", "7 Dec 2026"),
        (TripPlan(return_flight=BACK), "Berlin to Tel Aviv", "9 Dec 2026"),
        (TripPlan(hotel=HOTEL), "Berlin", "7–9 Dec 2026"),
        (TripPlan(outbound=NOV_OUT, return_flight=DEC_BACK), "Tel Aviv to Berlin", "28 Nov – 2 Dec 2026"),
        (TripPlan(hotel=NEW_YEAR_HOTEL), "Berlin", "30 Dec 2026 – 2 Jan 2027"),
        (TripPlan(outbound=UNKNOWN_AIRPORT), "Tel Aviv to XXX", "7 Dec 2026"),
    ],
    ids=["round trip", "out and hotel", "one way", "return only", "hotel only", "two months", "two years", "unknown airport"],
)
def test_a_trip_has_a_title_and_dates_from_its_plan(plan, title, dates):
    assert (trip_title(plan), trip_dates(plan)) == (title, dates)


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


def test_a_round_trip_may_use_two_airports_of_the_same_city(booking):
    # Paris has CDG and ORY: out to one and back from the other is still one round trip.
    out = flight("FL-TO-CDG", 30_000, destination="CDG")
    back = flight("FL-FROM-ORY", 28_000, origin="ORY", destination="TLV")
    booking.remember_offers(ALICE, [out, back])
    assert booking.propose_trip(ALICE, flight_offer_id=out.id, return_flight_offer_id=back.id).status == "proposed"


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
