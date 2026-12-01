"""Real flights: Google Flights results through SerpApi (https://serpapi.com/google-flights-api).

One search is one API call, with every airport of both cities in it, and the free plan has 250 a month. So:
- a result is kept for 30 minutes and shared by every user: the same route on the same day costs one call;
- no flights on that route and day is a result too: an empty list, kept and logged (serpapi_empty), so the user is
  told there are none, never shown invented ones;
- any failure (network, timeout, an HTTP error, searches used up, an answer we cannot read) answers that search
  from the fallback inventory instead, marked "fallback", so the card says "Sample data".
Each real call and each fallback is logged, the fallback with its reason; a bug of ours falls back too, but is logged
as an error with its traceback (serpapi_bug), so it never passes for a network failure. The API key is never logged.

Hotels always come from the fallback.
"""

import json
import logging
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date, datetime

from app.domain.models import FlightOffer, HotelOffer
from app.services.providers.base import SearchProvider

log = logging.getLogger(__name__)

URL = "https://serpapi.com/search.json"
TIMEOUT_SECONDS = 20
NO_RESULTS = "hasn't returned any results"  # how SerpApi says "no flights": an "error", with HTTP 200
KEEP_SECONDS = 30 * 60


def _get(url: str) -> dict:
    """GET a URL and parse its JSON answer."""
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # The body says why (searches used up, a bad key); `from None` drops the error, which holds the URL and so the key.
        raise RuntimeError(f"HTTP {error.code}: {error.read(300).decode(errors='replace')}") from None


def _offer(itinerary: dict, day: date) -> FlightOffer:
    """One Google Flights itinerary as an offer: where the first flight leaves, where the last one lands."""
    segments = itinerary["flights"]
    first, last = segments[0], segments[-1]
    return FlightOffer(
        # The day and every flight number: the same itinerary keeps its id in every search, so a pick the user saw stays bookable.
        id="-".join(["FL", f"{day:%Y%m%d}", *(s["flight_number"].replace(" ", "") for s in segments)]),
        origin=first["departure_airport"]["id"], destination=last["arrival_airport"]["id"],
        # Each is the local time at its airport, as Google gives it ("2026-12-10 06:10"); total_duration is the real flight time.
        depart_at=datetime.fromisoformat(first["departure_airport"]["time"]),
        arrive_at=datetime.fromisoformat(last["arrival_airport"]["time"]),
        duration_minutes=itinerary["total_duration"],
        # Every airline that flies it, once each, in order ("Condor + Finnair"); the number is the first flight's, the one the user boards.
        airline=" + ".join(dict.fromkeys(s["airline"] for s in segments)), flight_number=first["flight_number"],
        stops=len(segments) - 1, cabin="economy",
        price_cents=round(itinerary["price"] * 100), currency="EUR", source="live",
    )


def _offers(answer: dict, origins: list[str], destinations: list[str], day: date) -> list[FlightOffer]:
    """Every itinerary of an answer between the airports asked for, once each. Empty when there are no flights.

    Raises on any other error, and when itineraries came but none could be read: that is a failure, not "no flights".
    """
    if NO_RESULTS in answer.get("error", ""):
        return []
    if "error" in answer:
        raise ValueError(answer["error"])
    offers: dict[str, FlightOffer] = {}
    unreadable = 0
    for itinerary in answer.get("best_flights", []) + answer.get("other_flights", []):
        try:
            offer = _offer(itinerary, day)
        except (KeyError, IndexError, TypeError, ValueError):  # no price, a missing field: skip that one, keep the rest
            unreadable += 1
            continue
        if offer.origin in origins and offer.destination in destinations:
            offers.setdefault(offer.id, offer)  # listed twice: the first (best_flights come first) wins
    if not offers and unreadable:
        raise ValueError(f"no readable flights in the answer (unreadable itineraries: {unreadable})")
    return list(offers.values())


class SerpApiProvider:
    def __init__(
        self, api_key: str, fallback: SearchProvider,
        fetch: Callable[[str], dict] = _get, clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api_key, self._fallback, self._fetch, self._clock = api_key, fallback, fetch, clock
        # (origins, destinations, day) -> (when asked, offers). No user in the key: two people searching one route share a call.
        # shortcut: never emptied, and two identical searches at the very same moment both call; fine at 250 searches a month.
        self._kept: dict[tuple, tuple[float, list[FlightOffer]]] = {}

    def search_flights(self, origins: list[str], destinations: list[str], day: date) -> list[FlightOffer]:
        key = (tuple(origins), tuple(destinations), day)
        if (kept := self._kept.get(key)) and self._clock() - kept[0] < KEEP_SECONDS:
            return kept[1]
        where = f"origins={','.join(origins)} destinations={','.join(destinations)} day={day.isoformat()}"
        params = {
            "engine": "google_flights", "type": 2, "departure_id": ",".join(origins), "arrival_id": ",".join(destinations),
            "outbound_date": day.isoformat(), "currency": "EUR", "hl": "en", "travel_class": 1, "api_key": self._api_key,
        }
        try:
            log.info("serpapi_call %s", where)
            offers = _offers(self._fetch(f"{URL}?{urllib.parse.urlencode(params)}"), origins, destinations, day)
        except (OSError, RuntimeError, ValueError) as error:  # the network, SerpApi's own refusal, an answer we cannot read
            log.warning("serpapi_fallback %s reason=%s: %s", where, type(error).__name__, self._safe(str(error)))
            return self._fallback.search_flights(origins, destinations, day)
        except Exception:  # a bug of ours: the search still answers, but it must not look like "no network" in the log
            log.error("serpapi_bug %s\n%s", where, self._safe(traceback.format_exc()))
            return self._fallback.search_flights(origins, destinations, day)
        if not offers:
            log.info("serpapi_empty %s", where)
        self._kept[key] = (self._clock(), offers)
        return offers

    def _safe(self, text: str) -> str:
        """`text` for the log: an error may quote the URL it failed on, and the URL holds the key."""
        return text.replace(self._api_key, "REDACTED")

    def search_hotels(self, city: str, check_in: date, check_out: date) -> list[HotelOffer]:
        return self._fallback.search_hotels(city, check_in, check_out)
