"""Вкладка биржи осталась на странице входа, а биржа читается — вкладка возвращается на биржу.

30.11 у Echo: автовход нажал «Продолжить» во вкладке биржи, человек вошёл в соседней вкладке —
бот читал Echo, а вкладка биржи так и показывала вход.
"""

from types import SimpleNamespace

import pytest

from navisphere import runner
from navisphere.search_config import LoginSettings

LOGIN = "https://echo-prod.us.auth0.com/u/login/password?state=x"
BOARD = "https://echodrive.echo.com/carrier/1/availableLoads"


class Page:
    def __init__(self, url):
        self.url = url
        self.went = []

    def goto(self, url, **_kwargs):
        self.went.append(url)
        self.url = url


def echo():
    return SimpleNamespace(slug="echo", name="Echo", find_loads_url=BOARD,
                           login=LoginSettings(page_match="echo-prod.us.auth0.com"))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    runner._RETURNED.clear()
    now = [1_000.0]
    monkeypatch.setattr(runner.time, "time", lambda: now[0])
    return now


def test_a_stuck_login_tab_of_a_working_board_goes_back(fresh):
    stuck, working = Page(LOGIN), Page(BOARD)
    context = SimpleNamespace(pages=[stuck, working])

    runner._back_from_login(context, [echo()], reads={"Echo": {"at": 990.0}}, down=set())

    assert stuck.went == [BOARD] and working.went == []


@pytest.mark.parametrize("reads, down", [
    ({}, set()),                               # ещё ни разу не прочиталась
    ({"Echo": {"at": 100.0}}, set()),          # читалась давно — вход, видимо, нужен
    ({"Echo": {"at": 990.0}}, {"Echo"}),       # сейчас не ищет
])
def test_a_board_that_is_not_reading_keeps_its_login_page(reads, down):
    stuck = Page(LOGIN)

    runner._back_from_login(SimpleNamespace(pages=[stuck]), [echo()], reads=reads, down=down)

    assert stuck.went == []


def test_a_board_waiting_for_a_code_keeps_its_login_page(monkeypatch):
    stuck = Page(LOGIN)
    monkeypatch.setattr(runner.CODES, "is_waiting", lambda slug: slug == "echo")

    runner._back_from_login(SimpleNamespace(pages=[stuck]), [echo()],
                            reads={"Echo": {"at": 990.0}}, down=set())

    assert stuck.went == []


def test_not_more_than_once_in_five_minutes(fresh):
    stuck = Page(LOGIN)
    context = SimpleNamespace(pages=[stuck])
    runner._back_from_login(context, [echo()], reads={"Echo": {"at": 990.0}}, down=set())
    stuck.url = LOGIN                          # сайт вернул на вход
    fresh[0] += 60

    runner._back_from_login(context, [echo()], reads={"Echo": {"at": 1050.0}}, down=set())

    assert stuck.went == [BOARD], "не дёргаем сайт каждый цикл"
