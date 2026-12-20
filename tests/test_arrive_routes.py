"""Arrive ищет по тем же маршрутам, что и все биржи, — без сохранённых поисков.

Радиус Arrive хранит номером пункта своего списка (0, 50 … 500 миль): меню
показывает его в милях и меняет вместе с остальными биржами. Новый для Arrive
маршрут берёт радиус, который у маршрута уже есть на других биржах.
"""

import json
from contextlib import contextmanager

import pytest

from navisphere import route_cycle, runner
from navisphere.config import Config
from navisphere.errors import FetchError
from navisphere.loads import Load
from navisphere.places import Place
from navisphere.routes import add_request, pending
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)
from navisphere.settings import arrive_radius_index, read, set_radius

DALLAS = Place(city="Dallas", state="TX", latitude=32.78, longitude=-96.8, key="CITY_1", zone="Z7")
MUNDELEIN = Place(city="Mundelein", state="IL", latitude=42.26, longitude=-88.0,
                  key="CITY_13104", zone="Z6")
ROUTE = "Dallas, TX → Mundelein, IL"

CONFIG = {"sources": [
    {"name": "C.H. Robinson", "slug": "ch", "mode": "graphql",
     "url_match": "navispherecarrier.com",
     "graphql": {"kind": "ch", "url": "https://api.navispherecarrier.com/search"},
     "find_loads_url": "https://www.navispherecarrier.com/find-loads",
     "place_keys": {"origin": {"originCity": "city"},
                    "destination": {"destinationCity": "city"}},
     "lanes": [{"name": ROUTE, "url": "https://www.navispherecarrier.com/find-loads?"
                "originCity=Dallas&originRadiusMiles=222&destinationCity=Mundelein"
                "&destinationRadiusMiles=209"}]},
    {"name": "Arrive Logistics", "slug": "arrive", "mode": "graphql",
     "url_match": "arrivelogistics.com",
     "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
     "graphql": {"url": "https://carrier.arrivelogistics.com/graphql"},
     "lane_filter": {"PickupRadius": 6, "DropoffRadius": 4, "EquipmentTypes": ["V"]},
     "lanes": [{"name": "Houston, TX → Miami, FL",
                "filter": {"PickupRadius": 6, "DropoffRadius": 4}}]},
]}


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.search_config_path.write_text(json.dumps(CONFIG, ensure_ascii=False),
                                         encoding="utf-8")
    return config


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


def arrive_lane(path, name=ROUTE):
    data = json.loads(path.read_text(encoding="utf-8"))
    source = next(source for source in data["sources"] if source["slug"] == "arrive")
    return next(lane for lane in source["lanes"] if lane["name"] == name)


# ------------------------------------------------------------------ радиус в милях

@pytest.mark.parametrize("miles, index", [(0, 0), (50, 1), (120, 3), (222, 5), (300, 6),
                                          (350, 7), (500, 8), (900, 8)])
def test_miles_become_the_arrive_option_that_covers_them(miles, index):
    assert arrive_radius_index(miles) == index


def test_the_menu_shows_and_changes_the_arrive_radius_in_miles(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": [{
        "name": "Arrive Logistics", "slug": "arrive", "graphql": {},
        "lanes": [{"name": ROUTE, "filter": {"PickupRadius": 6, "DropoffRadius": 4}}]}]}),
        encoding="utf-8")

    route = read(path)["routes"][0]
    assert (route["origin"], route["destination"]) == (300, 200)

    set_radius(path, ROUTE, origin=120, destination=80)
    lane = arrive_lane(path)
    assert (lane["filter"]["PickupRadius"], lane["filter"]["DropoffRadius"]) == (3, 2)
    assert lane["max_miles"] == {"origin": 120, "destination": 80}, "точнее отрежет бот"


# ------------------------------------------------------------------ перевод на общие маршруты

def test_arrive_gets_the_route_with_the_radius_it_has_everywhere(config, monkeypatch):
    queue = config.search_config_path.with_name("routes.json")
    queue.write_text(json.dumps({"requests": [
        {"origin": "Dallas, TX", "destination": "Mundelein, IL", "only": ["arrive"],
         "deferred": True, "quiet": True}]}), encoding="utf-8")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: {"authorization": "t"})
    monkeypatch.setattr("navisphere.routes.find_place",
                        lambda _client, name: DALLAS if "Dallas" in name else MUNDELEIN)
    notifier = Notifier()

    _sources, fresh = route_cycle.with_new_routes(
        config, object(), Sites.load(config.search_config_path).sources, notifier)

    lane = arrive_lane(config.search_config_path)
    assert lane["filter"]["PickupLocation"]["LocationKey"] == "CITY_1"
    assert (lane["filter"]["PickupRadius"], lane["filter"]["DropoffRadius"]) == (5, 5)
    assert lane["max_miles"] == {"origin": 222, "destination": 209}
    assert "saved_search" not in lane, "сохранённые поиски больше не нужны"
    assert fresh == {ROUTE}
    assert len(notifier.sent) == 1 and "Arrive Logistics: теперь ищу по общим маршрутам (1)" \
        in notifier.sent[0]
    assert pending(queue) == []


def test_quiet_requests_wait_for_arrive_quietly(config, monkeypatch):
    queue = config.search_config_path.with_name("routes.json")
    queue.write_text(json.dumps({"requests": [
        {"origin": "Dallas, TX", "destination": "Mundelein, IL", "only": ["arrive"],
         "deferred": True, "quiet": True}]}), encoding="utf-8")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: None)
    notifier = Notifier()

    route_cycle.with_new_routes(config, object(),
                                Sites.load(config.search_config_path).sources, notifier)

    assert notifier.sent == []
    assert pending(queue)[0]["quiet"] is True


def test_a_brand_new_route_from_chat_is_still_announced(config, monkeypatch):
    queue = config.search_config_path.with_name("routes.json")
    add_request(queue, origin="Dallas, TX", destination="Mundelein, IL")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: {"authorization": "t"})
    monkeypatch.setattr("navisphere.routes.find_place",
                        lambda _client, name: DALLAS if "Dallas" in name else MUNDELEIN)
    notifier = Notifier()

    route_cycle.with_new_routes(config, object(),
                                Sites.load(config.search_config_path).sources, notifier)

    assert "Ищу «Dallas, TX → Mundelein, IL»" in notifier.sent[0]


# ------------------------------------------------------------------ одно направление не валит биржу

def board():
    return SearchConfig(mode="graphql", find_loads_url="https://arrive.test/find",
                        lanes=(Lane(name="A"), Lane(name="B")), api=ApiSettings(),
                        dom=DomSettings(), graphql=GraphQLSettings(url="https://a.test/g"),
                        name="Arrive Logistics", slug="arrive", url_match="arrive.test")


@pytest.fixture
def browser(monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda _ctx, _source: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)


def test_one_broken_direction_does_not_hide_the_others(config, browser, monkeypatch):
    def work(source, _headers, _needs, **_kwargs):
        lane = source.lanes[0].name

        def run():
            if lane == "A":
                raise FetchError("в Arrive нет сохранённого поиска «A»")
            return [Load(load_id="b1", lane=lane)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)

    result = runner.poll_once(config, Sites(sources=(board(),)), object(), dry_run=True)

    assert result.failed == () and result.total == 1


def test_a_board_whose_every_direction_broke_is_reported(config, browser, monkeypatch):
    def work(_source, _headers, _needs, **_kwargs):
        def run():
            raise FetchError("HTTP 500")
        return run

    monkeypatch.setattr(runner, "_api_work", work)

    with pytest.raises(FetchError, match="ни один источник"):
        runner.poll_once(config, Sites(sources=(board(),)), object(), dry_run=True)
