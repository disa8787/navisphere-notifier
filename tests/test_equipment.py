"""Тип трейлера и вес — у каждого направления свои.

Коды бирж (разведка 22.11 по их же скриптам): Uber — VAN / REFRIGERATED / FLAT_BED /
POWER_ONLY списком; Emerge — номера 6 Van, 9 Van or Reefer, 3 Reefer, 1 Flatbed,
11 Power Only; Arrive — V / R / F / PO списком; CH — один код V / R / F / H; Echo — один
truckType (Van / Reefer / Flatbed / Power Only).
"""

import json
from urllib.parse import parse_qsl, urlsplit

import pytest

from navisphere import equipment, route_ops
from navisphere.equipment import RouteFilter, kinds_of, with_filters
from navisphere.errors import ConfigError
from navisphere.loads import Load
from navisphere.rules import Rules
from navisphere.routes import add_request, apply_requests, pending
from navisphere.search_config import Sites
from navisphere.webapi import Api

ROUTE = "Dallas, TX → Mundelein, IL"
CH = {"slug": "ch", "name": "C.H. Robinson", "graphql": {"kind": "ch"},
      "find_loads_url": "https://www.navispherecarrier.com/find-loads/"}
UBER = {"slug": "uber", "name": "Uber Freight", "graphql": {"kind": "uber"},
        "find_loads_url": "https://www.uber.com/freight/carriers/fleet/search-loads"}
EMERGE = {"slug": "emerge", "name": "Emerge", "graphql": {"kind": "emerge"}, "lane_filter": {}}
ARRIVE = {"slug": "arrive", "name": "Arrive", "graphql": {"url": "https://a.test/g"},
          "lane_filter": {}}
ECHO = {"slug": "echo", "name": "Echo", "graphql": {"kind": "echo"}, "lane_filter": {}}

CH_LANE = {"name": ROUTE, "url": "https://www.navispherecarrier.com/find-loads/single?"
                                "originCity=Dallas&mode=V&weightMax=29999&originRadiusMiles=150"}
UBER_LANE = {"name": ROUTE, "url": "https://www.uber.com/freight/carriers/fleet/search-loads?"
                                  "pickupCity=Dallas&pickupCoord=32.7%2C-96.8&pickupRadius=150"
                                  "&dropoffCoord=42.2%2C-88&dropoffRadius=300"
                                  "&trailerType=VAN&weightMax=30000&weightMin=0"}


def params(lane):
    return dict(parse_qsl(urlsplit(lane["url"]).query))


# ------------------------------------------------------------ что ввели

def test_trailers_are_checked_and_ordered():
    assert equipment.clean_trailers(["reefer", "van", "van"]) == ("van", "reefer")
    with pytest.raises(ConfigError, match="трейлер"):
        equipment.clean_trailers([])
    with pytest.raises(ConfigError, match="трейлер"):
        equipment.clean_trailers(["boat"])


@pytest.mark.parametrize("raw, pounds", [("44,000", 44000), ("44000 lb", 44000), (0, 0),
                                         ("20000 kg", 44092), ("20 000 кг", 44092), (30000, 30000)])
def test_weight_comes_in_pounds_or_kilograms(raw, pounds):
    assert equipment.clean_weight(raw) == pounds


@pytest.mark.parametrize("raw", ["много", "-5", "90000", "50000 kg"])
def test_a_wrong_weight_is_refused(raw):
    with pytest.raises(ConfigError, match="вес"):
        equipment.clean_weight(raw)


# ------------------------------------------------------------ в поиск каждой биржи

def test_ch_takes_one_mode_or_none():
    reefer = with_filters(CH, CH_LANE, ("reefer",), 40000)
    both = with_filters(CH, CH_LANE, ("van", "reefer"), 0)

    assert params(reefer)["mode"] == "R" and params(reefer)["weightMax"] == "40000"
    assert reefer["trailers"] == ["reefer"] and reefer["max_weight"] == 40000
    assert "mode" not in params(both), "два типа сразу CH не ищет — ищем все, лишнее отсеет бот"
    assert params(both)["weightMax"] == "29999", "0 — вес не трогаем, действует общий"
    assert "max_weight" not in both
    assert params(both)["originRadiusMiles"] == "150", "остальное в ссылке как было"


def test_uber_takes_a_list():
    lane = with_filters(UBER, UBER_LANE, ("van", "reefer", "power_only"), 42000)

    assert params(lane)["trailerType"] == "VAN,REFRIGERATED,POWER_ONLY"
    assert params(lane)["weightMax"] == "42000"


def test_emerge_takes_numbers():
    lane = with_filters(EMERGE, {"name": ROUTE, "filter": {"equipmentTypes": [6, 9]}},
                        ("reefer", "flatbed"), 0)

    assert lane["filter"]["equipmentTypes"] == [1, 3, 9]


def test_arrive_takes_codes_and_weight():
    lane = with_filters(ARRIVE, {"name": ROUTE, "filter": {"EquipmentTypes": ["V"],
                                                           "Weight": {"min": 0, "max": 30000}}},
                        ("van", "power_only"), 44000)

    assert lane["filter"]["EquipmentTypes"] == ["V", "PO"]
    assert lane["filter"]["Weight"] == {"min": 0, "max": 44000}


def test_echo_takes_one_type_per_request():
    one = with_filters(ECHO, {"name": ROUTE, "filter": {"truckType": "Van"}}, ("reefer",), 0)
    two = with_filters(ECHO, {"name": ROUTE, "filter": {"truckType": "Van"}},
                       ("van", "reefer"), 0)

    assert one["filter"]["truckType"] == "Reefer" and "truckTypes" not in one["filter"]
    assert two["filter"]["truckTypes"] == ["Van", "Reefer"]


# ------------------------------------------------------------ что пришло

@pytest.mark.parametrize("text, kinds", [
    ("Van", {"van"}), ("V", {"van"}), ("V R", {"van", "reefer"}), ("VR", {"van", "reefer"}),
    ("Van or Reefer", {"van", "reefer"}), ("Reefer 53'", {"reefer"}),
    ("Plated Van 53'", {"van"}), ("PO", {"power_only"}), ("Power Only", {"power_only"}),
    ("Flatbed", {"flatbed"}), ("REFRIGERATED", {"reefer"}), ("V L", {"van"}), ("", set()),
    ("Conestoga", set())])
def test_the_trailer_of_a_load_is_recognised(text, kinds):
    assert kinds_of(text) == kinds


def load(lane=ROUTE, equipment_text="Van", weight="25000"):
    return Load(load_id="1", lane=lane, equipment=equipment_text, weight=weight)


def test_a_route_weight_overrides_the_common_one():
    rules = Rules(max_weight=30000, routes={ROUTE: RouteFilter(frozenset({"van"}), 44000)})

    assert rules.keep(load(weight="40000"))
    assert not rules.keep(load(lane="Другое", weight="40000"))


def test_a_route_drops_other_trailers_but_keeps_unknown_ones():
    rules = Rules(routes={ROUTE: RouteFilter(frozenset({"reefer"}), 0)})

    assert rules.keep(load(equipment_text="Reefer"))
    assert rules.keep(load(equipment_text="V R")), "Van or Reefer подходит рефрижератору"
    assert not rules.keep(load(equipment_text="Van"))
    assert rules.keep(load(equipment_text="")), "тип не указан — не выбрасываем"


def test_the_config_brings_route_filters_to_the_rules(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"filters": {"max_weight": 30000}, "sources": [
        {"slug": "ch", "name": "CH", "mode": "dom", "url_match": "ch.test",
         "find_loads_url": "https://ch.test", "dom": {"row_selector": "tr",
                                                       "field_selectors": {"o": ".o"}},
         "lanes": [{"name": ROUTE, "url": "https://ch.test/x", "trailers": ["reefer"],
                    "max_weight": 44000}, {"name": "Другое", "url": "https://ch.test/y"}]}]},
        ensure_ascii=False), encoding="utf-8")

    rules = Sites.load(path).rules

    assert rules.routes == {ROUTE: RouteFilter(frozenset({"reefer"}), 44000)}


# ------------------------------------------------------------ правка маршрута

@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"filters": {"max_weight": 30000}, "sources": [
        {**CH, "lanes": [CH_LANE]}, {**UBER, "lanes": [UBER_LANE]},
        {**ARRIVE, "lanes": [{"name": ROUTE, "filter": {"EquipmentTypes": ["V"]}}]},
    ]}, ensure_ascii=False), encoding="utf-8")
    return path


def test_a_route_changes_its_filters_on_every_board(search):
    changed = route_ops.set_filters(search, ROUTE, trailers=["van", "reefer"], max_weight="44,000")

    assert changed == ["C.H. Robinson", "Uber Freight", "Arrive"]
    data = json.loads(search.read_text(encoding="utf-8"))
    ch, uber, arrive = (source["lanes"][0] for source in data["sources"])
    assert "mode" not in params(ch) and params(ch)["weightMax"] == "44000"
    assert params(uber)["trailerType"] == "VAN,REFRIGERATED"
    assert arrive["filter"]["EquipmentTypes"] == ["V", "R"]


def test_the_routes_page_shows_filters(search, tmp_path):
    before = route_ops.overview(search, tmp_path / "routes.json")["routes"][0]
    route_ops.set_filters(search, ROUTE, trailers=["reefer"], max_weight=40000)
    after = route_ops.overview(search, tmp_path / "routes.json")["routes"][0]

    assert (before["trailers"], before["max_weight"]) == (["van"], 30000), "как было — фургон"
    assert (after["trailers"], after["max_weight"]) == (["reefer"], 40000)


def test_an_unknown_route_is_explained(search):
    with pytest.raises(ConfigError, match="не нашёл"):
        route_ops.set_filters(search, "Нет такого", trailers=["van"], max_weight=0)


def test_the_menu_changes_route_filters(search, tmp_path):
    api = Api(search_path=search, status_path=tmp_path / "status.json", key="k",
              routes_path=tmp_path / "routes.json")

    answer = api.handle("POST", "/api/route/filters", key="k",
                        body={"name": ROUTE, "trailers": ["flatbed"], "max_weight": 46000})

    assert answer.status == 200
    route = answer.body["routes"][0]
    assert route["trailers"] == ["flatbed"] and route["max_weight"] == 46000


def test_a_new_route_from_the_map_gets_its_filters(search, monkeypatch, tmp_path):
    queue = tmp_path / "routes.json"
    add_request(queue, origin="Houston, TX", destination="Miami, FL",
                at={"origin": [29.76, -95.37], "destination": [25.77, -80.19]},
                trailers=["reefer"], max_weight=42000)
    assert pending(queue)[0]["trailers"] == ["reefer"]
    assert pending(queue)[0]["max_weight"] == 42000

    data = json.loads(search.read_text(encoding="utf-8"))
    for source in data["sources"]:
        source["place_keys"] = {"origin": {"originCity": "city", "pickupCity": "city"},
                                "destination": {"destinationCity": "city"}}
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    apply_requests(search, queue, client=None)

    data = json.loads(search.read_text(encoding="utf-8"))
    ch = next(lane for lane in data["sources"][0]["lanes"] if lane["name"] != ROUTE)
    assert params(ch)["mode"] == "R" and params(ch)["weightMax"] == "42000"
    assert ch["trailers"] == ["reefer"]


# ------------------------------------------------------------ запросы бирж

def test_uber_asks_for_every_chosen_trailer():
    from navisphere.uber import body_from_url

    body = body_from_url(UBER_LANE["url"].replace("trailerType=VAN",
                                                  "trailerType=VAN%2CREFRIGERATED"),
                         carrier="c", now_ms=0)

    found = body["searchJobFilter"]["equipmentFilter"]["equipmentTypes"]
    assert found == ["VAN", "REFRIGERATED"]


def test_echo_asks_once_per_trailer_and_merges():
    from datetime import date

    from navisphere.echo import fetch_echo_loads
    from navisphere.search_config import Lane

    asked = []

    def search(body):
        asked.append(body["truckType"])
        row = {"loadId": 7 if body["truckType"] == "Van" else 8, "loadStops": [],
               "equipment": [{"truckType": body["truckType"]}]}
        return {"code": 200, "data": {"items": [row, {**row, "loadId": 7}]}}

    lane = Lane(name=ROUTE, lane_filter={"truckType": "Van", "truckTypes": ["Van", "Reefer"],
                                         "origin": {"city": "Dallas", "state": "TX"},
                                         "destination": {"city": "Mundelein", "state": "IL"}})
    loads = fetch_echo_loads(search, [lane], carrier_id="1", today=date(2026, 11, 22))

    assert asked == ["Van", "Reefer"]
    assert sorted(load.load_id for load in loads) == ["7", "8"], "один груз — один раз"
