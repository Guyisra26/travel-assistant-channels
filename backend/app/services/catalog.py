"""Search, then narrow many offers down to three picks with a reason each.

"Three picks, not three hundred": best overall, then the most convenient and the
cheapest when they are different offers, then alternatives.
The reasons are sentences built by code from the offer's own numbers, so the
model has nothing to invent.
"""

from collections.abc import Callable
from datetime import date
from typing import TypeVar

from app.domain.models import FlightOffer, HotelOffer, Pick
from app.services import airports
from app.services.providers.base import SearchProvider

OfferT = TypeVar("OfferT", FlightOffer, HotelOffer)


def _euros(cents: int) -> str:
    return f"€{cents // 100}"


def _duration(offer: FlightOffer) -> str:
    minutes = int((offer.arrive_at - offer.depart_at).total_seconds() // 60)
    return f"{minutes // 60}h {minutes % 60:02d}m"


def _stops(offer: FlightOffer) -> str:
    return "nonstop" if offer.stops == 0 else f"{offer.stops} stop{'s' if offer.stops > 1 else ''}"


def _three_picks(
    offers: list[OfferT],
    price: Callable[[OfferT], float],
    convenience: Callable[[OfferT], tuple],
    reasons: dict[str, Callable[[OfferT, bool, bool], str]],
) -> list[Pick[OfferT]]:
    """Up to three distinct offers, each with a label that is true of ALL offers.

    - "best_overall": the best balance of price and convenience. Always first.
    - "most_convenient" / "cheapest": given only to the true winner. If the
      winner is already the best-overall pick, no second offer gets the label;
      the best-overall reason says "It is also the lowest price" instead.
    - "alternative": fills the list up to three, in balance order.

    So a pick labelled "cheapest" is never more expensive than another pick.
    """
    if not offers:
        return []
    by_price = sorted(offers, key=lambda o: (price(o), o.id))
    by_convenience = sorted(offers, key=lambda o: (convenience(o), price(o), o.id))
    price_rank = {o.id: i for i, o in enumerate(by_price)}
    convenience_rank = {o.id: i for i, o in enumerate(by_convenience)}
    by_balance = sorted(offers, key=lambda o: (price_rank[o.id] + convenience_rank[o.id], price(o), o.id))
    lowest_price, best_convenience = price(by_price[0]), convenience(by_convenience[0])

    def pick(label: str, offer: OfferT) -> Pick[OfferT]:
        is_cheapest = price(offer) == lowest_price
        is_most_convenient = convenience(offer) == best_convenience
        return Pick(label=label, reason=reasons[label](offer, is_cheapest, is_most_convenient), offer=offer)

    best = by_balance[0]
    picks = [pick("best_overall", best)]
    taken = {best.id}
    # The true winner of each criterion gets its label, unless an already-shown pick is just as good.
    for label, winner, value in (
        ("most_convenient", by_convenience[0], convenience),
        ("cheapest", by_price[0], price),
    ):
        already_shown = any(value(p.offer) == value(winner) for p in picks)
        if not already_shown:
            picks.append(pick(label, winner))
            taken.add(winner.id)
    for offer in by_balance:
        if len(picks) == 3:
            break
        if offer.id not in taken:
            picks.append(pick("alternative", offer))
            taken.add(offer.id)
    return picks


def _also(is_cheapest: bool, is_most_convenient: bool, convenient_words: str) -> str:
    extras = [w for w, yes in (("the lowest price", is_cheapest), (convenient_words, is_most_convenient)) if yes]
    return f" It is also {' and '.join(extras)}." if extras else ""


class Catalog:
    def __init__(self, provider: SearchProvider) -> None:
        self._provider = provider

    def flights(self, origin_text: str, destination_text: str, day: date) -> list[Pick[FlightOffer]]:
        origins, destinations = airports.resolve(origin_text), airports.resolve(destination_text)
        offers = [
            offer
            for a in origins
            for b in destinations
            if a.code != b.code
            for offer in self._provider.search_flights(a.code, b.code, day)
        ]
        return _three_picks(
            offers,
            price=lambda o: o.price_cents,
            convenience=lambda o: (o.stops, o.arrive_at - o.depart_at),
            reasons={
                "best_overall": lambda o, cheap, conv: (
                    f"{_euros(o.price_cents)}, {_stops(o)}, {_duration(o)}: the best balance of price and travel time."
                    + _also(cheap, conv, "the shortest trip")
                ),
                "most_convenient": lambda o, cheap, conv: f"{_stops(o).capitalize()}, {_duration(o)}: the shortest trip.",
                "cheapest": lambda o, cheap, conv: f"{_euros(o.price_cents)}: the lowest price.",
                "alternative": lambda o, cheap, conv: f"{_euros(o.price_cents)}, {_stops(o)}, {_duration(o)}: another good balance.",
            },
        )

    def hotels(self, city_text: str, check_in: date, check_out: date) -> list[Pick[HotelOffer]]:
        city = airports.city_of(city_text)
        offers = self._provider.search_hotels(city, check_in, check_out)
        return _three_picks(
            offers,
            price=lambda o: o.total_cents,
            convenience=lambda o: (o.distance_to_center_km,),
            reasons={
                "best_overall": lambda o, cheap, conv: (
                    f"{_euros(o.nightly_cents)} a night, {o.distance_to_center_km} km from the center, rated {o.rating}: "
                    "the best balance of price and location." + _also(cheap, conv, "the closest")
                ),
                "most_convenient": lambda o, cheap, conv: f"{o.distance_to_center_km} km from the center: the closest.",
                "cheapest": lambda o, cheap, conv: f"{_euros(o.nightly_cents)} a night: the lowest price.",
                "alternative": lambda o, cheap, conv: (
                    f"{_euros(o.nightly_cents)} a night, {o.distance_to_center_km} km from the center, rated {o.rating}: another good balance."
                ),
            },
        )
