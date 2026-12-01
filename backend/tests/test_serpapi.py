"""The live flight provider, with no network: every test hands it a fake fetch (or a fake urlopen).

The fixture follows SerpApi's documented Google Flights response (https://serpapi.com/google-flights-api).
It was written by hand from that page, not saved from a live call: no test may spend the quota.
"""

import io
import json
import urllib.error
import urllib.parse
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic_ai.messages import ToolCallPart

from app.assistant.agent import build_agent
from app.assistant.runner import Runner
from app.bootstrap import search_provider
from app.config import Settings
from app.domain.models import FlightOffer
from app.services import airports
from app.services.booking import Booking
from app.services.catalog import Catalog
from app.services.providers import serpapi
from app.services.providers.fallback import FallbackProvider
from app.services.providers.serpapi import SerpApiProvider
from app.storage.bookings import Bookings
from app.storage.conversations import Conversations
from app.storage.db import connect
from tests.fakes import scripted

DAY = date(2026, 12, 10)
KEY = "test-key-not-real"
ANSWER = json.loads((Path(__file__).parent / "fixtures" / "serpapi_google_flights_tlv_ber.json").read_text(encoding="utf-8"))
LOGGER = "app.services.providers.serpapi"


class Fetch:
    """Answers every request with `answer` (raises it, when it is an exception) and records each URL asked for."""

    def __init__(self, answer: dict | Exception = ANSWER) -> None:
        self.answer, self.urls = answer, []

    def __call__(self, url: str) -> dict:
        self.urls.append(url)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def provider(fetch: Fetch, clock=lambda: 0.0) -> SerpApiProvider:
    return SerpApiProvider(KEY, fallback=FallbackProvider(), fetch=fetch, clock=clock)


def live(id, depart, arrive, minutes, airline, number, stops, euros) -> FlightOffer:
    return FlightOffer(
        id=id, origin="TLV", destination="BER", depart_at=datetime.fromisoformat(depart), arrive_at=datetime.fromisoformat(arrive),
        duration_minutes=minutes, airline=airline, flight_number=number, stops=stops, cabin="economy",
        price_cents=euros * 100, currency="EUR", source="live",
    )


def test_a_google_flights_answer_maps_to_live_offers():
    assert provider(Fetch()).search_flights(["TLV"], ["BER"], DAY) == [
        live("FL-20261210-LY2371", "2026-12-10 06:10", "2026-12-10 09:40", 270, "El Al", "LY 2371", 0, 312),
        # 6h10 on the clocks, 7h10 in the air and on the ground: the duration is SerpApi's, not the clock difference.
        live("FL-20261210-LH691-LH196", "2026-12-10 05:00", "2026-12-10 11:10", 430, "Lufthansa", "LH 691", 1, 248),
        live("FL-20261210-W62328", "2026-12-10 23:55", "2026-12-11 03:20", 265, "Wizz Air", "W6 2328", 0, 139),
        live("FL-20261210-TK785-TK1721", "2026-12-10 07:15", "2026-12-10 13:00", 405, "Turkish Airlines", "TK 785", 1, 205),
        # Left out: an itinerary with no price, and the El Al flight listed a second time.
    ]


def test_one_request_asks_for_one_way_economy_in_euros_from_every_airport_to_every_airport():
    fetch = Fetch()
    provider(fetch).search_flights(["LHR", "LGW"], ["JFK", "EWR", "LGA"], DAY)
    [url] = fetch.urls
    parts = urllib.parse.urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "serpapi.com", "/search.json")
    assert dict(urllib.parse.parse_qsl(parts.query)) == {
        "engine": "google_flights", "type": "2", "departure_id": "LHR,LGW", "arrival_id": "JFK,EWR,LGA",
        "outbound_date": "2026-12-10", "currency": "EUR", "hl": "en", "travel_class": "1", "api_key": KEY,
    }


def one_flight(origin: str, depart: str, destination: str, arrive: str, minutes: int) -> dict:
    segment = {
        "departure_airport": {"id": origin, "time": depart}, "arrival_airport": {"id": destination, "time": arrive},
        "duration": minutes, "airline": "Finnair", "flight_number": "AY 801", "travel_class": "Economy",
    }
    return {"best_flights": [{"flights": [segment], "total_duration": minutes, "price": 90, "type": "One way"}]}


@pytest.mark.parametrize(
    ("answer", "minutes"),
    [
        (one_flight("HEL", "2026-12-10 08:00", "ARN", "2026-12-10 08:00", 60), 60),  # lands at the time it left
        (one_flight("NRT", "2026-12-10 21:55", "HNL", "2026-12-10 09:50", 475), 475),  # across the date line: lands "earlier"
    ],
    ids=["same local time", "earlier on the clock"],
)
def test_a_westbound_flight_that_lands_at_or_before_its_local_departure_time_is_kept_with_its_real_duration(answer, minutes):
    flights = answer["best_flights"][0]["flights"]
    [offer] = provider(Fetch(answer)).search_flights([flights[0]["departure_airport"]["id"]], [flights[0]["arrival_airport"]["id"]], DAY)
    assert (offer.source, offer.duration_minutes) == ("live", minutes)


def test_an_itinerary_between_airports_that_were_not_asked_for_is_left_out():
    answer = one_flight("HEL", "2026-12-10 08:00", "BMA", "2026-12-10 08:00", 60)  # Stockholm Bromma, not Arlanda
    answer["best_flights"] += one_flight("HEL", "2026-12-10 09:00", "ARN", "2026-12-10 09:00", 60)["best_flights"]
    assert [o.destination for o in provider(Fetch(answer)).search_flights(["HEL"], ["ARN"], DAY)] == ["ARN"]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (urllib.error.URLError("no route to host"), "no route to host"),
        (TimeoutError("The read operation timed out"), "timed out"),
        ({"error": "Invalid API key. Your API key should be here: https://serpapi.com/manage-api-key"}, "Invalid API key"),  # HTTP 200
        ({"best_flights": [{"flights": []}]}, "unreadable itineraries: 1"),
    ],
    ids=["network", "timeout", "other error", "unreadable"],
)
def test_a_failing_search_falls_back_to_sample_flights_and_logs_why(caplog, answer, reason):
    caplog.set_level("INFO", logger=LOGGER)
    fetch = Fetch(answer)
    live_provider = provider(fetch)
    offers = live_provider.search_flights(["TLV"], ["BER"], DAY)
    assert offers == FallbackProvider().search_flights(["TLV"], ["BER"], DAY)
    assert {o.source for o in offers} == {"fallback"}  # so the card says "Sample data"
    [line] = [r.getMessage() for r in caplog.records if "serpapi_fallback" in r.getMessage()]
    assert "origins=TLV destinations=BER day=2026-12-10" in line and reason in line
    live_provider.search_flights(["TLV"], ["BER"], DAY)
    assert len(fetch.urls) == 2  # a failure is not kept: the next search asks again


@pytest.mark.parametrize(
    "answer",
    [
        {"error": "Google Flights hasn't returned any results for this query."},  # SerpApi's "no flights", HTTP 200
        {"best_flights": [], "other_flights": []},
        one_flight("HEL", "2026-12-10 08:00", "ARN", "2026-12-10 09:00", 60),  # readable, but not between the airports asked for
    ],
    ids=["no results", "no itineraries", "other airports only"],
)
def test_no_flights_is_an_empty_result_not_sample_flights_and_is_kept(caplog, answer):
    caplog.set_level("INFO", logger=LOGGER)
    fetch = Fetch(answer)
    live_provider = provider(fetch)
    assert live_provider.search_flights(["TLV"], ["BER"], DAY) == []
    assert [r.getMessage() for r in caplog.records] == [
        "serpapi_call origins=TLV destinations=BER day=2026-12-10", "serpapi_empty origins=TLV destinations=BER day=2026-12-10",
    ]
    assert live_provider.search_flights(["TLV"], ["BER"], DAY) == []
    assert len(fetch.urls) == 1  # kept like any result: the same search asks again only after 30 minutes


def test_an_http_error_falls_back_with_serpapis_own_reason(monkeypatch, caplog):
    caplog.set_level("INFO", logger=LOGGER)

    def out_of_searches(url, timeout):
        assert timeout == 20
        body = io.BytesIO(b'{"error": "Your account has run out of searches."}')
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, body)

    monkeypatch.setattr(serpapi.urllib.request, "urlopen", out_of_searches)  # the real fetch, with no network
    offers = SerpApiProvider(KEY, fallback=FallbackProvider()).search_flights(["TLV"], ["BER"], DAY)
    assert {o.source for o in offers} == {"fallback"}
    assert "HTTP 429" in caplog.text and "Your account has run out of searches." in caplog.text
    assert KEY not in caplog.text


def test_each_real_call_is_logged_once_without_the_key(caplog):
    caplog.set_level("INFO", logger=LOGGER)
    live_provider = provider(Fetch())
    live_provider.search_flights(["TLV"], ["BER"], DAY)
    live_provider.search_flights(["TLV"], ["BER"], DAY)  # from the cache: no call, no line
    assert [r.getMessage() for r in caplog.records] == ["serpapi_call origins=TLV destinations=BER day=2026-12-10"]
    assert KEY not in caplog.text


def test_a_search_is_kept_for_30_minutes_then_asked_again():
    now = [0.0]
    fetch = Fetch()
    live_provider = provider(fetch, clock=lambda: now[0])
    first = live_provider.search_flights(["TLV"], ["BER"], DAY)
    now[0] = 30 * 60 - 1
    assert live_provider.search_flights(["TLV"], ["BER"], DAY) == first
    assert len(fetch.urls) == 1
    now[0] = 30 * 60
    live_provider.search_flights(["TLV"], ["BER"], DAY)
    assert len(fetch.urls) == 2


async def test_two_users_searching_the_same_route_cost_one_provider_call(tmp_path):
    fetch = Fetch()
    search = ToolCallPart("search_flights", {"origin": "Tel Aviv", "destination": "Berlin", "day": DAY.isoformat()})
    runner = Runner(
        agent=build_agent(scripted(search, "Three picks.", search, "Three picks.").model),
        conversations=Conversations(connect(tmp_path / "t.db")),
        catalog=Catalog(provider(fetch)),
        booking=Booking(Bookings(connect(tmp_path / "t.db")), now=lambda: datetime(2026, 12, 1, 10, tzinfo=UTC)),
        today=lambda: date(2026, 12, 1),
    )
    web = await runner.run_turn("web:u1", "flights to Berlin on Dec 10")
    slack = await runner.run_turn("slack:T1:U2", "flights to Berlin on Dec 10")
    assert len(fetch.urls) == 1
    assert web.cards == slack.cards
    assert {p["offer"]["source"] for p in web.cards[0]["picks"]} == {"live"}


def test_hotels_always_come_from_the_generated_inventory():
    stay = (date(2026, 12, 10), date(2026, 12, 12))
    assert provider(Fetch()).search_hotels("Berlin", *stay) == FallbackProvider().search_hotels("Berlin", *stay)


@pytest.mark.parametrize(("key", "kind"), [(None, FallbackProvider), ("a-key", SerpApiProvider)])
def test_flights_are_live_only_when_a_key_is_set(key, kind):
    settings = Settings(model_id="test", database_path=":memory:", cookie_secure=False, serpapi_api_key=key)
    assert type(search_provider(settings)) is kind


def test_every_city_the_assistant_resolves_is_searched_by_its_airport_codes():
    fetch = Fetch()
    Catalog(provider(fetch)).flights("London", "New York", DAY)
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(fetch.urls[0]).query))
    assert query["departure_id"].split(",") == [a.code for a in airports.resolve("London")]
    assert query["arrival_id"].split(",") == [a.code for a in airports.resolve("New York")]


def test_a_real_answer_saved_from_serpapi_maps_whole():
    # Saved from one live search on 2026-12-01 (TLV to every London airport), minus search_metadata. The other fixture is written from the docs.
    answer = json.loads((Path(__file__).parent / "fixtures" / "serpapi_google_flights_tlv_lon_live.json").read_text())
    london = ["LHR", "LGW", "LTN", "LCY", "STN", "SEN"]
    offers = SerpApiProvider(KEY, FallbackProvider(), fetch=lambda url: answer).search_flights(["TLV"], london, DAY)
    assert len(offers) == len(answer["best_flights"]) + len(answer["other_flights"]) == 11  # none unreadable
    first = offers[0]
    assert (first.id, first.origin, first.destination, first.price_cents, first.source) == ("FL-20261210-W95306", "TLV", "LTN", 7_800, "live")
    # 21:30 in Tel Aviv to 00:55 in London is 3h25 on the clocks and 5h25 in the air.
    assert (first.depart_at, first.arrive_at, first.duration_minutes) == (datetime(2026, 12, 10, 21, 30), datetime(2026, 12, 11, 0, 55), 325)


def test_a_bug_in_our_own_code_still_answers_with_sample_flights_but_is_logged_as_an_error_with_its_traceback(caplog):
    caplog.set_level("INFO", logger=LOGGER)
    offers = provider(Fetch(AttributeError("'NoneType' object has no attribute 'get'"))).search_flights(["TLV"], ["BER"], DAY)
    assert {o.source for o in offers} == {"fallback"}
    [record] = [r for r in caplog.records if "serpapi_bug" in r.getMessage()]
    # Not the quiet warning of an expected failure: an error, with where it was raised.
    assert record.levelname == "ERROR" and "Traceback" in record.getMessage() and "origins=TLV destinations=BER" in record.getMessage()
    assert KEY not in caplog.text
    assert not [r for r in caplog.records if "serpapi_fallback" in r.getMessage()]


def test_an_itinerary_names_every_airline_that_flies_it_once_each_in_order():
    answer = json.loads((Path(__file__).parent / "fixtures" / "serpapi_google_flights_tlv_lon_live.json").read_text())
    [connecting] = [i for i in answer["other_flights"] if [s["flight_number"] for s in i["flights"]] == ["GQ 721", "GQ 700"]]
    same = SerpApiProvider(KEY, FallbackProvider(), fetch=lambda url: {"best_flights": [connecting]}).search_flights(["TLV"], ["LGW"], DAY)
    assert [(o.airline, o.flight_number) for o in same] == [("SKY express", "GQ 721")]  # one airline for both flights: named once
    connecting["flights"][1]["airline"] = "Aegean"
    mixed = SerpApiProvider(KEY, FallbackProvider(), fetch=lambda url: {"best_flights": [connecting]}).search_flights(["TLV"], ["LGW"], DAY)
    assert [(o.airline, o.flight_number) for o in mixed] == [("SKY express + Aegean", "GQ 721")]  # the number stays the first flight's
