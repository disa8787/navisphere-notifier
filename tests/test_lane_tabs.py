"""Вкладки направлений в программе — как раньше в Chrome: по вкладке на направление CH и Uber."""

from __future__ import annotations

from navisphere.app import tabs_model
from navisphere.app.tabs_model import BoardPage, Tabs

DALLAS = ("Dallas, TX → Mundelein, IL", "https://ch.test/find?o=Dallas")
MIAMI = ("Miami, FL → Mundelein, IL", "https://ch.test/find?o=Miami")
CH = BoardPage(slug="ch", name="C.H. Robinson", url="https://ch.test/find", marks=("ch.test",),
               lanes=(DALLAS, MIAMI))
ECHO = BoardPage(slug="echo", name="Echo", url="https://echo.test/find")


def test_every_lane_gets_its_own_tab_once_right_after_its_board():
    tabs = Tabs()
    tabs.ensure_boards([CH, ECHO])

    created = tabs.ensure_lanes([CH, ECHO])
    again = tabs.ensure_lanes([CH, ECHO])

    assert [tab.url for tab in created] == [DALLAS[1], MIAMI[1]] and again == []
    assert [tab.board or tab.lane for tab in tabs.items] == [
        "ch", "ch|" + DALLAS[0], "ch|" + MIAMI[0], "echo"]
    assert tabs.items[1].title == "CH · Dallas, TX → Mundelein, IL"
    assert tabs.active == tabs.items[0].id, "вкладки направлений открываются в фоне"


def test_a_lane_tab_keeps_its_name_and_cannot_be_closed():
    tabs = Tabs()
    lane = tabs.ensure_lanes([CH])[0]

    tabs.update(lane.id, title="Find Loads - Navisphere", url="https://ch.test/find/single?id=1")

    assert tabs.get(lane.id).title == "CH · Dallas, TX → Mundelein, IL"
    assert tabs.get(lane.id).url == "https://ch.test/find/single?id=1"
    assert tabs.close(lane.id) is False
    assert tabs.state()[0]["pinned"] is True


def test_a_removed_route_leaves_a_plain_tab():
    tabs = Tabs()
    tabs.ensure_lanes([CH])
    miami = tabs.items[1]

    tabs.ensure_lanes([BoardPage(slug="ch", name="C.H. Robinson", url=CH.url, lanes=(DALLAS,))])

    assert tabs.get(miami.id).lane == "" and tabs.close(miami.id) is True


def test_lane_tabs_come_back_on_their_search_after_a_restart(tmp_path):
    path = tmp_path / "tabs.json"
    tabs = Tabs()
    tabs.ensure_boards([CH])
    lane = tabs.ensure_lanes([CH])[0]
    tabs.update(lane.id, url="https://ch.test/find/single?loadNumber=5")

    tabs_model.save(path, tabs, [CH])
    loaded = tabs_model.load(path)

    assert loaded.get(lane.id).lane == "ch|" + DALLAS[0]
    assert loaded.get(lane.id).url == DALLAS[1]
    assert loaded.ensure_lanes([CH]) == []


def test_lanes_come_from_boards_that_keep_tabs_and_have_links():
    boards = tabs_model.boards_from([
        {"slug": "ch", "name": "C.H. Robinson", "find_loads_url": "https://ch.test",
         "tabs": {"keep": True},
         "lanes": [{"name": "A → B", "url": "https://ch.test/a"}, {"name": "без ссылки"}]},
        {"slug": "arrive", "find_loads_url": "https://arrive.test", "tabs": {"keep": False},
         "lanes": [{"name": "A → B", "url": "https://arrive.test/a"}]},
        {"slug": "emerge", "find_loads_url": "https://emerge.test", "lanes": [{"name": "A → B"}]},
    ])

    assert [board.lanes for board in boards] == [(("A → B", "https://ch.test/a"),), (), ()]


def test_switched_off_lane_tabs_setting_is_respected():
    tabs = Tabs()
    tabs.ensure_lanes([CH])
    tabs.ensure_lanes([BoardPage(slug="ch", name="C.H. Robinson", url=CH.url)])

    assert all(tab.lane == "" for tab in tabs.items)
