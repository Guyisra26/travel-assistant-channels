"""Generated sample inventory: plausible flights and hotels for any known city and date.

Deterministic: the random generator is seeded from the query itself, so the same
question always gets the same offers. That is what lets a follow-up message
("book the second one") refer to the offers the user just saw.

Every offer is marked source="fallback" so it is never presented as a live price.
"""

import hashlib
import math
import random
from datetime import date, datetime, time, timedelta

from app.domain.models import FlightOffer, HotelOffer
from app.services import airports

_AIRLINES = [("LH", "Lufthansa"), ("LY", "El Al"), ("BA", "British Airways"), ("AF", "Air France"),
             ("KL", "KLM"), ("LX", "Swiss"), ("TK", "Turkish Airlines"), ("UA", "United")]
_HOTEL_FIRST = ["Central", "Grand", "Park", "Riverside", "Old Town", "Station", "Garden", "Market",
                "Harbour", "Royal", "Plaza", "Budget"]
_HOTEL_SECOND = ["Hotel", "Suites", "Inn", "House", "Residence", "Lodge"]


def _rng(*parts: object) -> random.Random:
    """A random generator whose seed is a stable hash of the query."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return random.Random(int(digest[:16], 16))


def _distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two points (haversine formula)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


class FallbackProvider:
    def search_flights(self, origins: list[str], destinations: list[str], day: date) -> list[FlightOffer]:
        return [offer for a in origins for b in destinations if a != b for offer in self._flights(a, b, day)]

    def _flights(self, origin: str, destination: str, day: date) -> list[FlightOffer]:
        """Flights between two airport codes on one day."""
        a, b = airports.resolve(origin)[0], airports.resolve(destination)[0]
        rng = _rng("flights", a.code, b.code, day.isoformat())
        distance = _distance_km(a.lat, a.lng, b.lat, b.lng)
        base_price = 60 + distance * 0.09  # euros, economy, nonstop
        offers = []
        for i in range(rng.randint(6, 10)):
            code, airline = rng.choice(_AIRLINES)
            stops = rng.choice([0, 0, 0, 1, 1, 2] if distance > 3500 else [0, 0, 0, 1])
            cabin = "business" if rng.random() < 0.15 else "economy"
            price = base_price * rng.uniform(0.75, 1.45) * (0.85 if stops else 1.0) * (3.0 if cabin == "business" else 1.0)
            minutes = int(distance / 800 * 60 + 35 + stops * rng.randint(80, 150))
            depart = datetime.combine(day, time(rng.randint(6, 21), rng.choice([0, 15, 30, 45])))
            number = f"{code} {rng.randint(100, 999)}"
            offers.append(FlightOffer(
                id=f"FL-{a.code}-{b.code}-{day:%Y%m%d}-{i}",
                origin=a.code, destination=b.code,
                depart_at=depart, arrive_at=depart + timedelta(minutes=minutes),
                airline=airline, flight_number=number, stops=stops, cabin=cabin,
                price_cents=int(round(price)) * 100, currency="EUR", source="fallback",
            ))
        return offers

    def search_hotels(self, city: str, check_in: date, check_out: date) -> list[HotelOffer]:
        city_name = airports.city_of(city)
        center_lat, center_lng = airports.city_center(city_name)
        nights = (check_out - check_in).days
        # Seeded on the city only: the same hotels exist on every date; prices move with the date.
        rng = _rng("hotels", city_name)
        price_rng = _rng("hotel-prices", city_name, check_in.isoformat())
        offers = []
        # Draw names without repeats, so no two hotels in a city share a name.
        names = rng.sample([f"{first} {second}" for first in _HOTEL_FIRST for second in _HOTEL_SECOND], 10)
        for i in range(rng.randint(6, 10)):
            name = f"{names[i]} {city_name}"
            distance = round(rng.uniform(0.1, 4.0), 1)
            bearing = rng.uniform(0, 2 * math.pi)
            lat = center_lat + (distance / 111) * math.cos(bearing)
            lng = center_lng + (distance / (111 * math.cos(math.radians(center_lat)))) * math.sin(bearing)
            rating = round(rng.uniform(3.2, 4.9), 1)
            # Closer and better-rated hotels cost more; the date nudges the price.
            nightly = (70 + (4.0 - distance) * 35 + (rating - 3.2) * 60) * price_rng.uniform(0.85, 1.2)
            nightly_cents = int(round(nightly)) * 100
            offers.append(HotelOffer(
                id=f"HT-{city_name.replace(' ', '')}-{i}-{check_in:%Y%m%d}-{nights}",
                name=name, city=city_name, check_in=check_in, check_out=check_out,
                nightly_cents=nightly_cents, total_cents=nightly_cents * nights, currency="EUR",
                rating=rating, distance_to_center_km=distance,
                lat=round(lat, 5), lng=round(lng, 5), source="fallback",
            ))
        return offers
