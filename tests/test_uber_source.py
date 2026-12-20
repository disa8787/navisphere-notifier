"""Uber как источник, читаемый запросом из своей же вкладки."""

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.errors import NotifierError, SignInNeeded
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

OFFER = json.loads((Path(__file__).parent / "fixtures" / "uber_offer.json")
                   .read_text(encoding="utf-8"))
URL = ("https://www.uber.com/freight/carriers/fleet/search-loads?dropoffCity=Mundelein"
       "&dropoffCoord=42.27%2C-87.99646&dropoffLocation=Mundelein%2C+IL%2C+United+States"
       "&dropoffRadius=300&pickupCity=Dallas&pickupCoord=32.77823%2C-96.7951"
       "&pickupLocation=Dallas%2C+TX%2C+United+States&pickupRadius=150&trailerType=VAN")


class UberTab:
    """Вкладка Uber: отвечает на запросы страницы."""

    url = "https://www.uber.com/freight/carriers/fleet/search-loads?x=1"

    def __init__(self):
        self.asked = []

    def evaluate(self, _script, args):
        url, _body, _csrf, _timeout = args
        return self._one(url)

    def evaluate_handle(self, _script, args):         # все направления одним заходом
        requests, _csrf, _timeout, _width = args
        answers = [[index, *self._one(url)] for index, (url, _body) in enumerate(requests)]
        return SimpleNamespace(evaluate=lambda _script, _arg=None: answers, dispose=lambda: None)

    def _one(self, url):
        self.asked.append(url.split("/api/")[1].split("?")[0])
        if "getCarrierInfo" in url:
            return [200, json.dumps({"status": "success",
                                     "data": {"carrierInfo": {"carrierUUID": "c-1"}}})]
        return [200, json.dumps({"status": "success", "data": {"offers": [OFFER]}})]


class Browser:
    def __init__(self, pages):
        self.pages = pages


def source():
    return SearchConfig(
        mode="graphql", find_loads_url="https://www.uber.com/freight/carriers/fleet/search-loads",
        lanes=(Lane(name="Dallas → Mundelein", url=URL),), api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url="https://www.uber.com/freight/carriers/fleet/api/",
                                kind="uber"),
        name="Uber Freight", slug="uber", url_match="uber.com/freight")


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


def test_uber_is_read_from_its_own_tab(config, monkeypatch):
    tab = UberTab()

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (Browser([tab]), [tab])

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "headers_for_site",
                        lambda *_a: pytest.fail("Uber входит куками вкладки, заголовки не нужны"))

    result = runner.poll_once(config, Sites(sources=(source(),)), object(), dry_run=True)

    assert result.total == 1
    assert tab.asked == ["getCarrierInfo", "getSearchOnDemandOffersPage"]


class NewTab(UberTab):
    def __init__(self):
        super().__init__()
        self.url = "about:blank"
        self.closed = False

    def goto(self, url, **_kwargs):
        self.url = url

    def close(self):
        self.closed = True


class EmptyBrowser:
    """Вкладок Uber нет (или Chrome их усыпил) — бот открывает свою."""

    def __init__(self):
        self.pages = []
        self.opened = []

    def new_page(self):
        tab = NewTab()
        self.opened.append(tab)
        return tab


def test_without_a_live_tab_a_temporary_one_is_used(config, monkeypatch):
    browser = EmptyBrowser()

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (browser, [])

    monkeypatch.setattr(runner, "open_session", fake_session)

    result = runner.poll_once(config, Sites(sources=(source(),)), object(), dry_run=True)

    assert result.total == 1
    assert len(browser.opened) == 1 and browser.opened[0].closed, "за собой закрываем"


class TabSentToLogin(NewTab):
    def goto(self, _url, **_kwargs):
        self.url = "https://auth.uber.com/v2/?next_url=https%3A%2F%2Fwww.uber.com%2Ffreight"


class SignedOutBrowser(EmptyBrowser):
    def new_page(self):
        tab = TabSentToLogin()
        self.opened.append(tab)
        return tab


def test_a_signed_out_uber_does_not_flash_a_tab_every_cycle(config, monkeypatch):
    """Было: каждый цикл по две вкладки, которые тут же уводило на страницу входа."""
    browser = SignedOutBrowser()

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (browser, [])

    monkeypatch.setattr(runner, "open_session", fake_session)
    notifier = SimpleNamespace(send=lambda _text: None)

    for _cycle in range(3):
        try:
            runner.poll_once(config, Sites(sources=(source(),)), notifier)
        except NotifierError:
            pass        # единственная биржа не прочитана — цикл считается проваленным

    assert len(browser.opened) == 1, "дальше ждём человека: вкладка откроется не раньше чем через минуту"


def test_a_site_waiting_for_a_person_is_not_asked_twice(monkeypatch):
    calls, forgotten = [], []

    def ask(*_args, **_kwargs):
        calls.append(1)
        raise SignInNeeded("войдите")

    monkeypatch.setattr(runner, "_ask_the_site", ask)
    monkeypatch.setattr(runner, "login_expired", forgotten.append)

    with pytest.raises(SignInNeeded):
        runner._read_through_api(None, None, source(), None)

    assert calls == [1], "свежего входа взять неоткуда"
    assert forgotten == [], "иначе сбросилась бы минутная пауза"
