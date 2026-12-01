from datetime import date

import pytest

from app.services.airports import UnknownLocation
from app.services.catalog import Catalog
from app.services.providers.fallback import FallbackProvider

DAY = date(2026, 12, 7)
OUT = date(2026, 12, 9)


@pytest.fixture
def catalog() -> Catalog:
    return Catalog(FallbackProvider())


def test_same_query_twice_gives_identical_picks(catalog):
    assert catalog.flights("Tel Aviv", "Berlin", DAY) == catalog.flights("Tel Aviv", "Berlin", DAY)


def test_three_distinct_picks_starting_with_best_overall(catalog):
    picks = catalog.flights("Tel Aviv", "Berlin", DAY)
    assert len(picks) == 3
    assert picks[0].label == "best_overall"
    assert len({p.offer.id for p in picks}) == 3


def test_every_offer_is_marked_fallback_and_priced_in_cents(catalog):
    for p in catalog.flights("Tel Aviv", "Berlin", DAY):
        assert p.offer.source == "fallback"
        assert isinstance(p.offer.price_cents, int)
        assert p.reason


def test_hotel_total_is_nightly_times_nights(catalog):
    for p in catalog.hotels("Berlin", DAY, OUT):
        assert p.offer.total_cents == p.offer.nightly_cents * 2
        assert p.offer.lat is not None


def test_city_with_several_airports_searches_every_airport():
    searched = []

    class Recording(FallbackProvider):
        def search_flights(self, origin, destination, day):
            searched.append((origin, destination))
            return super().search_flights(origin, destination, day)

    Catalog(Recording()).flights("London", "Paris", DAY)
    assert set(searched) == {(o, d) for o in ("LHR", "LGW", "STN", "LCY", "LTN", "SEN") for d in ("CDG", "ORY", "BVA", "LBG")}


def test_unknown_city_raises(catalog):
    with pytest.raises(UnknownLocation):
        catalog.hotels("Atlantis", DAY, OUT)


def test_different_days_give_different_flights(catalog):
    a = catalog.flights("Tel Aviv", "Berlin", DAY)
    b = catalog.flights("Tel Aviv", "Berlin", date(2026, 12, 8))
    assert [p.offer.id for p in a] != [p.offer.id for p in b]


CITIES = ["Berlin", "Paris", "Rome", "London", "New York", "Tel Aviv", "Madrid", "Vienna", "Dubai", "Boston"]
DAYS = [date(2026, 12, d) for d in range(7, 15)]


def test_every_generated_flight_lands_after_it_departs_in_naive_local_time():
    for city in [c for c in CITIES if c != "Tel Aviv"]:
        for origin, destination in (("Tel Aviv", city), (city, "Tel Aviv")):
            for day in DAYS:
                for offer in FallbackProvider().search_flights(origin, destination, day):
                    assert offer.arrive_at > offer.depart_at
                    assert offer.depart_at.tzinfo is None and offer.arrive_at.tzinfo is None


def _label(picks, label):
    return next((p for p in picks if p.label == label), None)


def _best(balance: str, closest: str) -> set[str]:
    return {f"Best balance of price and {balance}.{also}" for also in
            ("", " Also the lowest price.", f" Also the {closest}.", f" Also the lowest price and the {closest}.")}


# Every sentence each label may have: only the why, never a number the card already shows.
FLIGHT_REASONS = {
    "best_overall": _best("travel time", "shortest trip"),
    "most_convenient": {"Shortest trip."},
    "cheapest": {"Lowest price."},
    "alternative": {"Another good balance of price and travel time."},
}
HOTEL_REASONS = {
    "best_overall": _best("location", "closest to the center"),
    "most_convenient": {"Closest to the center."},
    "cheapest": {"Lowest price."},
    "alternative": {"Another good balance of price and location."},
}


@pytest.mark.parametrize("city", CITIES)
def test_hotel_labels_are_true_of_all_offers(catalog, city):
    for day in DAYS:
        out = date(2026, 12, day.day + 2)
        offers = FallbackProvider().search_hotels(city, day, out)
        picks = catalog.hotels(city, day, out)
        lowest = min(o.total_cents for o in offers)
        closest = min(o.distance_to_center_km for o in offers)
        best = picks[0]
        cheapest, convenient = _label(picks, "cheapest"), _label(picks, "most_convenient")
        # A label is only given to the true winner among ALL offers ...
        assert cheapest is None or cheapest.offer.total_cents == lowest
        assert convenient is None or convenient.offer.distance_to_center_km == closest
        # ... and when the winner is already the best-overall pick, its reason says so.
        assert cheapest is not None or "the lowest price" in best.reason
        assert convenient is not None or "the closest" in best.reason
        assert len({p.offer.id for p in picks}) == len(picks) == 3
        assert len({o.name for o in offers}) == len(offers)  # no two hotels share a name
        assert all(p.reason in HOTEL_REASONS[p.label] for p in picks), [p.reason for p in picks]


@pytest.mark.parametrize("destination", [c for c in CITIES if c != "Tel Aviv"])
def test_flight_labels_are_true_of_all_offers(catalog, destination):
    from app.services import airports
    for day in DAYS:
        offers = [o for a in airports.resolve(destination) for o in FallbackProvider().search_flights("TLV", a.code, day)]
        picks = catalog.flights("Tel Aviv", destination, day)
        lowest = min(o.price_cents for o in offers)
        shortest = min((o.stops, o.arrive_at - o.depart_at) for o in offers)
        best = picks[0]
        cheapest, convenient = _label(picks, "cheapest"), _label(picks, "most_convenient")
        assert cheapest is None or cheapest.offer.price_cents == lowest
        assert convenient is None or (convenient.offer.stops, convenient.offer.arrive_at - convenient.offer.depart_at) == shortest
        assert cheapest is not None or "the lowest price" in best.reason
        assert convenient is not None or "the shortest trip" in best.reason
        # Nothing shown as "cheapest" costs more than another shown pick.
        if cheapest is not None:
            assert all(cheapest.offer.price_cents <= p.offer.price_cents for p in picks)
        assert all(p.reason in FLIGHT_REASONS[p.label] for p in picks), [p.reason for p in picks]
