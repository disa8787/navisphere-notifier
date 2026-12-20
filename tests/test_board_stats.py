"""Статистика в «Грузах»: что на каждой бирже и на каждом направлении поиска.

Бот после каждого чтения запоминает по направлениям, сколько грузов на борде и лучшую
ставку за милю (`lane_stats`). Меню добавляет к этому, сколько прислано сегодня и когда
последний, — по ленте присланных (`board_stats`).
"""

import json

import pytest

from navisphere import status
from navisphere.board_stats import overview
from navisphere.lane_stats import LaneStats
from navisphere.loads import Load
from navisphere.webapi import Api

ROUTE = "Dallas, TX → Mundelein, IL"
BACK = "Mundelein, IL → Dallas, TX"


def load(lane, rate="$2,000", miles="1000", load_id="1"):
    return Load(load_id=load_id, origin="A", destination="B", rate=rate, miles=miles, lane=lane)


# ------------------------------------------------------------ по направлениям

def test_loads_are_counted_per_lane_with_the_best_rate():
    stats = LaneStats(clock=lambda: 100.0)

    stats.note("C.H. Robinson", [load(ROUTE, "$2,000", "1000"), load(ROUTE, "$3,000", "1000"),
                                 load(BACK, "Bid", "")])

    lanes = stats.snapshot()["C.H. Robinson"]["lanes"]
    assert lanes[ROUTE] == {"loads": 2, "best_rpm": 3.0}
    assert lanes[BACK] == {"loads": 1, "best_rpm": 0.0}, "без ставки — 0, но груз посчитан"
    assert stats.snapshot()["C.H. Robinson"]["at"] == 100.0


def test_a_new_reading_replaces_the_old_one():
    """Груз ушёл с борда — на направлении стало меньше, а не столько же."""
    stats = LaneStats()
    stats.note("Uber Freight", [load(ROUTE), load(BACK)])

    stats.note("Uber Freight", [load(ROUTE)])

    assert stats.snapshot()["Uber Freight"]["lanes"] == {ROUTE: {"loads": 1, "best_rpm": 2.0}}


def test_an_unread_lane_keeps_its_last_count():
    """Направление не прочиталось — его число не обнуляется, пока не прочтётся снова."""
    stats = LaneStats()
    stats.note("Arrive", [load(ROUTE), load(ROUTE), load(BACK)])

    stats.note("Arrive", [load(ROUTE)], broken={BACK})

    lanes = stats.snapshot()["Arrive"]["lanes"]
    assert lanes[ROUTE]["loads"] == 1 and lanes[BACK]["loads"] == 1
    assert stats.snapshot()["Arrive"]["broken"] == [BACK]


def test_the_snapshot_is_a_copy():
    stats = LaneStats()
    stats.note("Echo", [load(ROUTE)])

    stats.snapshot()["Echo"]["lanes"][ROUTE]["loads"] = 99

    assert stats.snapshot()["Echo"]["lanes"][ROUTE]["loads"] == 1


def test_the_status_file_keeps_the_lanes(tmp_path):
    path = tmp_path / "status.json"
    status.save_status(path, total=3, new=0, sent=0, failed=[], by_source={"CH": 3},
                       next_poll_seconds=1, lanes={"CH": {"at": 5.0, "lanes": {
                           ROUTE: {"loads": 3, "best_rpm": 2.5}}, "broken": []}})

    assert status.load_status(path)["lanes"]["CH"]["lanes"][ROUTE]["loads"] == 3


# ------------------------------------------------------------ сводка для меню

CONFIG = {"sources": [
    {"slug": "ch", "name": "C.H. Robinson", "lanes": [{"name": ROUTE}, {"name": BACK}]},
    {"slug": "echo", "name": "Echo", "lanes": [{"name": ROUTE}, {"name": BACK, "paused": True}]},
    {"slug": "off", "name": "Выключенная", "enabled": False, "lanes": [{"name": ROUTE}]},
]}
TODAY = 1_000_000.0
STATUS = {
    "at": TODAY + 500, "failed": ["Echo"], "reasons": {"Echo": "ждёт входа"},
    "by_source": {"C.H. Robinson": 7, "Echo": 0},
    "reads": {"C.H. Robinson": {"at": TODAY + 499, "per_min": 20}},
    "lanes": {"C.H. Robinson": {"at": TODAY + 499, "broken": [],
                                "lanes": {ROUTE: {"loads": 7, "best_rpm": 3.1}}}},
}
FEED = [
    {"at": TODAY + 400, "board": "C.H. Robinson", "slug": "ch", "lane": ROUTE},
    {"at": TODAY + 300, "board": "C.H. Robinson", "slug": "ch", "lane": ROUTE},
    {"at": TODAY + 200, "board": "Echo", "slug": "echo", "lane": BACK},
    {"at": TODAY - 50, "board": "C.H. Robinson", "slug": "ch", "lane": ROUTE},  # вчера
]


def test_boards_show_what_is_on_them_and_what_was_sent_today():
    stats = overview(CONFIG, STATUS, FEED, today_start=TODAY)

    ch, echo = stats["boards"]
    assert [board["name"] for board in stats["boards"]] == ["C.H. Robinson", "Echo"]
    assert ch == {"name": "C.H. Robinson", "slug": "ch", "short": "CH", "loads": 7,
                  "per_min": 20, "failed": False, "reason": "", "sent_today": 2,
                  "last_sent": TODAY + 400,
                  "lanes": [{"name": ROUTE, "loads": 7, "best_rpm": 3.1, "paused": False,
                             "down": None},
                            {"name": BACK, "loads": 0, "best_rpm": 0.0, "paused": False,
                             "down": None}],
                  "down": None}
    assert echo["failed"] and echo["reason"] == "ждёт входа" and echo["sent_today"] == 1
    assert echo["lanes"][0]["loads"] is None, "Echo ещё не читался — числа нет, а не ноль"
    assert echo["lanes"][1]["paused"] is True


def test_routes_add_up_their_boards():
    stats = overview(CONFIG, STATUS, FEED, today_start=TODAY)

    by_name = {route["name"]: route for route in stats["routes"]}
    assert by_name[ROUTE] == {"name": ROUTE, "loads": 7, "best_rpm": 3.1, "paused": False,
                              "sent_today": 2, "last_sent": TODAY + 400, "down": [],
                              "boards": [{"short": "CH", "loads": 7}, {"short": "Echo", "loads": None}]}
    assert by_name[BACK]["paused"] is False, "пауза только на Echo — на CH ищется"
    assert by_name[BACK]["sent_today"] == 1
    assert stats["sent_today"] == 3 and stats["loads"] == 7


def test_a_route_paused_everywhere_is_marked():
    config = {"sources": [{"slug": "ch", "name": "C.H. Robinson",
                           "lanes": [{"name": ROUTE, "paused": True}]}]}

    stats = overview(config, {}, [], today_start=TODAY)

    assert stats["routes"] == [{"name": ROUTE, "loads": None, "best_rpm": 0.0, "paused": True,
                                "sent_today": 0, "last_sent": None, "down": [],
                                "boards": [{"short": "CH", "loads": None}]}]


def test_what_does_not_search_is_marked_and_listed():
    """25.11: Arrive без входа и его «Mundelein → Dallas · Reefer» — всё видно красным."""
    status = {**STATUS, "down": {
        "boards": {"Echo": {"since": TODAY + 100, "reason": "сайт не пускает"}},
        "lanes": {"C.H. Robinson": {ROUTE: {"since": TODAY + 50, "reason": "ошибка сервера"},
                                    f"{BACK} · Reefer": {"since": TODAY + 60,
                                                         "reason": "Cannot return null"}}}}}

    stats = overview(CONFIG, status, FEED, today_start=TODAY)

    ch, echo = stats["boards"]
    assert echo["down"] == {"since": TODAY + 100, "reason": "сайт не пускает"}
    assert ch["down"] is None
    route, back = ch["lanes"]
    assert route["down"] == {"since": TODAY + 50, "reason": "ошибка сервера"}
    assert back["down"] == {"since": TODAY + 60, "reason": "Reefer: Cannot return null",
                            "types": ["Reefer"]}, "фургоны на нём ищутся — не ищется только Reefer"
    assert [item["title"] for item in stats["down"]] == [
        "Echo", f"C.H. Robinson · {ROUTE}", f"C.H. Robinson · {BACK} · Reefer"]
    by_name = {item["name"]: item for item in stats["routes"]}
    assert by_name[ROUTE]["down"] == ["CH", "Echo"], "на CH сломано направление, Echo лежит целиком"
    assert by_name[BACK]["down"] == ["CH"], "на Echo оно на паузе — это не сбой"


def test_without_trouble_nothing_is_red():
    stats = overview(CONFIG, STATUS, FEED, today_start=TODAY)

    assert stats["down"] == []
    assert all(board["down"] is None for board in stats["boards"])
    assert all(route["down"] == [] for route in stats["routes"])


def test_the_menu_answers_with_statistics(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    status.save_status(tmp_path / "status.json", total=7, new=0, sent=0, failed=[],
                       by_source={"C.H. Robinson": 7}, next_poll_seconds=1,
                       lanes=STATUS["lanes"])
    api = Api(search_path=search, status_path=tmp_path / "status.json", key="k")

    answer = api.handle("GET", "/api/stats", key="k")

    assert answer.status == 200
    assert answer.body["boards"][0]["lanes"][0]["loads"] == 7
    assert {route["name"] for route in answer.body["routes"]} == {ROUTE, BACK}
