"""Заявки на маршруты внутри цикла: сразу, без ожидания Arrive."""

import json

import pytest

from navisphere import route_cycle
from navisphere.config import Config
from navisphere.places import Place
from navisphere.routes import add_request, pending
from navisphere.search_config import Sites

from test_routes import CONFIG  # общий конфиг: CH по ссылке, Arrive по ключам, Emerge без городов


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


def plain(name, **_kwargs):
    coords = {"joliet": ("Joliet", "IL", 41.5, -88.1), "laredo": ("Laredo", "TX", 27.5, -99.5)}
    city, state, lat, lon = next(value for key, value in coords.items() if key in name.lower())
    return Place(city=city, state=state, latitude=lat, longitude=lon)


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.search_config_path.write_text(json.dumps(CONFIG, ensure_ascii=False),
                                         encoding="utf-8")
    return config


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("navisphere.routes.find_place_open", plain)


def test_a_route_is_added_even_when_arrive_is_signed_out(config, monkeypatch):
    queue = config.search_config_path.with_name("routes.json")
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: None)
    notifier = Notifier()

    sources, fresh = route_cycle.with_new_routes(
        config, object(), Sites.load(config.search_config_path).sources, notifier)

    assert fresh == {"Joliet, IL → Laredo, TX"}
    ch = next(source for source in sources if source.slug == "ch")
    assert any(lane.name == "Joliet, IL → Laredo, TX" for lane in ch.lanes)
    assert "C.H. Robinson" in notifier.sent[0]
    assert "Arrive" in notifier.sent[0] and "вернётся" in notifier.sent[0]
    assert pending(queue)[0]["deferred"] is True


def test_no_tabs_are_opened_just_to_look_up_cities(config, monkeypatch):
    """Справочник Arrive берём только из уже снятого входа — вкладки не открываем."""
    queue = config.search_config_path.with_name("routes.json")
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: None)
    monkeypatch.setattr("navisphere.headers.headers_for_site",
                        lambda *_a: pytest.fail("вкладку ради городов не открываем"))

    route_cycle.with_new_routes(config, object(), Sites.load(config.search_config_path).sources,
                                Notifier())


def test_a_waiting_arrive_part_is_silent_until_arrive_is_back(config, monkeypatch):
    queue = config.search_config_path.with_name("routes.json")
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: None)
    sources = Sites.load(config.search_config_path).sources
    route_cycle.with_new_routes(config, object(), sources, Notifier())
    notifier = Notifier()

    again, fresh = route_cycle.with_new_routes(config, object(), sources, notifier)

    assert notifier.sent == [] and fresh == set()
    assert again == sources


def test_when_arrive_is_back_its_part_is_finished(config, monkeypatch):
    queue = config.search_config_path.with_name("routes.json")
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: None)
    route_cycle.with_new_routes(config, object(),
                                Sites.load(config.search_config_path).sources, Notifier())

    keyed = Place(city="Joliet", state="IL", latitude=41.5, longitude=-88.1, key="K1", zone="Z")
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: {"authorization": "t"})
    monkeypatch.setattr("navisphere.routes.find_place", lambda _client, _name: keyed)
    notifier = Notifier()

    sources, fresh = route_cycle.with_new_routes(
        config, object(), Sites.load(config.search_config_path).sources, notifier)

    arrive = next(source for source in sources if source.slug == "arrive")
    assert any(lane.lane_filter for lane in arrive.lanes)
    assert "Arrive" in notifier.sent[0]
    assert pending(queue) == []


def test_an_unknown_city_is_reported(config, monkeypatch):
    from navisphere.errors import ConfigError

    def nowhere(name, **_kwargs):
        raise ConfigError(f"город «{name}» не нашёл")

    monkeypatch.setattr("navisphere.routes.find_place_open", nowhere)
    monkeypatch.setattr(route_cycle, "cached_headers", lambda _source: None)
    queue = config.search_config_path.with_name("routes.json")
    add_request(queue, origin="Нетуград", destination="Laredo, TX")
    notifier = Notifier()

    route_cycle.with_new_routes(config, object(), Sites.load(config.search_config_path).sources,
                                notifier)

    assert "не нашёл" in notifier.sent[0]
