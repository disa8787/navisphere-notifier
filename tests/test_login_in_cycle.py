"""Разлогин внутри цикла: бот просит код и не ждёт — остальные биржи ищутся дальше."""

from contextlib import contextmanager

import pytest

from navisphere import runner, signin
from navisphere.config import Config
from navisphere.errors import FetchError, SessionExpired
from navisphere.loads import Load
from navisphere.menu import BotCommands
from navisphere.search_config import (ApiSettings, DomSettings, Lane, LoginSettings,
                                      SearchConfig, Sites)


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, **_kwargs):
        self.messages.append(text)

    def updates_since(self, *_args, **_kwargs):
        pytest.fail("цикл опроса не должен ждать ответа в чате")


class Tab:
    def __init__(self, url="https://site.test/board"):
        self.url = url
        self.filled = []

    def goto(self, url, **_kwargs):
        self.url = url

    def reload(self, **_kwargs):
        pass

    def wait_for_timeout(self, _ms):
        pass

    def locator(self, selector):
        return Locator(self, selector)


class Locator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    @property
    def first(self):
        return self

    def count(self):
        return 1

    def fill(self, value, **_kwargs):
        self.page.filled.append(value)

    def click(self, **_kwargs):
        pass

    def press(self, _key, **_kwargs):
        pass


def source(**extra):
    base = dict(
        mode="dom", find_loads_url="https://site.test/board",
        lanes=(Lane(name="Лейн", url="https://site.test/board?originCity=Dallas"),),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Arrive", slug="arrive", url_match="site.test",
        login=LoginSettings(code_field="#code", submit="#next"),
    )
    base.update(extra)
    return SearchConfig(**base)


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


@pytest.fixture(autouse=True)
def fresh():
    runner.forget_login_questions()
    yield
    runner.forget_login_questions()


def wire(monkeypatch, tabs, reads, browser=None):
    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (browser or object(), tabs)

    calls = {"n": 0}

    def fake_read(_config, _context, _pages, search, *_args, **_kwargs):
        calls["n"] += 1
        answers = reads[search.slug] if isinstance(reads, dict) else reads
        answer = answers[min(calls["n"] - 1, len(answers) - 1)]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "ensure_lane_tabs", lambda _c, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "read_open_tabs", fake_read)
    return calls


def test_the_chat_is_asked_for_a_code_without_waiting(config, monkeypatch):
    tabs = [Tab()]
    wire(monkeypatch, tabs, [SessionExpired("вы не вошли")])
    notifier = RecordingNotifier()

    with pytest.raises(FetchError):      # источник один, читать больше нечего
        runner.poll_once(config, Sites(sources=(source(),)), notifier, dry_run=True)

    assert any("код" in text.lower() for text in notifier.messages)
    assert signin.DESK.is_waiting("arrive")


def test_the_code_from_the_chat_is_typed_in_on_the_next_cycle(config, monkeypatch):
    tabs = [Tab()]
    calls = wire(monkeypatch, tabs,
                 [SessionExpired("вы не вошли"), [Load(load_id="7", origin="Dallas, TX")]])
    notifier = RecordingNotifier()
    sites = Sites(sources=(source(),))

    with pytest.raises(FetchError):
        runner.poll_once(config, sites, notifier, dry_run=True)

    # Человек присылает код обычным сообщением — его разбирает слушатель команд.
    class Inbox:
        def updates_since(self, *_a, **_k):
            return [{"update_id": 1, "message": {"text": "123456",
                                                 "chat": {"id": "-100500"}}}]

        def send(self, text, **_k):
            notifier.messages.append(text)

    BotCommands(inbox=Inbox(), chat_id="-100500", search_path=config.search_config_path,
                status_path=config.seen_store_path.with_name("status.json")).poll()

    result = runner.poll_once(config, sites, notifier, dry_run=True)

    assert tabs[0].filled == ["123456"], "код из чата ушёл в поле"
    assert calls["n"] == 2
    assert result.total == 1 and result.failed == ()


def test_other_boards_are_read_while_one_waits_for_a_code(config, monkeypatch):
    tabs = [Tab()]
    wire(monkeypatch, tabs, {"arrive": [SessionExpired("вы не вошли")],
                             "uber": [[Load(load_id="9")]]})

    sites = Sites(sources=(source(), source(name="Uber", slug="uber", url_match="uber.test",
                                           login=LoginSettings())))
    result = runner.poll_once(config, sites, RecordingNotifier(), dry_run=True)

    assert result.total == 1 and result.failed == ("Arrive",)


def test_without_a_tab_a_lasting_sign_in_page_is_opened(config, monkeypatch):
    """Вкладку Playwright закрыл бы конец цикла — открываем силами браузера."""
    wire(monkeypatch, [], [SessionExpired("вы не вошли")])
    opened = []
    monkeypatch.setattr(signin, "open_tab", lambda _port, url: opened.append(url) or True)

    with pytest.raises(FetchError):
        runner.poll_once(config, Sites(sources=(source(),)), RecordingNotifier(),
                         dry_run=True)

    assert opened == ["https://site.test/board"]


def test_the_sign_in_page_on_another_host_is_recognised(config, monkeypatch):
    """Arrive уводит на Okta: эту вкладку бот узнаёт и просит код в ней."""
    okta = Tab(url="https://arrivelogisticsapp.okta.com/oauth2/v1/authorize?client_id=x")
    wire(monkeypatch, [okta], [SessionExpired("вы не вошли")])
    monkeypatch.setattr(signin, "open_tab",
                        lambda *_a: pytest.fail("своя вкладка входа уже есть"))
    login = LoginSettings(code_field="#code", submit="#next",
                          page_match="arrivelogisticsapp.okta.com")

    with pytest.raises(FetchError):
        runner.poll_once(config, Sites(sources=(source(login=login),)), RecordingNotifier(),
                         dry_run=True)

    assert signin.DESK.is_waiting("arrive")


def test_the_sign_in_page_is_read_from_the_config():
    login = LoginSettings.parse({"page_match": " arrivelogisticsapp.okta.com "})

    assert login.page_match == "arrivelogisticsapp.okta.com"


def test_a_code_wakes_the_loop_up(monkeypatch):
    """Код пришёл во время паузы между циклами — новый цикл начинается сразу."""
    signin.DESK.expect("arrive", "Arrive")

    class Commands:
        polls = 0

        def poll(self):
            Commands.polls += 1
            signin.DESK.offer("123456")

    monkeypatch.setattr(runner.time, "sleep", lambda _s: pytest.fail("ждать не нужно"))

    runner._wait_between_cycles(600, Commands())

    assert Commands.polls == 1
