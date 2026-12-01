"""Turn what a person types ("berlin", "TLV", "LON", "New York", "בודפשט") into airports.

Code does this, not the model: a guessed airport code is as bad as a guessed price.
The data is OpenTravelData's, made slim by scripts/build_airports.py and read once at import.
"""

import csv
from pathlib import Path

from app.domain.models import Airport


class UnknownLocation(ValueError):
    """The text is not a city or airport code we know."""

    def __init__(self, text: str) -> None:
        super().__init__(f"Unknown location: {text!r}")
        self.text = text


with (Path(__file__).parents[1] / "data" / "airports.csv").open(encoding="utf-8", newline="") as _file:
    _ROWS = list(csv.DictReader(_file))
_CITIES = {row["code"]: row for row in _ROWS if row["kind"] == "C"}  # city code -> name, centre, rank, names
# Airport code -> the cities it serves, its own city first. EWR: New York, then Newark.
_SERVES = {row["code"]: row["cities"].split() for row in _ROWS if row["kind"] == "A"}
# By code, most important first. An airport's city is its own city, whichever city it was found by.
_AIRPORTS = {
    row["code"]: Airport(
        code=row["code"], city=_CITIES[_SERVES[row["code"]][0]]["name"], country=row["country"],
        lat=float(row["lat"]), lng=float(row["lng"]),
    )
    for row in _ROWS if row["kind"] == "A"
}
# Lower-case name -> city code. Written from the least to the best-known city, so a shared name ("London") means the best-known one.
_BY_NAME = {
    name: code
    for code, row in sorted(_CITIES.items(), key=lambda item: float(item[1]["rank"]))
    for name in row["names"].split("|")
}


def resolve(text: str) -> list[Airport]:
    """The airport of an airport code; all airports of a city code or a city name. Ignores case and outer spaces.

    A name several cities share means the best-known one (London: England's). The city's own airports come first.
    """
    wanted = text.strip().casefold()
    if wanted.upper() in _AIRPORTS:
        return [_AIRPORTS[wanted.upper()]]
    city = wanted.upper() if wanted.upper() in _CITIES else _BY_NAME.get(wanted)
    if city is None:
        raise UnknownLocation(text)
    serving = [a for a in _AIRPORTS.values() if city in _SERVES[a.code]]
    # shortcut: a city with no airport of its own (Newark, Baltimore) takes the name of the city whose airport it shares; give it its own entry if hotels there matter.
    return sorted(serving, key=lambda a: _SERVES[a.code][0] != city)


def city_of(text: str) -> str:
    """The canonical city name for a city name or airport code."""
    return resolve(text)[0].city


def city_center(city: str) -> tuple[float, float]:
    """The centre of a city (by name or code), for placing hotels and measuring "distance to center"."""
    row = _CITIES[_SERVES[resolve(city)[0].code][0]]
    return float(row["lat"]), float(row["lng"])
