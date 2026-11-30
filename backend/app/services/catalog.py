"""Search, then narrow many offers down to three picks with a reason each.

"Three picks, not three hundred": best overall, then the most convenient and the
cheapest when they are different offers, then alternatives.
The reasons are sentences built by code from how the offer compares with the
others, so the model has nothing to invent. They hold no numbers: the card
shows those right next to them.
"""

from collections.abc import Callable
from datetime import date
from typing import TypeVar

from app.domain.models import FlightOffer, HotelOffer, Pick
from app.services import airports
from app.services.providers.base import SearchProvider

OfferT = TypeVar("OfferT", FlightOffer, HotelOffer)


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
      the best-overall reason says "Also the lowest price" instead.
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
    return f" Also {' and '.join(extras)}." if extras else ""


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
                    "Best balance of price and travel time." + _also(cheap, conv, "the shortest trip")
                ),
                "most_convenient": lambda o, cheap, conv: "Shortest trip.",
                "cheapest": lambda o, cheap, conv: "Lowest price.",
                "alternative": lambda o, cheap, conv: "Another good balance of price and travel time.",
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
                    "Best balance of price and location." + _also(cheap, conv, "the closest to the center")
                ),
                "most_convenient": lambda o, cheap, conv: "Closest to the center.",
                "cheapest": lambda o, cheap, conv: "Lowest price.",
                "alternative": lambda o, cheap, conv: "Another good balance of price and location.",
            },
        )
