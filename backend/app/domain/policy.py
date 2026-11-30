"""The travel policy: fixed rules decided by code, never by the model.

A soft violation is allowed with a business reason (the trip is then sent for
manager review); a hard one is refused. The messages are built here from the
offer's own numbers, so the model has nothing to invent.
"""

from app.domain.models import FlightOffer, HotelOffer, PolicyResult

# shortcut: the caps are euros and every offer today is in euros; convert first when a provider sells in another currency.
FLIGHT_PRICE_CAP_CENTS = 60_000  # one way
HOTEL_NIGHTLY_CAP_CENTS = 20_000

OK = PolicyResult(level="ok")


def euros(cents: int) -> str:
    """€600 for a whole amount, €600.01 otherwise; -€40 for a refund."""
    if cents < 0:
        return f"-{euros(-cents)}"
    return f"€{cents // 100}" if cents % 100 == 0 else f"€{cents // 100}.{cents % 100:02d}"


def check_flight(offer: FlightOffer) -> PolicyResult:
    """Business class is refused; above the price cap needs a reason. Hard wins over soft."""
    if offer.cabin != "economy":
        return PolicyResult(
            level="hard", rule="economy_only",
            message=f"Only economy class is allowed; this flight is {offer.cabin} class.",
        )
    if offer.price_cents > FLIGHT_PRICE_CAP_CENTS:
        return PolicyResult(
            level="soft", rule="flight_price_cap",
            message=f"Flights are capped at {euros(FLIGHT_PRICE_CAP_CENTS)} one way; this one is {euros(offer.price_cents)}.",
        )
    return OK


def check_hotel(offer: HotelOffer) -> PolicyResult:
    if offer.nightly_cents > HOTEL_NIGHTLY_CAP_CENTS:
        return PolicyResult(
            level="soft", rule="hotel_nightly_cap",
            message=f"Hotels are capped at {euros(HOTEL_NIGHTLY_CAP_CENTS)} a night; this one is {euros(offer.nightly_cents)} a night.",
        )
    return OK
