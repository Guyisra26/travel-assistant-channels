"""A trip's title and dates, in words."""

from datetime import date, datetime

import pytest

from app.domain.models import TripPlan
from app.services.trip_text import trip_dates, trip_title
from tests.booking_helpers import BACK, HOTEL, OUT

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
