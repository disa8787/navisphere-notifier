"""Город по названию: координаты и ключи, которые понимают биржи."""

import pytest

from navisphere.errors import ConfigError
from navisphere.places import Place, find_place, parse_point


# ------------------------------------------------------------- координаты

@pytest.mark.parametrize("text, expected", [
    ("POINT (-88.18 41.51)", (41.51, -88.18)),
    ("POINT(-96.8 32.79)", (32.79, -96.8)),
    ("POINT (-99.5 27.51)", (27.51, -99.5)),
])
def test_point_is_read(text, expected):
    assert parse_point(text) == expected


@pytest.mark.parametrize("text", ["", "POINT ()", "мусор", None])
def test_broken_point_is_nothing(text):
    assert parse_point(text) is None


# ----------------------------------------------------------------- поиск

class FakeClient:
    def __init__(self, items):
        self.items = items
        self.asked = []

    def ask(self, query, variables=None, name=""):
        self.asked.append(variables)
        return {"getLocationSuggestions": {"data": self.items}}


JOLIET = {"CityName": "Joliet", "CityState": "IL", "CountryId": 1,
          "Geolocation": "POINT (-88.18 41.51)", "Id": 45043,
          "Name": "Joliet, IL", "Value": "CITY_45043", "Zone": "Z6"}
JOLIET_MT = {**JOLIET, "CityState": "MT", "Id": 8758, "Name": "Joliet, MT",
             "Value": "CITY_8758", "Geolocation": "POINT (-108.99 45.48)"}


def test_a_city_is_found():
    place = find_place(FakeClient([JOLIET]), "Joliet")

    assert place == Place(city="Joliet", state="IL", latitude=41.51, longitude=-88.18,
                          key="CITY_45043", zone="Z6", country="US")


def test_the_state_picks_the_right_city():
    """«Joliet» есть и в Иллинойсе, и в Монтане."""
    place = find_place(FakeClient([JOLIET, JOLIET_MT]), "Joliet, MT")

    assert place.state == "MT"
    assert place.key == "CITY_8758"


def test_without_a_state_the_first_one_wins():
    assert find_place(FakeClient([JOLIET, JOLIET_MT]), "Joliet").state == "IL"


def test_an_unknown_city_says_so():
    with pytest.raises(ConfigError, match="не нашёл"):
        find_place(FakeClient([]), "Нетуград")


def test_a_wrong_state_says_so():
    with pytest.raises(ConfigError, match="CA"):
        find_place(FakeClient([JOLIET, JOLIET_MT]), "Joliet, CA")


def test_an_empty_name_is_refused():
    with pytest.raises(ConfigError, match="город"):
        find_place(FakeClient([JOLIET]), "   ")


def test_a_city_without_coordinates_is_skipped():
    broken = {**JOLIET, "Geolocation": ""}

    with pytest.raises(ConfigError, match="не нашёл"):
        find_place(FakeClient([broken]), "Joliet")


# ------------------------------------------------- как город видят биржи

def test_the_place_knows_how_it_is_written():
    place = find_place(FakeClient([JOLIET]), "joliet, il")

    assert place.title == "Joliet, IL"
    assert place.uber_location == "Joliet, IL, United States"
    assert place.uber_coord == "41.51,-88.18"
