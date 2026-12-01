"""What the booking tests share: a clock, the offers a search showed, the fixtures, and ways to book a trip."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.domain.models import FlightOffer, HotelOffer, Trip
from app.services.booking import Booking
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


ARG = {"outbound": "outbound_offer_id", "return": "return_flight_offer_id", "hotel": "hotel_offer_id"}  # an item's argument of propose_trip_update
