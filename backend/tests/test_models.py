from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.domain.models import FlightOffer

DEPART = datetime(2026, 12, 7, 8)


def flight(arrive_at: datetime, depart_at: datetime = DEPART) -> FlightOffer:
    return FlightOffer(
        id="f1", origin="TLV", destination="BER", depart_at=depart_at, arrive_at=arrive_at,
        airline="El Al", flight_number="LY 303", stops=0, cabin="economy", price_cents=30_000, currency="EUR", source="fallback",
    )


def test_a_flight_that_lands_after_it_departs_is_valid():
    assert flight(DEPART + timedelta(hours=4)).arrive_at == datetime(2026, 12, 7, 12)


@pytest.mark.parametrize("arrive_at", [DEPART, DEPART - timedelta(minutes=1)], ids=["at departure", "before departure"])
def test_a_flight_that_does_not_land_after_it_departs_is_invalid(arrive_at):
    with pytest.raises(ValidationError, match="arrive_at must be after depart_at"):
        flight(arrive_at)


@pytest.mark.parametrize(
    ("depart_at", "arrive_at"),
    [(DEPART, datetime(2026, 12, 7, 12, tzinfo=UTC)), (DEPART.replace(tzinfo=UTC), datetime(2026, 12, 7, 12))],
    ids=["only arrival has a time zone", "only departure has a time zone"],
)
def test_a_flight_whose_two_times_differ_in_time_zone_awareness_is_invalid(depart_at, arrive_at):
    with pytest.raises(ValidationError, match="both have a time zone or neither"):
        flight(arrive_at, depart_at)


def test_a_flight_knows_how_long_it_takes_and_shows_it():
    offer = flight(DEPART + timedelta(hours=4, minutes=41))
    assert offer.duration_minutes == 281
    assert offer.model_dump(mode="json")["duration_minutes"] == 281


def test_stored_flight_json_loads_with_or_without_the_duration():
    offer = flight(DEPART + timedelta(hours=4))
    old = offer.model_dump(mode="json")
    del old["duration_minutes"]  # a row stored before the duration existed
    assert FlightOffer.model_validate_json(offer.model_dump_json()) == offer
    assert FlightOffer.model_validate(old) == offer
