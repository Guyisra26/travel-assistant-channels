import pytest

from app.services.airports import UnknownLocation, city_center, city_of, resolve


def codes(text: str) -> list[str]:
    return [a.code for a in resolve(text)]


def test_city_name_resolves_case_insensitively():
    assert codes("berlin") == ["BER"]


def test_code_resolves_to_itself():
    assert codes("TLV") == ["TLV"]


def test_any_city_with_an_airport_resolves():
    assert codes("Budapest") == ["BUD"]
    assert codes("Frankfurt")[0] == "FRA"


def test_city_with_several_airports_returns_all():
    assert set(codes("London")) == {"LHR", "LGW", "STN", "LCY", "LTN", "SEN"}
    # OpenTravelData counts Stewart (SWF) as a New York airport too.
    assert set(codes("New York")) == {"JFK", "EWR", "LGA", "SWF"}


def test_a_city_code_resolves_to_all_its_airports():
    assert set(codes("LON")) == set(codes("London"))
    assert set(codes("nyc")) == set(codes("New York"))


def test_an_airport_code_resolves_to_that_airport_in_its_city():
    [newark] = resolve("EWR")
    assert (newark.code, newark.city, newark.country) == ("EWR", "New York", "United States")


def test_a_hebrew_name_resolves():
    assert codes("בודפשט") == ["BUD"]


def test_an_ambiguous_name_picks_the_best_known_city():
    assert {a.country for a in resolve("London")} == {"United Kingdom"}  # not London, Ontario
    assert codes("YXU") == ["YXU"]  # its airport code still finds the other one


def test_a_city_that_only_shares_another_citys_airport_takes_that_citys_name():
    assert codes("Newark") == ["EWR"]
    assert city_of("Newark") == "New York"


def test_a_citys_own_airport_comes_first_so_it_keeps_its_name():
    # Fort Lauderdale's airport serves Miami too; Miami is still Miami.
    assert "FLL" in codes("Miami")
    assert city_of("Miami") == "Miami"


# The 20 cities supported before any city could be found, as they were stored: trips and hotels compare these names as text.
FIRST_CITIES = {
    "Tel Aviv": ["TLV"], "Berlin": ["BER"], "London": ["LHR", "LGW", "STN"], "New York": ["JFK", "EWR", "LGA"],
    "Paris": ["CDG", "ORY"], "Rome": ["FCO"], "Amsterdam": ["AMS"], "Madrid": ["MAD"], "Barcelona": ["BCN"],
    "Lisbon": ["LIS"], "Vienna": ["VIE"], "Zurich": ["ZRH"], "Munich": ["MUC"], "Frankfurt": ["FRA"], "Athens": ["ATH"],
    "Dubai": ["DXB"], "San Francisco": ["SFO"], "Boston": ["BOS"], "Chicago": ["ORD"], "Toronto": ["YYZ"],
}


@pytest.mark.parametrize("city", FIRST_CITIES)
def test_the_first_twenty_cities_keep_their_names_and_airports(city):
    assert city_of(city) == city
    assert set(FIRST_CITIES[city]) <= set(codes(city))
    assert [city_of(code) for code in FIRST_CITIES[city]] == [city] * len(FIRST_CITIES[city])


def test_a_city_center_is_the_citys_own_not_its_airports():
    lat, lng = city_center("Budapest")
    assert (round(lat, 1), round(lng, 1)) == (47.5, 19.0)  # the city, not the airport 15 km out (47.44, 19.26)
    assert city_center("BUD") == city_center("Budapest")


def test_unknown_location_names_the_input():
    with pytest.raises(UnknownLocation) as e:
        resolve("Atlantis")
    assert e.value.text == "Atlantis"


def test_blank_input_is_unknown():
    with pytest.raises(UnknownLocation):
        resolve("   ")
