import pytest

from app.services.airports import UnknownLocation, resolve


def test_city_name_resolves_case_insensitively():
    assert [a.code for a in resolve("berlin")] == ["BER"]


def test_code_resolves_to_itself():
    assert [a.code for a in resolve("TLV")] == ["TLV"]


def test_city_with_several_airports_returns_all():
    assert {a.code for a in resolve("London")} == {"LHR", "LGW", "STN"}


def test_unknown_location_names_the_input():
    with pytest.raises(UnknownLocation) as e:
        resolve("Atlantis")
    assert e.value.text == "Atlantis"


def test_blank_input_is_unknown():
    with pytest.raises(UnknownLocation):
        resolve("   ")
