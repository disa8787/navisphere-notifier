"""Настройки из меню: правила, тихие часы, радиусы — с откатом любой правки."""

import json
from datetime import datetime

import pytest

from navisphere import history, settings
from navisphere.errors import ConfigError
from navisphere.rules import QuietHours, Rules

CONFIG = {
    "filters": {"max_weight": 30000, "min_rate_per_mile": 0, "hot_rate_per_mile": 2.5},
    "sources": [
        {"name": "C.H. Robinson", "slug": "ch", "mode": "graphql",
         "find_loads_url": "https://ch.test/find", "graphql": {"url": "https://ch.test/api",
                                                              "kind": "ch"},
         "lanes": [{"name": "Houston, TX → Miami, FL",
                    "url": "https://ch.test/find?originCity=Houston&originRadiusMiles=222"
                           "&destinationRadiusMiles=209"}]},
        {"name": "Uber Freight", "slug": "uber", "mode": "graphql",
         "find_loads_url": "https://uber.test/find", "graphql": {"url": "https://uber.test/api",
                                                                 "kind": "uber"},
         "lanes": [{"name": "Houston, TX → Miami, FL",
                    "url": "https://uber.test/find?pickupCity=Houston&pickupRadius=300"
                           "&dropoffRadius=300"}]},
        {"name": "Emerge", "slug": "emerge", "mode": "graphql",
         "find_loads_url": "https://emerge.test/find",
         "graphql": {"url": "https://emerge.test/api", "kind": "emerge"},
         "lanes": [{"name": "Houston, TX → Miami, FL",
                    "filter": {"originDeadhead": 250, "destinationDeadhead": 250}}]},
        {"name": "Arrive", "slug": "arrive", "mode": "graphql",
         "find_loads_url": "https://arrive.test/find",
         "graphql": {"url": "https://arrive.test/api"},
         "lanes": [{"name": "Mundelein → Dallas", "saved_search": "MUN-DAL"}]},
    ],
}


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    return path


def data_of(path):
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------- правила

def test_rules_are_read_and_changed(search):
    assert settings.read(search)["rules"] == {"max_weight": 30000, "min_rate_per_mile": 0.0,
                                              "hot_rate_per_mile": 2.5}

    settings.update_rules(search, {"max_weight": 28000, "hot_rate_per_mile": 2.8})

    assert data_of(search)["filters"]["max_weight"] == 28000
    assert data_of(search)["filters"]["hot_rate_per_mile"] == 2.8
    assert data_of(search)["filters"]["min_rate_per_mile"] == 0, "остальное не трогаем"


@pytest.mark.parametrize("bad", [{"max_weight": -5}, {"max_weight": "много"},
                                 {"min_rate_per_mile": 99}, {"hot_rate_per_mile": -1}])
def test_nonsense_rules_are_refused(search, bad):
    with pytest.raises(ConfigError):
        settings.update_rules(search, bad)
    assert data_of(search)["filters"]["max_weight"] == 30000


# --------------------------------------------------------------- тихие часы

def test_quiet_hours_are_saved(search):
    settings.update_quiet(search, {"enabled": True, "start": "22:00", "end": "07:00",
                                   "mode": "hot_only"})

    quiet = settings.read(search)["quiet"]
    assert quiet == {"enabled": True, "start": "22:00", "end": "07:00", "mode": "hot_only"}


@pytest.mark.parametrize("bad", [{"start": "25:00"}, {"end": "7"}, {"mode": "громко"}])
def test_strange_quiet_hours_are_refused(search, bad):
    with pytest.raises(ConfigError):
        settings.update_quiet(search, {"enabled": True, "start": "22:00", "end": "07:00",
                                       "mode": "silent", **bad})


@pytest.mark.parametrize("clock, inside", [
    ("23:30", True), ("02:00", True), ("06:59", True), ("07:00", False), ("12:00", False),
    ("21:59", False), ("22:00", True),
])
def test_overnight_quiet_hours(clock, inside):
    quiet = QuietHours(enabled=True, start="22:00", end="07:00", mode="silent")
    hour, minute = map(int, clock.split(":"))

    assert quiet.active(datetime(2026, 10, 18, hour, minute)) is inside


def test_daytime_quiet_hours():
    quiet = QuietHours(enabled=True, start="12:00", end="13:00", mode="silent")

    assert quiet.active(datetime(2026, 10, 18, 12, 30))
    assert not quiet.active(datetime(2026, 10, 18, 13, 30))


def test_switched_off_quiet_hours_never_apply():
    assert not QuietHours(enabled=False).active(datetime(2026, 10, 18, 23, 0))


def test_quiet_hours_come_from_search_json():
    rules = Rules.parse({"quiet": {"enabled": True, "start": "22:00", "end": "07:00",
                                   "mode": "hot_only"}})

    assert rules.quiet.mode == "hot_only"


# ------------------------------------------------------------------- радиусы

def test_routes_show_their_radius_on_every_board(search):
    routes = {route["name"]: route for route in settings.read(search)["routes"]}

    houston = routes["Houston, TX → Miami, FL"]
    assert houston["boards"] == ["C.H. Robinson", "Uber Freight", "Emerge"]
    assert houston["origin"] == 222 and houston["destination"] == 209


def test_a_radius_is_set_on_every_board_of_the_route(search):
    changed = settings.set_radius(search, "Houston, TX → Miami, FL", origin=150, destination=200)

    assert changed == ["C.H. Robinson", "Uber Freight", "Emerge"]
    data = data_of(search)
    ch, uber, emerge = (source["lanes"][0] for source in data["sources"][:3])
    assert "originRadiusMiles=150" in ch["url"] and "destinationRadiusMiles=200" in ch["url"]
    assert "pickupRadius=150" in uber["url"] and "dropoffRadius=200" in uber["url"]
    assert emerge["filter"]["originDeadhead"] == 150
    assert all(lane["max_miles"] == {"origin": 150, "destination": 200}
               for lane in (ch, uber, emerge)), "бот и сам отсекает дальние грузы"


def test_a_saved_search_route_gets_the_bots_own_radius(search):
    """Радиус сохранённого поиска Arrive живёт на сайте — бот режет по подсылу сам."""
    settings.set_radius(search, "Mundelein → Dallas", origin=100, destination=250)

    lane = data_of(search)["sources"][3]["lanes"][0]
    assert lane["max_miles"] == {"origin": 100, "destination": 250}


@pytest.mark.parametrize("miles", [0, 5, 900])
def test_a_strange_radius_is_refused(search, miles):
    with pytest.raises(ConfigError):
        settings.set_radius(search, "Houston, TX → Miami, FL", origin=miles, destination=200)


def test_an_unknown_route_is_explained(search):
    with pytest.raises(ConfigError, match="не нашёл"):
        settings.set_radius(search, "Нигде → Никуда", origin=100, destination=100)


# --------------------------------------------------------------------- откат

def test_every_change_can_be_rolled_back(search):
    settings.update_rules(search, {"max_weight": 20000})
    settings.set_radius(search, "Houston, TX → Miami, FL", origin=100, destination=100)

    steps = history.entries(search)
    assert [step["reason"] for step in steps][:2] == [
        "Радиус «Houston, TX → Miami, FL»: 100 / 100 mi", "Правила: вес до 20000"]

    history.restore(search, steps[1]["id"])

    data = data_of(search)
    assert data["filters"]["max_weight"] == 30000, "вернулось как было до правки"
    assert "max_miles" not in data["sources"][0]["lanes"][0]


def test_a_rollback_can_itself_be_undone(search):
    settings.update_rules(search, {"max_weight": 20000})
    history.restore(search, history.entries(search)[0]["id"])

    undo = history.entries(search)[0]
    assert undo["reason"].startswith("Перед откатом")
    history.restore(search, undo["id"])

    assert data_of(search)["filters"]["max_weight"] == 20000


def test_history_keeps_only_the_recent_snapshots(search):
    for weight in range(10_000, 10_000 + 40 * 100, 100):
        settings.update_rules(search, {"max_weight": weight})

    assert len(history.entries(search, limit=100)) == history.KEEP
    files = list((search.parent / "backups").glob("search-*.json"))
    assert len(files) == history.KEEP


def test_an_unknown_snapshot_is_refused(search):
    with pytest.raises(ConfigError):
        history.restore(search, "../../etc/passwd")


@pytest.mark.parametrize("typed", ["44,000", "44 000", "44000 lb", "44000"])
def test_weight_with_thousands_separators_is_the_full_weight(search, typed):
    """«44,000» раньше становилось 44 lb — и правила отсекали все грузы."""
    settings.update_rules(search, {"max_weight": typed})

    assert data_of(search)["filters"]["max_weight"] == 44000


def test_a_decimal_comma_still_works_for_rates(search):
    settings.update_rules(search, {"min_rate_per_mile": "2,5"})

    assert data_of(search)["filters"]["min_rate_per_mile"] == 2.5
