"""Пока вкладка Echo идёт за свежим входом, Uber читается, а сама Echo — со старым входом."""

import base64
import json
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from navisphere import headers as logins
from navisphere import login_ahead, runner
from navisphere.config import Config
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane, SearchConfig,
                                      Sites)
from tests.test_uber_source import UberTab
from tests.test_uber_source import source as uber

API, PRICES = "echodrive-api.echo.com", "echodrive-web.echo.com/v"


def token(left, mark):
    body = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + left, "n": mark}).encode())
    return f"Bearer head.{body.decode().rstrip('=')}.sign"


class EchoTab:
    """Вкладка Echo: ждать её заставляют только `wait_for_timeout` и обычная перезагрузка."""

    url = "https://echodrive.echo.com/carrier/163998/availableLoads"

    def __init__(self):
        self.listeners = []
        self.login = token(30, "old")
        self.nudged = 0
        self.waited = 0

    def on(self, _event, handler):
        self.listeners.append(handler)

    def remove_listener(self, _event, handler):
        self.listeners.remove(handler)

    def evaluate(self, script, _arg=None):
        if script == login_ahead.NUDGE_JS:
            self.nudged += 1
        return False if script == logins.SHOWS_PASSWORD_JS else self.url

    def locator(self, _selector):
        return SimpleNamespace(first=SimpleNamespace(count=lambda: 0))

    def reload(self, **_kwargs):
        return None

    def wait_for_timeout(self, _ms):
        self.waited += 1
        self.page_loaded()

    def page_loaded(self):
        for url in (API + "/load/1", PRICES + "1/carriers"):
            for handler in list(self.listeners):
                handler(SimpleNamespace(url="https://" + url,
                                        all_headers=lambda: {"authorization": self.login}))


def echo():
    return SearchConfig(
        mode="graphql", find_loads_url=EchoTab.url,
        lanes=(Lane(name="Dallas → Chicago", lane_filter={
            "origin": {"city": "Dallas", "state": "TX"},
            "destination": {"city": "Chicago", "state": "IL"}}),),
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url="https://echodrive-api.echo.com/search", kind="echo", capture=API,
                                capture_also=(PRICES,)),
        name="Echo", slug="echo", url_match="echodrive.echo.com")


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


def test_uber_is_read_while_the_echo_tab_fetches_a_fresh_login(config, monkeypatch):
    uber_tab, echo_tab, used = UberTab(), EchoTab(), []
    context = SimpleNamespace(pages=[uber_tab, echo_tab])

    @contextmanager
    def session(_config, **_kwargs):
        yield context, list(context.pages)

    def post(_url, headers, _body, **_kwargs):
        used.append(headers["authorization"])
        return {"status": {"code": 200}, "data": {"items": []}}

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "post_json", post)
    sites = Sites(sources=(uber(), echo()))

    def cycle():
        return runner.poll_once(config, sites, SimpleNamespace(send=lambda *_a, **_k: None))

    cycle()
    old, waited = echo_tab.login, echo_tab.waited
    assert used == [old] and waited == 1, "первый вход бот ждёт, как раньше"

    asked = len(uber_tab.asked)
    cycle()
    cycle()
    assert echo_tab.nudged == 1 and echo_tab.waited == waited, "вкладку попросили и пошли дальше"
    assert len(uber_tab.asked) == asked + 2, "Uber тем временем прочитан дважды"
    assert used == [old] * 3, "Echo читается с прежним входом"

    echo_tab.login = token(600, "new")
    echo_tab.page_loaded()
    cycle()
    assert used[-1] == echo_tab.login and echo_tab.waited == waited
    assert not login_ahead.renewing("echo")
