"""Окно: вкладки, оставшиеся на странице входа, возвращаются к поиску, когда биржа вошла."""

from navisphere.app.login_tabs import (READ_RECENTLY_SECONDS, RETURN_EVERY_SECONDS, home_of,
                                       signed_in_boards, to_return)
from navisphere.app.tabs_model import BoardPage, Tab, boards_from, lane_key

NOW = 1_000_000.0
CH = BoardPage(slug="ch", name="C.H. Robinson", url="https://www.navispherecarrier.com/find-loads",
               marks=("navispherecarrier.com",),
               lanes=(("Dallas", "https://www.navispherecarrier.com/find-loads/single?o=dal"),))
ECHO = BoardPage(slug="echo", name="Echo", url="https://www.echodrive.com/loads",
                 marks=("echodrive.com", "auth.echo.com"), login_mark="auth.echo.com")
BOARDS = [CH, ECHO]

MAIN = Tab(id="t1", url="https://www.navispherecarrier.com/login", board="ch")
LANE = Tab(id="t2", url="https://www.navispherecarrier.com/login?redirect=/find-loads",
           lane=lane_key("ch", "Dallas"))
ECHO_TAB = Tab(id="t3", url="https://auth.echo.com/u/login?state=x", board="echo")


def status(*, read=("C.H. Robinson", "Echo"), age=10.0, down=(), attention=()):
    return {"reads": {name: {"at": NOW - age} for name in read},
            "down": {"boards": {name: "не ищет" for name in down}, "lanes": {}},
            "attention": [{"slug": slug} for slug in attention]}


def test_tabs_on_the_login_page_go_home_once_the_board_reads():
    found = to_return([MAIN, LANE, ECHO_TAB], boards=BOARDS, awake=["t1", "t2", "t3"],
                      status=status(), returned={}, now=NOW)

    assert found == [("t1", CH.url), ("t2", CH.lanes[0][1]), ("t3", ECHO.url)]


def test_a_tab_already_on_its_page_is_left_alone():
    fine = Tab(id="t1", url="https://www.navispherecarrier.com/find-loads", board="ch")

    assert to_return([fine], boards=BOARDS, awake=["t1"], status=status(),
                     returned={}, now=NOW) == []


def test_while_the_board_waits_for_a_code_or_does_not_read_the_login_tab_stays():
    for state in (status(attention=("ch",)), status(down=("C.H. Robinson",)),
                  status(age=READ_RECENTLY_SECONDS + 1), status(read=())):
        assert to_return([MAIN], boards=BOARDS, awake=["t1"], status=state,
                         returned={}, now=NOW) == [], state


def test_a_sleeping_tab_is_not_touched():
    assert to_return([MAIN], boards=BOARDS, awake=[], status=status(),
                     returned={}, now=NOW) == []


def test_the_same_tab_is_not_sent_home_too_often():
    assert to_return([MAIN], boards=BOARDS, awake=["t1"], status=status(),
                     returned={"t1": NOW - 10}, now=NOW) == []
    assert to_return([MAIN], boards=BOARDS, awake=["t1"], status=status(),
                     returned={"t1": NOW - RETURN_EVERY_SECONDS - 1}, now=NOW) == [("t1", CH.url)]


def test_ordinary_tabs_are_not_boards_tabs():
    loose = Tab(id="t9", url="https://www.navispherecarrier.com/login")

    assert home_of(loose, BOARDS) == ""
    assert to_return([loose], boards=BOARDS, awake=["t9"], status=status(),
                     returned={}, now=NOW) == []


def test_signed_in_boards_by_name_from_the_status():
    assert signed_in_boards(status(read=("Echo",)), BOARDS, now=NOW) == {"echo"}


def test_the_login_site_comes_from_search_json():
    boards = boards_from([{"slug": "echo", "name": "Echo", "find_loads_url": "https://x.test/",
                           "url_match": "x.test", "login": {"page_match": "auth.echo.com"}}])

    assert boards[0].login_mark == "auth.echo.com"
