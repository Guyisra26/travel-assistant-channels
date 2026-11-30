"""Turn what a person types ("berlin", "TLV", "London") into airports.

Code does this, not the model: a guessed airport code is as bad as a guessed price.
"""

from app.domain.models import Airport


class UnknownLocation(ValueError):
    """The text is not a city or airport code we know."""

    def __init__(self, text: str) -> None:
        super().__init__(f"Unknown location: {text!r}")
        self.text = text


_AIRPORTS = [
    Airport(code="TLV", city="Tel Aviv", country="Israel", lat=32.0114, lng=34.8867),
    Airport(code="BER", city="Berlin", country="Germany", lat=52.3667, lng=13.5033),
    Airport(code="LHR", city="London", country="United Kingdom", lat=51.4700, lng=-0.4543),
    Airport(code="LGW", city="London", country="United Kingdom", lat=51.1537, lng=-0.1821),
    Airport(code="STN", city="London", country="United Kingdom", lat=51.8860, lng=0.2389),
    Airport(code="JFK", city="New York", country="United States", lat=40.6413, lng=-73.7781),
    Airport(code="EWR", city="New York", country="United States", lat=40.6895, lng=-74.1745),
    Airport(code="LGA", city="New York", country="United States", lat=40.7769, lng=-73.8740),
    Airport(code="CDG", city="Paris", country="France", lat=49.0097, lng=2.5479),
    Airport(code="ORY", city="Paris", country="France", lat=48.7262, lng=2.3652),
    Airport(code="FCO", city="Rome", country="Italy", lat=41.8003, lng=12.2389),
    Airport(code="AMS", city="Amsterdam", country="Netherlands", lat=52.3105, lng=4.7683),
    Airport(code="MAD", city="Madrid", country="Spain", lat=40.4983, lng=-3.5676),
    Airport(code="BCN", city="Barcelona", country="Spain", lat=41.2974, lng=2.0833),
    Airport(code="LIS", city="Lisbon", country="Portugal", lat=38.7742, lng=-9.1342),
    Airport(code="VIE", city="Vienna", country="Austria", lat=48.1103, lng=16.5697),
    Airport(code="ZRH", city="Zurich", country="Switzerland", lat=47.4582, lng=8.5555),
    Airport(code="MUC", city="Munich", country="Germany", lat=48.3537, lng=11.7750),
    Airport(code="FRA", city="Frankfurt", country="Germany", lat=50.0379, lng=8.5622),
    Airport(code="ATH", city="Athens", country="Greece", lat=37.9364, lng=23.9445),
    Airport(code="DXB", city="Dubai", country="United Arab Emirates", lat=25.2532, lng=55.3657),
    Airport(code="SFO", city="San Francisco", country="United States", lat=37.6213, lng=-122.3790),
    Airport(code="BOS", city="Boston", country="United States", lat=42.3656, lng=-71.0096),
    Airport(code="ORD", city="Chicago", country="United States", lat=41.9742, lng=-87.9073),
    Airport(code="YYZ", city="Toronto", country="Canada", lat=43.6777, lng=-79.6248),
]
CITIES = sorted({a.city for a in _AIRPORTS})  # every city we know, A to Z

# City centres, for placing hotels and measuring "distance to center".
_CITY_CENTERS = {
    "Tel Aviv": (32.0853, 34.7818),
    "Berlin": (52.5200, 13.4050),
    "London": (51.5074, -0.1278),
    "New York": (40.7580, -73.9855),
    "Paris": (48.8566, 2.3522),
    "Rome": (41.9028, 12.4964),
    "Amsterdam": (52.3676, 4.9041),
    "Madrid": (40.4168, -3.7038),
    "Barcelona": (41.3874, 2.1686),
    "Lisbon": (38.7223, -9.1393),
    "Vienna": (48.2082, 16.3738),
    "Zurich": (47.3769, 8.5417),
    "Munich": (48.1351, 11.5820),
    "Frankfurt": (50.1109, 8.6821),
    "Athens": (37.9838, 23.7275),
    "Dubai": (25.2048, 55.2708),
    "San Francisco": (37.7749, -122.4194),
    "Boston": (42.3601, -71.0589),
    "Chicago": (41.8781, -87.6298),
    "Toronto": (43.6532, -79.3832),
}


def resolve(text: str) -> list[Airport]:
    """All airports for a city name or an airport code. Ignores case and outer spaces."""
    wanted = text.strip().casefold()
    if wanted:
        by_code = [a for a in _AIRPORTS if a.code.casefold() == wanted]
        if by_code:
            return by_code
        by_city = [a for a in _AIRPORTS if a.city.casefold() == wanted]
        if by_city:
            return by_city
    raise UnknownLocation(text)


def city_of(text: str) -> str:
    """The canonical city name for a city name or airport code."""
    return resolve(text)[0].city


def city_center(city: str) -> tuple[float, float]:
    return _CITY_CENTERS[city_of(city)]
