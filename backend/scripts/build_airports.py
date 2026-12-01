"""Build app/data/airports.csv, the slim airport and city file, from OpenTravelData. Run by hand when the data needs a refresh:

    curl -LO https://raw.githubusercontent.com/opentraveldata/opentraveldata/master/opentraveldata/optd_por_public.csv
    python scripts/build_airports.py optd_por_public.csv
    uv run pytest -q tests/test_airports.py    # the result still finds the cities the app relies on

Keeps active airports that have a page rank (seaplane bases left out) and the cities they serve.
The source is ~13 MB and changes often, so only the slim result is committed.
Data: OpenTravelData (https://github.com/opentraveldata/opentraveldata), CC BY 4.0.

Output rows, one CSV:
- kind "C", a city: code, name (shown to people), country, lat/lng of its centre, rank (OpenTravelData's
  page rank: which city a shared name means), names it is found by (lower case, "|"-separated).
- kind "A", an airport: code, country, lat/lng, cities it serves (space-separated codes, its own city first).
  Airports are in page-rank order, most important first.
"""

import csv
import sys
from pathlib import Path

OUT = Path(__file__).parents[1] / "app" / "data" / "airports.csv"
# The 20 cities the app knew first keep the names it stored: booked trips compare a hotel's city with these as text.
NAMES = {
    "TLV": "Tel Aviv", "BER": "Berlin", "LON": "London", "NYC": "New York", "PAR": "Paris", "ROM": "Rome",
    "AMS": "Amsterdam", "MAD": "Madrid", "BCN": "Barcelona", "LIS": "Lisbon", "VIE": "Vienna", "ZRH": "Zurich",
    "MUC": "Munich", "FRA": "Frankfurt", "ATH": "Athens", "DXB": "Dubai", "SFO": "San Francisco", "BOS": "Boston",
    "CHI": "Chicago", "YTO": "Toronto",
}
COLUMNS = ["kind", "code", "name", "country", "lat", "lng", "rank", "cities", "names"]


def names_of(row: dict) -> set[str]:
    """The names a city row is found by: its name, ascii name, and English and Hebrew alternate names."""
    names = {row["name"], row["asciiname"]}
    for entry in row["alt_name_section"].split("="):  # "lang|name|flags=lang|name|flags=..."
        parts = entry.split("|")
        if len(parts) > 1 and parts[0] in ("en", "he"):
            names.add(parts[1])
    return {n.strip().casefold() for n in names if n.strip()}


def build(rows: list[dict]) -> list[dict]:
    airports = sorted(
        (r for r in rows if "A" in r["location_type"] and not r["date_until"] and r["page_rank"] and r["fcode"] != "AIRS"),
        key=lambda r: (-float(r["page_rank"]), r["iata_code"]),
    )
    city_rows = {(r["iata_code"], r["geoname_id"]): r for r in rows if "C" in r["location_type"] and not r["date_until"]}
    cities: dict[str, dict] = {}
    out_airports = []
    for airport in airports:
        served = []
        for detail in airport["city_detail_list"].split("="):  # "code|geoname id|name|...=..."; its own city first
            code, geoname_id = detail.split("|")[:2]
            row = city_rows.get((code, geoname_id))
            if row is None:  # a handful of cities have no row of their own
                continue
            # One code may name two places (AMS: Amsterdam and Schiphol): the first one seen is shown, both names find it.
            city = cities.setdefault(code, {
                "kind": "C", "code": code, "name": NAMES.get(code, row["name"]), "country": row["country_name"],
                "lat": row["latitude"], "lng": row["longitude"], "rank": 0.0, "names": set(),
            })
            city["rank"] = max(city["rank"], float(row["page_rank"] or 0))
            city["names"] |= names_of(row) | {city["name"].casefold()}
            served.append(code)
        if served:
            out_airports.append({
                "kind": "A", "code": airport["iata_code"], "country": airport["country_name"],
                "lat": airport["latitude"], "lng": airport["longitude"], "cities": " ".join(served),
            })
    out_cities = [
        {**city, "rank": f"{city['rank']:.6g}", "names": "|".join(sorted(city["names"]))}
        for _, city in sorted(cities.items())
    ]
    return out_cities + out_airports


def main(source: str) -> None:
    with open(source, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="^"))
    out = build(rows)
    with OUT.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(out)
    print(f"{OUT}: {sum(r['kind'] == 'C' for r in out)} cities, {sum(r['kind'] == 'A' for r in out)} airports")


if __name__ == "__main__":
    main(sys.argv[1])
