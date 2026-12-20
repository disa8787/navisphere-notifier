"""Сборка одного направления сразу для всех бирж.

Человек пишет два города, а дальше каждая биржа хочет своё: кто адрес с
координатами, кто внутренние ключи. Образцом служит уже работающий поиск —
в нём остаются все прочие фильтры (вес, тип трейлера, радиусы).
"""

import pytest

from navisphere.lane_builder import build_lane, place_keys_of
from navisphere.places import Place

JOLIET = Place(city="Joliet", state="IL", latitude=41.51, longitude=-88.18,
               key="CITY_45043", zone="Z6")
LAREDO = Place(city="Laredo", state="TX", latitude=27.51, longitude=-99.5,
               key="CITY_13956", zone="Z7")

CH = {
    "slug": "ch", "name": "C.H. Robinson", "mode": "dom",
    "lanes": [{"name": "Dallas, TX → Mundelein, IL",
               "url": ("https://www.navispherecarrier.com/find-loads/single?"
                       "originCity=Dallas&originStateProvinceCode=TX&originCountryCode=US"
                       "&originLatitude=32.77&originLongitude=-96.79&originExampleZipCode=75206"
                       "&originRadiusMiles=222&destinationCity=Mundelein"
                       "&destinationStateProvinceCode=IL&destinationLatitude=42.26"
                       "&destinationLongitude=-87.99&destinationExampleZipCode=60060"
                       "&destinationRadiusMiles=209&mode=V&weightMax=29999")}],
    "place_keys": {
        "origin": {"originCity": "city", "originStateProvinceCode": "state",
                   "originLatitude": "lat", "originLongitude": "lng",
                   "originExampleZipCode": "drop"},
        "destination": {"destinationCity": "city", "destinationStateProvinceCode": "state",
                        "destinationLatitude": "lat", "destinationLongitude": "lng",
                        "destinationExampleZipCode": "drop"},
    },
}

UBER = {
    "slug": "uber", "name": "Uber Freight", "mode": "dom",
    "lanes": [{"name": "Mundelein, IL → Dallas, TX",
               "url": ("https://www.uber.com/freight/carriers/fleet/search-loads?"
                       "pickupCity=Mundelein&pickupLocation=Mundelein%2C%20IL%2C%20United%20States"
                       "&pickupCoord=42.27%2C-87.99&pickupRadius=300&dropoffCity=Dallas"
                       "&dropoffLocation=Dallas%2C%20TX%2C%20United%20States"
                       "&dropoffCoord=32.77%2C-96.79&dropoffRadius=300&trailerType=VAN")}],
    "place_keys": {
        "origin": {"pickupCity": "city", "pickupLocation": "location", "pickupCoord": "coord"},
        "destination": {"dropoffCity": "city", "dropoffLocation": "location",
                        "dropoffCoord": "coord"},
    },
}

ARRIVE = {
    "slug": "arrive", "name": "Arrive Logistics", "mode": "graphql",
    "lanes": [{"name": "Mundelein → Dallas", "saved_search": "MUN-DAL"}],
    "lane_filter": {
        "PickupRadius": 6, "DropoffRadius": 4, "EquipmentTypes": ["V"],
        "Weight": {"min": 0, "max": 30000},
    },
}


def query_of(url):
    from urllib.parse import parse_qs, urlsplit

    return {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}


# -------------------------------------------------------------- адреса бирж

def test_a_lane_for_ch_keeps_every_other_filter():
    lane = build_lane(CH, JOLIET, LAREDO)

    params = query_of(lane["url"])
    assert params["originCity"] == "Joliet"
    assert params["originStateProvinceCode"] == "IL"
    assert params["originLatitude"] == "41.51"
    assert params["destinationCity"] == "Laredo"
    assert params["destinationLongitude"] == "-99.5"
    assert params["mode"] == "V" and params["weightMax"] == "29999", "фильтры образца остаются"
    assert params["originRadiusMiles"] == "222", "радиус тоже из образца"


def test_the_old_zip_is_dropped():
    """Индекс прежнего города к новому не относится — он только мешает."""
    lane = build_lane(CH, JOLIET, LAREDO)

    params = query_of(lane["url"])
    assert "originExampleZipCode" not in params
    assert "destinationExampleZipCode" not in params


def test_a_lane_for_uber_writes_places_its_own_way():
    lane = build_lane(UBER, JOLIET, LAREDO)

    params = query_of(lane["url"])
    assert params["pickupCity"] == "Joliet"
    assert params["pickupLocation"] == "Joliet, IL, United States"
    assert params["pickupCoord"] == "41.51,-88.18"
    assert params["dropoffLocation"] == "Laredo, TX, United States"
    assert params["trailerType"] == "VAN"


def test_the_lane_gets_a_readable_name():
    assert build_lane(CH, JOLIET, LAREDO)["name"] == "Joliet, IL → Laredo, TX"


# ------------------------------------------------------- биржа без адресов

def test_a_lane_for_arrive_carries_its_own_filter():
    lane = build_lane(ARRIVE, JOLIET, LAREDO)

    assert "url" not in lane
    assert lane["filter"]["PickupLocation"] == {
        "Geolocation": "POINT (-88.18 41.51)", "LocationKey": "CITY_45043", "Zone": "Z6"}
    assert lane["filter"]["DropoffLocation"]["LocationKey"] == "CITY_13956"
    assert lane["filter"]["EquipmentTypes"] == ["V"], "прочие фильтры из образца"
    assert lane["filter"]["Weight"] == {"min": 0, "max": 30000}


def test_a_source_without_a_sample_is_skipped():
    from navisphere.errors import ConfigError

    with pytest.raises(ConfigError, match="не умеет"):
        build_lane({"slug": "x", "name": "Икс", "mode": "dom", "lanes": []}, JOLIET, LAREDO)


# ------------------------------------------------------------ карта ключей

def test_place_keys_come_from_the_source():
    assert place_keys_of(CH)["origin"]["originCity"] == "city"


def test_a_source_without_a_map_has_none():
    assert place_keys_of({"slug": "x"}) == {}


# ------------------------------------- биржа, где города вводятся на странице

EMERGE = {
    "slug": "emerge", "name": "Emerge", "mode": "dom",
    "lanes": [{"name": "Старое"}],
    "city_setup": [
        {"clear": '[data-testid="origin-location-chip"] svg'},
        {"click": '[data-testid="origin-location-autocomplete-input-form-control"]'},
        {"type": '[data-testid="origin-location-autocomplete-input"]', "text": "{origin}"},
        {"click": '[role=option]:has-text("{origin}")', "then_wait": 1500},
        {"clear": '[data-testid="destination-location-chip"] svg'},
        {"type": '[data-testid="destination-location-autocomplete-input"]',
         "text": "{destination}"},
        {"click": '[data-testid="search-button"]', "then_wait": 4000},
    ],
    "lane_name_selectors": {"origin": "#o", "destination": "#d"},
}


def test_a_lane_for_emerge_types_the_cities_in():
    lane = build_lane(EMERGE, JOLIET, LAREDO)

    steps = lane["setup"]
    assert steps[2]["text"] == "Joliet, IL", "город подставляется в печать"
    assert 'has-text("Joliet, IL")' in steps[3]["click"]
    assert steps[5]["text"] == "Laredo, TX"
    assert steps[-1]["click"] == '[data-testid="search-button"]'
    assert "url" not in lane and "filter" not in lane


def test_such_a_lane_knows_what_should_be_on_screen():
    """По `expect` бот поймёт, та ли вкладка перед ним."""
    lane = build_lane(EMERGE, JOLIET, LAREDO)

    assert lane["expect"] == {"origin": "Joliet", "destination": "Laredo"}


def test_the_steps_of_the_template_are_not_touched():
    before = EMERGE["city_setup"][2]["text"]

    build_lane(EMERGE, JOLIET, LAREDO)

    assert EMERGE["city_setup"][2]["text"] == before, "шаблон остаётся шаблоном"


# ---------------------------------------- Emerge: фильтр со списком городов

EMERGE_API = {
    "slug": "emerge", "name": "Emerge", "mode": "graphql",
    "graphql": {"kind": "emerge", "url": "https://orion-bff.emergemarket.io/graphql"},
    "lanes": [],
    "lane_filter": {"originDeadhead": 250, "destinationDeadhead": 250, "equipmentTypes": [6, 9]},
}


def test_a_lane_for_emerge_lists_cities_its_own_way():
    lane = build_lane(EMERGE_API, JOLIET, LAREDO)

    origin = lane["filter"]["origins"][0]
    assert origin["cities"] == ["Joliet"] and origin["state"] == "IL"
    assert origin["description"] == "Joliet, IL, USA"
    assert lane["filter"]["destinations"][0]["cities"] == ["Laredo"]
    assert lane["filter"]["equipmentTypes"] == [6, 9], "прочее из образца"
    assert "PickupLocation" not in lane["filter"], "это формат Arrive, не Emerge"
