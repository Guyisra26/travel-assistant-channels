import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pytest

from app.domain.models import FlightOffer, HotelOffer
from app.services.booking import PROPOSAL_TTL, Booking, BookingError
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
ALL = [OUT, BACK, HOTEL, PRICEY, BUSINESS, PRICEY_HOTEL, USD_HOTEL]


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


# confirm


def test_confirm_books_the_trip_with_one_expense_per_item(booking, store):
    proposal_id = propose_round_trip(booking)
    outcome = booking.confirm(ALICE, proposal_id)
    assert outcome.status == "confirmed"
    trip = outcome.trip
    assert (trip.status, trip.user_id, trip.total_cents, trip.currency) == ("booked", ALICE, 47_000, "EUR")
    assert re.fullmatch(r"[A-Z0-9]{6}", trip.confirmation_code)
    assert outcome.message == (
        f"Booked. Confirmation {trip.confirmation_code}. Total €470. This is a simulated booking; nothing was purchased."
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
    for _ in range(10):
        proposal_id = propose_round_trip(first)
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

        def search_flights(self, origin, destination, day):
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
    assert outcome.message.startswith("Sent for manager review.")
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
    }


def test_the_card_status_follows_the_database_and_the_clock(booking, clock):
    pending, cancelled, confirmed = propose_round_trip(booking), propose_round_trip(booking), propose_round_trip(booking)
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
    older, newer = propose_round_trip(booking), propose_round_trip(booking)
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
        },
        {
            "id": hotel_only.id, "status": "booked", "confirmation_code": hotel_only.confirmation_code,
            "total_cents": 8_000, "currency": "EUR",
            "outbound": None, "return_flight": None, "hotel": HOTEL.model_dump(mode="json"),
            "created_at": "2026-11-29T10:00:00Z",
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
