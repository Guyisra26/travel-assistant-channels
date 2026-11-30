from datetime import date, datetime

import pytest

from app.domain.models import FlightOffer, HotelOffer, PolicyResult
from app.domain.policy import FLIGHT_PRICE_CAP_CENTS, HOTEL_NIGHTLY_CAP_CENTS, check_flight, check_hotel, euros


def flight(price_cents: int = 30_000, cabin: str = "economy") -> FlightOffer:
    return FlightOffer(
        id="f1", origin="TLV", destination="BER", depart_at=datetime(2026, 12, 7, 8), arrive_at=datetime(2026, 12, 7, 12),
        airline="El Al", flight_number="LY 303", stops=0, cabin=cabin, price_cents=price_cents, currency="EUR", source="fallback",
    )


def hotel(nightly_cents: int = 10_000) -> HotelOffer:
    return HotelOffer(
        id="h1", name="Budget House Berlin", city="Berlin", check_in=date(2026, 12, 7), check_out=date(2026, 12, 9),
        nightly_cents=nightly_cents, total_cents=nightly_cents * 2, currency="EUR", rating=4.0,
        distance_to_center_km=1.0, lat=None, lng=None, source="fallback",
    )


OK = PolicyResult(level="ok", rule=None, message=None)


def test_the_caps():
    assert (FLIGHT_PRICE_CAP_CENTS, HOTEL_NIGHTLY_CAP_CENTS) == (60_000, 20_000)


@pytest.mark.parametrize("price", [30_000, FLIGHT_PRICE_CAP_CENTS])
def test_an_economy_flight_up_to_the_cap_is_ok(price):
    assert check_flight(flight(price)) == OK


def test_a_flight_above_the_cap_is_a_soft_violation_naming_both_numbers():
    result = check_flight(flight(74_200))
    assert (result.level, result.rule) == ("soft", "flight_price_cap")
    assert result.message == "Flights are capped at €600 one way; this one is €742."


def test_a_flight_one_cent_above_the_cap_is_a_soft_violation():
    result = check_flight(flight(FLIGHT_PRICE_CAP_CENTS + 1))
    assert result.level == "soft"
    assert "€600.01" in result.message


def test_business_class_is_a_hard_block():
    result = check_flight(flight(30_000, cabin="business"))
    assert (result.level, result.rule) == ("hard", "economy_only")
    assert result.message.endswith(".") and "economy" in result.message.lower()


def test_hard_wins_over_soft():
    result = check_flight(flight(90_000, cabin="business"))
    assert (result.level, result.rule) == ("hard", "economy_only")


@pytest.mark.parametrize("nightly", [10_000, HOTEL_NIGHTLY_CAP_CENTS])
def test_a_hotel_up_to_the_nightly_cap_is_ok(nightly):
    assert check_hotel(hotel(nightly)) == OK


def test_a_hotel_above_the_nightly_cap_is_a_soft_violation_naming_both_numbers():
    result = check_hotel(hotel(24_500))
    assert (result.level, result.rule) == ("soft", "hotel_nightly_cap")
    assert result.message == "Hotels are capped at €200 a night; this one is €245 a night."


@pytest.mark.parametrize(("cents", "shown"), [
    (60_000, "€600"), (60_001, "€600.01"), (0, "€0"), (5, "€0.05"), (-5, "-€0.05"), (-4_000, "-€40"), (-4_050, "-€40.50"),
    (-60_001, "-€600.01"),
])
def test_euros(cents, shown):
    assert euros(cents) == shown
