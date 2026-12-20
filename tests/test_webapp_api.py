"""Запросы меню: что отвечает бот на обращения страницы.

Сервер слушает только свой компьютер, но ключ всё равно нужен: мини-апп
открывается по ссылке, и без ключа ею мог бы воспользоваться кто угодно, кому
она попалась на глаза.
"""

import json

import pytest

from navisphere.webapi import Api


@pytest.fixture
def search_file(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({
        "sources": [
            {"name": "C.H. Robinson", "slug": "ch", "url_match": "navispherecarrier.com",
             "mode": "dom", "find_loads_url": "https://www.navispherecarrier.com/find-loads",
             "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
             "lanes": [{"name": "Mundelein → Dallas",
                        "url": "https://www.navispherecarrier.com/find-loads?originCity=Mundelein"}]},
            {"name": "Arrive Logistics", "slug": "arrive", "url_match": "arrivelogistics.com",
             "mode": "graphql", "enabled": False,
             "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
             "graphql": {"url": "https://carrier.arrivelogistics.com/graphql"},
             "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
             "lanes": [{"name": "Mundelein → Houston", "saved_search": "MUN-HOU"}]},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def api(tmp_path, search_file):
    status = tmp_path / "status.json"
    status.write_text(json.dumps({
        "at": 1760000000.0, "total": 242, "new": 2, "sent": 2, "failed": ["Emerge"],
        "by_source": {"C.H. Robinson": 35, "Arrive Logistics": 0},
        "next_poll_seconds": 50,
    }), encoding="utf-8")
    return Api(search_path=search_file, status_path=status, key="секрет",
               routes_path=tmp_path / "routes.json")


# ----------------------------------------------------------------- доступ

def test_a_wrong_key_is_refused(api):
    answer = api.handle("GET", "/api/state", key="чужой")

    assert answer.status == 403
    assert "кнопкой в чате" in answer.body["error"], "человеку понятно, что делать"


def test_an_unknown_path_is_a_clear_404(api):
    assert api.handle("GET", "/api/нету", key="секрет").status == 404


# ------------------------------------------------------------- что показать

def test_state_lists_sources_and_lanes(api):
    answer = api.handle("GET", "/api/state", key="секрет")

    assert answer.status == 200
    sources = {item["slug"]: item for item in answer.body["sources"]}
    assert sources["ch"]["name"] == "C.H. Robinson"
    assert sources["ch"]["enabled"] is True
    assert sources["arrive"]["enabled"] is False
    assert [lane["name"] for lane in sources["ch"]["lanes"]] == ["Mundelein → Dallas"]
    assert sources["arrive"]["lanes"][0]["saved_search"] == "MUN-HOU"


def test_state_carries_the_last_cycle(api):
    body = api.handle("GET", "/api/state", key="секрет").body

    assert body["status"]["total"] == 242
    assert body["status"]["by_source"]["C.H. Robinson"] == 35
    assert body["status"]["failed"] == ["Emerge"]


def test_state_tells_when_the_newest_loads_came(api, tmp_path):
    """По этим временам меню рисует «новые» у раздела «Грузы», не таская всю ленту."""
    feed = tmp_path / "recent_loads.jsonl"
    feed.write_text("\n".join(json.dumps({"at": at, "load_id": str(at), "origin": "Dallas, TX"})
                              for at in (100.0, 200.0, 300.0)) + "\n", encoding="utf-8")

    body = api.handle("GET", "/api/state", key="секрет").body

    assert body["feed_at"] == [300.0, 200.0, 100.0], "свежие — первыми"


def test_without_a_feed_there_is_nothing_new(api):
    assert api.handle("GET", "/api/state", key="секрет").body["feed_at"] == []


def test_a_silent_source_is_marked(api):
    """Ноль грузов — то, ради чего в меню и заглядывают."""
    body = api.handle("GET", "/api/state", key="секрет").body
    sources = {item["slug"]: item for item in body["sources"]}

    assert sources["arrive"]["last_loads"] == 0
    assert sources["ch"]["last_loads"] == 35


# -------------------------------------------------------------- что менять

def test_a_lane_is_added(api, search_file):
    answer = api.handle("POST", "/api/lane", key="секрет", body={
        "url": "https://www.navispherecarrier.com/find-loads?originCity=Joliet",
        "name": "Joliet → Dallas",
    })

    assert answer.status == 200
    data = json.loads(search_file.read_text(encoding="utf-8"))
    names = [lane["name"] for lane in data["sources"][0]["lanes"]]
    assert "Joliet → Dallas" in names


def test_adding_a_duplicate_explains_itself(api):
    answer = api.handle("POST", "/api/lane", key="секрет", body={
        "url": "https://www.navispherecarrier.com/find-loads?originCity=Mundelein"})

    assert answer.status == 400
    assert "уже есть" in answer.body["error"]


def test_an_unknown_site_explains_itself(api):
    answer = api.handle("POST", "/api/lane", key="секрет",
                        body={"url": "https://example.com/x"})

    assert answer.status == 400
    assert "не знаю" in answer.body["error"]


def test_a_lane_is_removed(api, search_file):
    answer = api.handle("POST", "/api/lane/remove", key="секрет",
                        body={"slug": "ch", "name": "Mundelein → Dallas"})

    assert answer.status == 200
    data = json.loads(search_file.read_text(encoding="utf-8"))
    assert data["sources"][0]["lanes"] == []


def test_removing_what_is_absent_says_so(api):
    answer = api.handle("POST", "/api/lane/remove", key="секрет",
                        body={"slug": "ch", "name": "нет такого"})

    assert answer.status == 404


def test_a_source_is_switched(api, search_file):
    answer = api.handle("POST", "/api/source", key="секрет",
                        body={"slug": "arrive", "enabled": True})

    assert answer.status == 200
    data = json.loads(search_file.read_text(encoding="utf-8"))
    assert data["sources"][1]["enabled"] is True


def test_changes_need_the_key(api, search_file):
    before = search_file.read_text(encoding="utf-8")

    answer = api.handle("POST", "/api/lane", key="", body={
        "url": "https://www.navispherecarrier.com/find-loads?originCity=Joliet"})

    assert answer.status == 403
    assert search_file.read_text(encoding="utf-8") == before


# ------------------------------------------------------------------ пауза

def test_the_menu_pauses_and_resumes_notifications(api, tmp_path):
    from navisphere.pause import is_paused

    answer = api.handle("POST", "/api/pause", key="секрет", body={})

    assert answer.status == 200
    assert is_paused(tmp_path / "pause.json")
    assert api.handle("GET", "/api/state", key="секрет").body["pause"]["paused"] is True

    api.handle("POST", "/api/resume", key="секрет", body={})

    state = api.handle("GET", "/api/state", key="секрет").body
    assert state["pause"] == {"paused": False, "note": ""}


def test_a_timed_pause_from_the_menu(api, tmp_path):
    answer = api.handle("POST", "/api/pause", key="секрет", body={"hours": 2})

    assert answer.status == 200
    assert "до" in answer.body["note"]


def test_a_strange_pause_is_refused(api):
    answer = api.handle("POST", "/api/pause", key="секрет", body={"hours": "навсегда"})

    assert answer.status == 400


# ---------------------------------------------------- настройки и откат

def test_settings_are_shown(api):
    answer = api.handle("GET", "/api/settings", key="секрет")

    assert answer.status == 200
    assert set(answer.body) >= {"rules", "quiet", "routes", "history"}
    assert any(route["name"] == "Mundelein → Dallas" for route in answer.body["routes"])


def test_rules_are_changed_from_the_menu(api, search_file):
    answer = api.handle("POST", "/api/settings/rules", key="секрет",
                        body={"max_weight": 25000})

    assert answer.status == 200 and answer.body["rules"]["max_weight"] == 25000
    assert json.loads(search_file.read_text(encoding="utf-8"))["filters"]["max_weight"] == 25000


def test_a_bad_value_is_explained(api):
    answer = api.handle("POST", "/api/settings/rules", key="секрет", body={"max_weight": -1})

    assert answer.status == 400 and "вес" in answer.body["error"]


def test_quiet_hours_from_the_menu(api):
    answer = api.handle("POST", "/api/settings/quiet", key="секрет",
                        body={"enabled": True, "start": "23:00", "end": "06:30",
                              "mode": "silent"})

    assert answer.status == 200 and answer.body["quiet"]["start"] == "23:00"


def test_a_radius_from_the_menu(api, search_file):
    answer = api.handle("POST", "/api/settings/radius", key="секрет",
                        body={"route": "Mundelein → Dallas", "origin": 150, "destination": 250})

    assert answer.status == 200 and answer.body["changed"] == ["C.H. Robinson"]


def test_menu_changes_land_in_history_and_roll_back(api, search_file):
    before = search_file.read_text(encoding="utf-8")
    api.handle("POST", "/api/source", key="секрет", body={"slug": "ch", "enabled": False})
    api.handle("POST", "/api/lane/remove", key="секрет",
               body={"slug": "ch", "name": "Mundelein → Dallas"})

    steps = api.handle("GET", "/api/settings", key="секрет").body["history"]
    assert [step["reason"] for step in steps[:2]] == [
        "Убрано направление «Mundelein → Dallas» (ch)", "Выключена биржа ch"]

    answer = api.handle("POST", "/api/history/restore", key="секрет", body={"id": steps[1]["id"]})

    assert answer.status == 200
    assert json.loads(search_file.read_text(encoding="utf-8")) == json.loads(before)
