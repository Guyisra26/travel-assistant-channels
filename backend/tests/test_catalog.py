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


def test_three_distinct_labelled_picks(catalog):
    picks = catalog.flights("Tel Aviv", "Berlin", DAY)
    assert [p.label for p in picks] == ["best_overall", "most_convenient", "cheapest"]
    assert len({p.offer.id for p in picks}) == 3


def test_no_offer_is_cheaper_than_the_cheapest_or_already_picked(catalog):
    picks = catalog.hotels("Berlin", DAY, OUT)
    all_offers = FallbackProvider().search_hotels("Berlin", DAY, OUT)
    picked_before = {p.offer.id for p in picks[:2]}
    cheapest = picks[2].offer
    assert all(o.total_cents >= cheapest.total_cents for o in all_offers if o.id not in picked_before)


def test_every_offer_is_marked_fallback_and_priced_in_cents(catalog):
    for p in catalog.flights("Tel Aviv", "Berlin", DAY):
        assert p.offer.source == "fallback"
        assert isinstance(p.offer.price_cents, int)
        assert p.reason


def test_hotel_total_is_nightly_times_nights(catalog):
    for p in catalog.hotels("Berlin", DAY, OUT):
        assert p.offer.total_cents == p.offer.nightly_cents * 2
        assert p.offer.lat is not None


def test_city_with_several_airports_searches_all(catalog):
    picks = catalog.flights("London", "Berlin", DAY)
    assert picks
    assert all(p.offer.origin in {"LHR", "LGW", "STN"} for p in picks)


def test_unknown_city_raises(catalog):
    with pytest.raises(UnknownLocation):
        catalog.hotels("Atlantis", DAY, OUT)


def test_different_days_give_different_flights(catalog):
    a = catalog.flights("Tel Aviv", "Berlin", DAY)
    b = catalog.flights("Tel Aviv", "Berlin", date(2026, 12, 8))
    assert [p.offer.id for p in a] != [p.offer.id for p in b]


@pytest.mark.parametrize("city", ["Berlin", "Paris", "Rome", "London", "New York", "Tel Aviv"])
def test_hotel_reasons_never_claim_more_than_is_true(catalog, city):
    all_offers = FallbackProvider().search_hotels(city, DAY, OUT)
    lowest = min(o.total_cents for o in all_offers)
    closest = min(o.distance_to_center_km for o in all_offers)
    for p in catalog.hotels(city, DAY, OUT):
        if "the lowest price" in p.reason:
            assert p.offer.total_cents == lowest
        if "the closest" in p.reason:
            assert p.offer.distance_to_center_km == closest


@pytest.mark.parametrize("destination,code", [("Berlin", "BER"), ("Rome", "FCO"), ("Madrid", "MAD")])
def test_flight_reasons_never_claim_more_than_is_true(catalog, destination, code):
    all_offers = FallbackProvider().search_flights("TLV", code, DAY)
    lowest = min(o.price_cents for o in all_offers)
    shortest = min((o.stops, o.arrive_at - o.depart_at) for o in all_offers)
    for p in catalog.flights("Tel Aviv", destination, DAY):
        if "the lowest price" in p.reason:
            assert p.offer.price_cents == lowest
        if "the shortest trip" in p.reason:
            assert (p.offer.stops, p.offer.arrive_at - p.offer.depart_at) == shortest
