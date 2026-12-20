"""Заявка на новое направление: меню приняло — бот выполнил.

Чтобы найти город, нужен браузер, а он живёт в цикле опроса. Поэтому меню не
ищет само: оно оставляет заявку, а ближайший цикл её выполняет и отвечает.
"""

import json

import pytest

from navisphere.places import Place
from navisphere.routes import add_request, apply_requests, pending, take_requests

JOLIET = Place(city="Joliet", state="IL", latitude=41.51, longitude=-88.18,
               key="CITY_45043", zone="Z6")
LAREDO = Place(city="Laredo", state="TX", latitude=27.51, longitude=-99.5,
               key="CITY_13956", zone="Z7")

CONFIG = {"sources": [
    {"name": "C.H. Robinson", "slug": "ch", "mode": "dom",
     "url_match": "navispherecarrier.com",
     "find_loads_url": "https://www.navispherecarrier.com/find-loads",
     "dom": {"row_selector": "tr", "field_selectors": {"o": ".o"}},
     "place_keys": {"origin": {"originCity": "city"},
                    "destination": {"destinationCity": "city"}},
     "lanes": [{"name": "Старое", "url": "https://www.navispherecarrier.com/f?originCity=Dallas"}]},
    {"name": "Arrive", "slug": "arrive", "mode": "graphql",
     "url_match": "arrivelogistics.com",
     "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
     "graphql": {"url": "https://carrier.arrivelogistics.com/graphql"},
     "dom": {"row_selector": "tr", "field_selectors": {"o": ".o"}},
     "lane_filter": {"PickupRadius": 6, "EquipmentTypes": ["V"]},
     "lanes": [{"name": "Старое", "saved_search": "MUN-DAL"}]},
    {"name": "Emerge", "slug": "emerge", "mode": "dom", "url_match": "emergemarket.io",
     "find_loads_url": "https://app.emergemarket.io/cp/source/spot/open",
     "dom": {"row_selector": "tr", "field_selectors": {"o": ".o"}},
     "lanes": [{"name": "Старое"}]},
]}


@pytest.fixture
def paths(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    return search, tmp_path / "routes.json"


class FakeFinder:
    """Справочник городов: знает два города и ворчит на третий."""

    def __init__(self):
        self.asked = []

    def __call__(self, _client, name):
        from navisphere.errors import ConfigError

        self.asked.append(name)
        if "joliet" in name.lower():
            return JOLIET
        if "laredo" in name.lower():
            return LAREDO
        raise ConfigError(f"город «{name}» не нашёл")


# ------------------------------------------------------------------ очередь

def test_a_request_waits_its_turn(paths):
    _search, queue = paths

    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")

    assert pending(queue) == [{"origin": "Joliet, IL", "destination": "Laredo, TX"}]


def test_requests_keep_their_order(paths):
    _search, queue = paths

    add_request(queue, origin="A", destination="B")
    add_request(queue, origin="C", destination="D")

    assert [item["origin"] for item in pending(queue)] == ["A", "C"]


def test_the_same_request_twice_is_one(paths):
    _search, queue = paths

    add_request(queue, origin="Joliet", destination="Laredo")
    add_request(queue, origin=" joliet ", destination="LAREDO")

    assert len(pending(queue)) == 1


def test_taking_empties_the_queue(paths):
    _search, queue = paths
    add_request(queue, origin="A", destination="B")

    taken = take_requests(queue)

    assert len(taken) == 1 and pending(queue) == []


def test_an_empty_queue_is_not_an_error(paths):
    _search, queue = paths

    assert pending(queue) == [] and take_requests(queue) == []


# --------------------------------------------------------------- выполнение

def test_a_request_adds_the_lane_to_every_board(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")

    done = apply_requests(search, queue, client=object())

    assert done[0]["name"] == "Joliet, IL → Laredo, TX"
    assert sorted(done[0]["added"]) == ["Arrive", "C.H. Robinson"]
    assert done[0]["skipped"] == ["Emerge"], "биржа без поиска по городам отмечена отдельно"

    data = json.loads(search.read_text(encoding="utf-8"))
    ch = next(s for s in data["sources"] if s["slug"] == "ch")
    assert ch["lanes"][-1]["url"].count("originCity=Joliet") == 1
    arrive = next(s for s in data["sources"] if s["slug"] == "arrive")
    assert arrive["lanes"][-1]["filter"]["PickupLocation"]["LocationKey"] == "CITY_45043"


def test_an_unknown_city_is_reported_and_dropped(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())
    add_request(queue, origin="Нетуград", destination="Laredo, TX")

    done = apply_requests(search, queue, client=object())

    assert "не нашёл" in done[0]["error"]
    assert pending(queue) == [], "заявку не оставляем висеть навсегда"
    data = json.loads(search.read_text(encoding="utf-8"))
    assert len(data["sources"][0]["lanes"]) == 1, "ничего не добавилось"


def test_a_lane_that_already_exists_is_not_doubled(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())

    add_request(queue, origin="Joliet", destination="Laredo")
    apply_requests(search, queue, client=object())
    add_request(queue, origin="Joliet", destination="Laredo")
    done = apply_requests(search, queue, client=object())

    data = json.loads(search.read_text(encoding="utf-8"))
    ch = next(s for s in data["sources"] if s["slug"] == "ch")
    assert len(ch["lanes"]) == 2, "второй раз то же направление не добавляется"
    assert done[0]["added"] == [] or "уже" in json.dumps(done[0], ensure_ascii=False)


def test_nothing_to_do_is_quiet(paths):
    search, queue = paths

    assert apply_requests(search, queue, client=object()) == []


# ------------------------------------------------- маршрут из чата: биржи, имя, пауза

def test_a_board_request_widens_instead_of_doubling(paths):
    _search, queue = paths

    add_request(queue, origin="Joliet, IL", destination="Laredo, TX", only=["ch"])
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX", only=["arrive"])

    assert pending(queue) == [{"origin": "Joliet, IL", "destination": "Laredo, TX",
                               "only": ["arrive", "ch"]}]
    add_request(queue, origin="Joliet, IL", destination="Laredo, TX")
    assert pending(queue) == [{"origin": "Joliet, IL", "destination": "Laredo, TX"}], \
        "«на все биржи» поглощает частную заявку"


def _with_route_on_emerge(search, name, **lane):
    data = json.loads(search.read_text(encoding="utf-8"))
    data["sources"][2]["lanes"].append({"name": name, **lane})
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_a_route_put_on_one_more_board_keeps_its_name(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())
    _with_route_on_emerge(search, "Джолиет → Ларедо")
    add_request(queue, origin="Joliet", destination="Laredo", only=["ch"],
                name="Джолиет → Ларедо")

    done = apply_requests(search, queue, client=object())

    assert done[0]["name"] == "Джолиет → Ларедо" and done[0]["added"] == ["C.H. Robinson"]
    data = json.loads(search.read_text(encoding="utf-8"))
    assert data["sources"][0]["lanes"][-1]["name"] == "Джолиет → Ларедо"
    assert len(data["sources"][1]["lanes"]) == 1, "на другие биржи не ставили"


def test_a_route_deleted_while_queued_is_not_brought_back(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())
    add_request(queue, origin="Joliet", destination="Laredo", only=["ch"],
                name="Джолиет → Ларедо")              # маршрута уже нет нигде

    done = apply_requests(search, queue, client=object())

    assert "уже нет" in done[0]["error"]
    assert len(json.loads(search.read_text(encoding="utf-8"))["sources"][0]["lanes"]) == 1


def test_a_paused_route_lands_paused_on_the_new_board(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())
    _with_route_on_emerge(search, "Джолиет → Ларедо", paused=True)
    add_request(queue, origin="Joliet", destination="Laredo", only=["ch"],
                name="Джолиет → Ларедо")

    apply_requests(search, queue, client=object())

    lane = json.loads(search.read_text(encoding="utf-8"))["sources"][0]["lanes"][-1]
    assert lane["name"] == "Джолиет → Ларедо" and lane["paused"] is True


def test_the_arrive_part_waits_under_the_same_name(paths, monkeypatch):
    """Arrive не в сети — его часть ждёт и встанет под тем же именем, а не под своим."""
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place_open",
                        lambda name: JOLIET if "joliet" in name.lower() else LAREDO)
    add_request(queue, origin="Joliet", destination="Laredo")

    done = apply_requests(search, queue, client=None)

    assert done[0]["later"] == ["Arrive"]
    [waiting] = pending(queue)
    assert waiting["deferred"] and waiting["name"] == done[0]["name"]


def test_a_resumed_route_is_reported_and_left_as_is(paths):
    from navisphere.routes import add_resume

    search, queue = paths
    before = search.read_text(encoding="utf-8")
    add_resume(queue, "Старое")

    done = apply_requests(search, queue, client=object())

    assert done[0]["resumed"] and done[0]["name"] == "Старое"
    assert sorted(done[0]["added"]) == ["Arrive", "C.H. Robinson", "Emerge"]
    assert search.read_text(encoding="utf-8") == before


def test_a_request_that_crashes_is_retried_and_then_reported(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place", FakeFinder())

    def broken(*_a, **_k):
        raise PermissionError("файл занят антивирусом")

    monkeypatch.setattr("navisphere.routes._put_on_boards", broken)
    add_request(queue, origin="Joliet", destination="Laredo")

    assert apply_requests(search, queue, client=object()) == []
    assert pending(queue)[0]["attempts"] == 1, "заявка не пропала"
    apply_requests(search, queue, client=object())
    done = apply_requests(search, queue, client=object())

    assert "не получилось записать" in done[0]["error"] and pending(queue) == []
