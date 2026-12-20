"""«Нужен код» на компьютере: биржа ждёт человека на входе — всплывает сообщение.

30.11: «если просит код, чтобы выбивало сообщение, что там надо ввести код».
"""

from types import SimpleNamespace

import pytest

from navisphere import attention, signin, status
from navisphere.app import login_alerts
from navisphere.app.login_alerts import LoginAlerts, headline
from navisphere.attention import Attention
from navisphere.search_config import LoginSettings


# ---------------------------------------------------------------- движок: отметка


def test_a_board_waiting_for_a_code_is_listed_with_its_login_site_only():
    now = [100.0]
    marks = Attention(clock=lambda: now[0])

    marks.need("echo", "Echo", "code",
               url="https://echo-prod.us.auth0.com/u/login/password?state=SECRETSTATE")

    assert marks.snapshot() == [{"slug": "echo", "board": "Echo", "kind": "code",
                                 "since": 100.0, "host": "echo-prod.us.auth0.com"}]
    assert "SECRETSTATE" not in str(marks.snapshot()), "адрес целиком наружу не уходит"


def test_asking_again_keeps_the_time_and_signing_in_clears_it():
    now = [100.0]
    marks = Attention(clock=lambda: now[0])
    marks.need("ch", "C.H. Robinson", "code")
    now[0] = 400.0
    marks.need("ch", "C.H. Robinson", "code")

    assert marks.snapshot()[0]["since"] == 100.0, "иначе уведомление всплывало бы каждый цикл"
    marks.clear("ch")
    assert marks.snapshot() == []


def test_unknown_kinds_are_ignored():
    marks = Attention()
    marks.need("ch", "CH", "something")
    assert marks.snapshot() == []


def test_status_carries_the_requests(tmp_path):
    path = tmp_path / "status.json"
    item = {"slug": "echo", "board": "Echo", "kind": "code", "since": 1.0, "host": "h"}

    status.save_status(path, total=0, new=0, sent=0, failed=[], by_source={},
                       next_poll_seconds=3, attention=[item])

    assert status.load_status(path)["attention"] == [item]


@pytest.mark.parametrize("outcome, kind", [("code", "code"), ("captcha", "captcha"),
                                           ("manual", "login")])
def test_sign_in_help_marks_what_the_person_must_do(tmp_path, monkeypatch, outcome, kind):
    marks = Attention()
    monkeypatch.setattr(signin, "ATTENTION", marks)
    monkeypatch.setattr(signin, "request_code", lambda *_a, **_k: outcome)
    signin.forget()
    config = SimpleNamespace(alert_cooldown_minutes=60, cdp_port=0,
                             seen_store_path=tmp_path / "seen.json")
    tab = SimpleNamespace(url="https://login.example.test/okta?code=1")
    source = SimpleNamespace(slug="ch", name="C.H. Robinson", url_match="example.test",
                             login=LoginSettings(page_match="login.example.test"),
                             autologin=False, find_loads_url="")

    signin.help_sign_in(config, [tab], source, SimpleNamespace(send=lambda _t: None))

    [item] = marks.snapshot()
    assert (item["slug"], item["kind"], item["host"]) == ("ch", kind, "login.example.test")


def test_a_successful_read_clears_the_request(tmp_path, monkeypatch):
    from navisphere import runner

    marks = Attention()
    monkeypatch.setattr(runner, "ATTENTION", marks)
    marks.need("echo", "Echo", "code")
    config = SimpleNamespace(seen_store_path=tmp_path / "seen.json")

    runner._signed_in(config, SimpleNamespace(slug="echo", autologin=False))

    assert marks.snapshot() == []


def test_the_engine_has_one_shared_list():
    assert isinstance(attention.ATTENTION, Attention)


# ---------------------------------------------------------------- окно: уведомление

CODE = {"slug": "echo", "board": "Echo", "kind": "code", "since": 10.0,
        "host": "echo-prod.us.auth0.com"}


def test_a_new_request_pops_up_once_then_reminds():
    alerts = LoginAlerts(remind_seconds=600)

    first = alerts.due([CODE], now=20.0)

    assert first is not None and first.slug == "echo" and first.host == CODE["host"]
    assert "Echo" in first.title and "код" in first.title
    assert "Telegram" in first.text
    assert alerts.due([CODE], now=30.0) is None, "не всплывать каждую секунду"
    assert alerts.due([CODE], now=20.0 + 600) is not None, "висит — напомнить"


def test_after_signing_in_a_new_request_pops_up_at_once():
    alerts = LoginAlerts(remind_seconds=600)
    alerts.due([CODE], now=20.0)
    alerts.due([], now=25.0)

    again = dict(CODE, since=30.0)
    assert alerts.due([again], now=31.0) is not None


def test_several_boards_make_one_message():
    alerts = LoginAlerts()
    captcha = {"slug": "uber", "board": "Uber Freight", "kind": "captcha", "since": 11.0}

    alert = alerts.due([CODE, captcha], now=20.0)

    assert "Echo" in alert.title and "Uber" in alert.title
    assert "капча" in alert.text and alert.slug == "echo"
    assert len(alert.title) <= login_alerts.TITLE_LIMIT


def test_the_top_bar_says_what_is_needed():
    line = headline({"attention": [CODE, {"slug": "ch", "board": "C.H. Robinson",
                                          "kind": "login", "since": 12.0}]})

    assert line == {"text": "Нужен код: Echo · ещё C.H. Robinson", "slug": "echo"}
    assert headline({}) is None
    assert headline({"attention": [{"slug": "x", "kind": "weird"}]}) is None


def test_the_status_line_turns_red_and_points_at_the_board():
    from navisphere.app import status_line
    from navisphere.app.supervisor import RUNNING, EngineState

    line = status_line.describe(EngineState(RUNNING),
                                {"at": 1000.0, "attention": [CODE], "by_source": {"Echo": 0}},
                                now=1001.0)

    assert line == {"level": "bad", "text": "Нужен код: Echo", "slug": "echo"}


def test_the_top_bar_opens_the_sign_in_tab_on_click():
    from navisphere.app import shell_ui

    assert "post('attention', {slug})" in shell_ui.PAGE
