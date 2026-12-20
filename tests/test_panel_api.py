"""Что нужно странице в окне программы: маршруты, биржи, лента грузов, сама страница."""

import json
import urllib.request

import pytest

from navisphere import loads_feed, route_ops
from navisphere.brand import APP_NAME
from navisphere.lane_editor import set_source_options
from navisphere.errors import ConfigError
from navisphere.loads import Load
from navisphere.routes import pending
from navisphere.webapi import Api
from navisphere.webserver import MenuServer

ROUTE = "Dallas, TX → Mundelein, IL"
OTHER = "Houston, TX → Miami, FL"
CH_URL = "https://ch.test/find?originRadiusMiles=200&destinationRadiusMiles=250"


def source(slug, name, lanes, **extra):
    return {"slug": slug, "name": name, "mode": "graphql", "find_loads_url": f"https://{slug}.test",
            "url_match": f"{slug}.test", "lanes": lanes, **extra}


@pytest.fixture
def api(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps({"sources": [
        source("ch", "C.H. Robinson", [{"name": ROUTE, "url": CH_URL},
                                       {"name": OTHER, "url": CH_URL}]),
        source("echo", "Echo", [{"name": OTHER, "filter": {"originDeadhead": 150,
                                                           "destinationDeadhead": 150}}]),
    ]}, ensure_ascii=False), encoding="utf-8")
    return Api(search_path=search, status_path=tmp_path / "status.json", key="ключ",
               routes_path=tmp_path / "routes.json")


def post(api, path, **body):
    return api.handle("POST", path, key="ключ", body=body)


def lanes_of(api, slug):
    data = json.loads(api.search_path.read_text(encoding="utf-8"))
    return next(item for item in data["sources"] if item["slug"] == slug)["lanes"]


# ------------------------------------------------------------------ маршруты

def test_routes_are_listed_with_their_boards(api):
    answer = api.handle("GET", "/api/routes", key="ключ")

    assert answer.status == 200
    by_name = {route["name"]: route for route in answer.body["routes"]}
    assert list(by_name[ROUTE]["boards"]) == ["ch"]
    assert list(by_name[OTHER]["boards"]) == ["ch", "echo"]
    assert by_name[ROUTE]["origin"] == 200 and by_name[ROUTE]["reversible"]
    assert [board["short"] for board in answer.body["boards"]] == ["CH", "Echo"]


def test_a_route_is_taken_off_a_board_and_put_back_through_the_queue(api):
    assert post(api, "/api/route/board", name=OTHER, slug="echo", on=False).status == 200
    assert lanes_of(api, "echo") == []

    answer = post(api, "/api/route/board", name=OTHER, slug="echo", on=True)

    assert answer.status == 200
    assert pending(api.routes_path) == [{"origin": "Houston, TX", "destination": "Miami, FL",
                                         "only": ["echo"], "name": OTHER}]
    route = next(item for item in answer.body["routes"] if item["name"] == OTHER)
    assert route["queued"] == ["echo"]


def test_a_route_is_paused_and_resumed(api):
    assert post(api, "/api/route/pause", name=ROUTE, paused=True).status == 200
    assert lanes_of(api, "ch")[0]["paused"] is True

    assert post(api, "/api/route/pause", name=ROUTE, paused=False).status == 200

    assert "paused" not in lanes_of(api, "ch")[0]
    assert {"resume": ROUTE} in pending(api.routes_path)


def test_the_reverse_route_is_queued_or_found(api):
    answer = post(api, "/api/route/reverse", name=ROUTE)
    assert answer.body["existed"] is False and answer.body["name"] == "Mundelein, IL → Dallas, TX"
    assert pending(api.routes_path)[0]["origin"] == "Mundelein, IL"


def test_a_route_is_deleted_but_the_last_one_is_refused(api):
    assert post(api, "/api/route/delete", name=OTHER).status == 200
    assert [lane["name"] for lane in lanes_of(api, "ch")] == [ROUTE]

    answer = post(api, "/api/route/delete", name=ROUTE)

    assert answer.status == 400 and "последний маршрут" in answer.body["error"]
    assert [lane["name"] for lane in lanes_of(api, "ch")] == [ROUTE]


def test_an_unknown_route_or_action_is_explained(api):
    assert post(api, "/api/route/reverse", name="нет такого").status == 400
    assert post(api, "/api/route/launch", name=ROUTE).status == 404


def test_one_end_of_the_radius_can_be_changed_alone(api):
    answer = post(api, "/api/settings/radius", route=ROUTE, destination=300)

    assert answer.status == 200
    url = lanes_of(api, "ch")[0]["url"]
    assert "originRadiusMiles=200" in url and "destinationRadiusMiles=300" in url


def test_changes_need_the_key(api):
    assert api.handle("POST", "/api/route/delete", key="чужой", body={"name": ROUTE}).status == 403
    assert api.handle("GET", "/api/loads", key="").status == 403


# ------------------------------------------------------------------ биржи

def test_board_options_are_saved(api):
    answer = post(api, "/api/board", slug="echo", min_interval_seconds="45", autologin=True,
                  enabled=False)

    assert answer.body == {"enabled": False, "min_interval_seconds": 45, "autologin": True}
    state = api.handle("GET", "/api/state", key="ключ").body
    echo = next(item for item in state["sources"] if item["slug"] == "echo")
    assert echo["min_interval_seconds"] == 45 and echo["autologin"] is True
    assert echo["enabled"] is False


@pytest.mark.parametrize("options", [{"min_interval_seconds": "часто"},
                                     {"min_interval_seconds": 99_999}, {}])
def test_nonsense_board_options_are_refused(api, options):
    with pytest.raises(ConfigError):
        set_source_options(api.search_path, slug="echo", **options)


def test_autologin_is_off_by_default_and_reaches_the_engine(api):
    from navisphere.search_config import SearchConfig

    raw = {"mode": "graphql", "find_loads_url": "https://x.test/f", "url_match": "x.test",
           "slug": "x", "lanes": [{"name": "л"}], "graphql": {"url": "https://x.test/g"}}

    assert SearchConfig.parse(raw, api.search_path).autologin is False
    assert SearchConfig.parse({**raw, "autologin": True}, api.search_path).autologin is True


# ------------------------------------------------------------------ лента грузов

def test_the_feed_keeps_what_was_sent_newest_first(api, tmp_path):
    path = tmp_path / loads_feed.FEED_NAME
    load = Load(load_id="7", origin="Dallas, TX (5 mi)", destination="Miami, FL", rate="$2,000",
                miles="1000", source="ch", source_name="C.H. Robinson", url="https://ch.test/7")
    loads_feed.add(path, loads_feed.entry_of(load, why="new", now=1.0))
    loads_feed.add(path, loads_feed.entry_of(load, "♻️ снова", why="again", now=2.0))

    entries = api.handle("GET", "/api/loads", key="ключ").body["loads"]

    assert [entry["at"] for entry in entries] == [2.0, 1.0]
    assert entries[1]["board"] == "C.H. Robinson" and entries[1]["rpm"] == 2.0
    assert entries[0]["why"] == "again" and entries[0]["url"] == "https://ch.test/7"


def test_a_broken_line_does_not_spoil_the_feed(tmp_path):
    path = tmp_path / "feed.jsonl"
    path.write_text('{"at": 1}\nоборванная стр\n{"at": 2}\n', encoding="utf-8")

    assert [item["at"] for item in loads_feed.read(path)] == [2, 1]


def test_a_long_feed_is_trimmed(tmp_path, monkeypatch):
    monkeypatch.setattr(loads_feed, "TRIM_ABOVE_BYTES", 200)
    monkeypatch.setattr(loads_feed, "KEEP_LINES", 3)
    path = tmp_path / "feed.jsonl"

    for index in range(30):
        loads_feed.add(path, {"at": index})

    entries = loads_feed.read(path)
    assert entries[0]["at"] == 29 and len(entries) < 30


# ------------------------------------------------------------------ страница

def test_the_panel_page_is_served(api):
    server = MenuServer(api, port=0)
    server.start()
    try:
        with urllib.request.urlopen(server.base_url + "/panel", timeout=5) as answer:
            page = answer.read().decode("utf-8")
    finally:
        server.stop()

    assert APP_NAME in page and "chrome.webview" in page
    assert "innerHTML" not in page, "данные с бирж — только через textContent"


def test_route_ops_share_the_rules(api):
    config = route_ops.read_config(api.search_path)

    assert route_ops.would_stop_everything(config, ROUTE) is False
    assert route_ops.next_radius(222, up=True) == 250 and route_ops.next_radius(25, up=False) == 25


# ------------------------------------------------------------------ грузы по маршруту

def _feed(tmp_path, *lanes_and_times):
    path = tmp_path / loads_feed.FEED_NAME
    for index, (lane, at) in enumerate(lanes_and_times):
        load = Load(load_id=str(index), origin="Dallas, TX", destination="Miami, FL",
                    lane=lane, source="ch", source_name="C.H. Robinson")
        loads_feed.add(path, loads_feed.entry_of(load, why="new", now=at))
    return path


def test_the_loads_of_one_route_are_picked_from_the_whole_feed(api, tmp_path):
    _feed(tmp_path, (ROUTE, 1.0), (OTHER, 2.0), (ROUTE, 3.0))

    answer = post(api, "/api/loads", lane=ROUTE)

    assert answer.status == 200 and answer.body["lane"] == ROUTE
    assert [entry["at"] for entry in answer.body["loads"]] == [3.0, 1.0]
    assert len(post(api, "/api/loads").body["loads"]) == 3


def test_routes_come_with_how_many_loads_they_brought(api, tmp_path, monkeypatch):
    monkeypatch.setattr("navisphere.webapi._midnight", lambda: 2.5)
    _feed(tmp_path, (ROUTE, 1.0), (OTHER, 2.0), (ROUTE, 3.0))

    counts = api.handle("GET", "/api/routes", key="ключ").body["counts"]

    assert counts[ROUTE] == {"total": 2, "today": 1, "last": 3.0}
    assert counts[OTHER]["today"] == 0


def test_the_map_gets_the_state_shapes(api):
    shapes = api.handle("GET", "/api/states", key="ключ").body["shapes"]
    assert len(shapes["features"]) == 49
    assert api.handle("GET", "/api/states", key="").status == 403


def test_a_states_route_is_queued_from_the_map(api):
    answer = post(api, "/api/route", origin="Dallas, TX", destination="",
                  at={"origin": [32.77, -96.79]}, states={"destination": ["IN", "OH"]})

    assert answer.status == 200
    [item] = pending(api.routes_path)
    assert item["destination"] == "IN, OH"
    assert item["states"] == {"destination": ["IN", "OH"]}
    assert post(api, "/api/route", origin="FL", destination="",
                states={"destination": ["ZZ"]}).status == 400


def test_menu_reads_feed_once_until_it_changes(api, tmp_path, monkeypatch):
    path = tmp_path / loads_feed.FEED_NAME
    path.write_bytes(b'{"at":1,"lane":"A"}\n{"at":2,"lane":"\xd0')
    calls = []
    read = loads_feed._read

    def counted(target, limit):
        calls.append(target)
        return read(target, limit)

    monkeypatch.setattr(loads_feed, "_read", counted)
    assert api._recent() == [{"at": 1, "lane": "A"}]
    api._recent()[0]["lane"] = "edited"
    assert api._recent("A")[0]["at"] == 1
    api._stats()
    api._routes()
    assert calls == [path]
    with path.open("ab") as stream:
        stream.write(b'\x90"}\n')
    assert [item["at"] for item in api._recent()] == [2, 1]
    assert len(calls) == 2
    path.unlink()
    assert api._recent() == []
    loads_feed.add(path, {"at": 3})
    assert api._recent() == [{"at": 3}]


def test_bad_timestamp_and_unicode_separator_do_not_break_routes(tmp_path):
    path = tmp_path / loads_feed.FEED_NAME
    loads_feed.add(path, {"at": "bad", "lane": "A"})
    loads_feed.add(path, {"at": 5, "lane": "A", "note": "one\u2028two"})
    assert loads_feed.lane_counts(loads_feed.read(path), since=4) == {
        "A": {"total": 1, "today": 1, "last": 5}}
    assert loads_feed.read(path, limit=0) == []
