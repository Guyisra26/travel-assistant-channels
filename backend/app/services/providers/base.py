"""What any search provider must be able to do.

The catalog depends on this interface, not on a concrete provider: the
generated fallback inventory, or a live one that maps its own response shape
into our offer types.
"""

from datetime import date
from typing import Protocol

from app.domain.models import FlightOffer, HotelOffer


class SearchProvider(Protocol):
    def search_flights(self, origins: list[str], destinations: list[str], day: date) -> list[FlightOffer]:
        """Flights on one day from any of the origin airport codes to any of the destination ones: one city to another is one search."""
        ...

    def search_hotels(self, city: str, check_in: date, check_out: date) -> list[HotelOffer]:
        """Hotels in a city (canonical city name) for a stay."""
        ...
