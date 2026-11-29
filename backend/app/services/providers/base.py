"""What any search provider must be able to do.

The catalog depends on this interface, not on a concrete provider. Today the
only implementation is the generated fallback inventory; a live provider is a
second implementation that maps its own response shape into our offer types.
"""

from datetime import date
from typing import Protocol

from app.domain.models import FlightOffer, HotelOffer


class SearchProvider(Protocol):
    def search_flights(self, origin: str, destination: str, day: date) -> list[FlightOffer]:
        """Flights between two airport codes on one day."""
        ...

    def search_hotels(self, city: str, check_in: date, check_out: date) -> list[HotelOffer]:
        """Hotels in a city (canonical city name) for a stay."""
        ...
