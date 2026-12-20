"""Вход с помощью человека, не останавливая опрос остальных бирж."""

import pytest

from navisphere import signin
from navisphere.config import Config
from navisphere.search_config import ApiSettings, DomSettings, Lane, LoginSettings, SearchConfig
from navisphere.signin import CODE_TTL_SECONDS, CodeDesk

NOW = 1_800_000_000.0


# ---------------------------------------------------------------- стол кодов

def test_a_code_goes_to_the_site_that_asked():
    desk = CodeDesk()
    desk.expect("arrive", "Arrive", now=NOW)

    waiting = desk.offer("код 123 456", now=NOW + 30)

    assert waiting.site == "Arrive"
    assert desk.ready(now=NOW + 31)
    assert desk.take("arrive", now=NOW + 31) == "123456"
    assert desk.take("arrive", now=NOW + 32) == "", "код вводится один раз"


def test_the_oldest_question_gets_the_code_first():
    desk = CodeDesk()
    desk.expect("ch", "CH", now=NOW)
    desk.expect("arrive", "Arrive", now=NOW + 10)

    assert desk.offer("111111", now=NOW + 20).slug == "ch"
    assert desk.offer("222222", now=NOW + 21).slug == "arrive"


def test_a_message_without_a_code_is_not_taken():
    desk = CodeDesk()
    desk.expect("arrive", "Arrive", now=NOW)

    assert desk.offer("спасибо", now=NOW + 5) is None
    assert desk.is_waiting("arrive", now=NOW + 5)


def test_a_question_expires():
    desk = CodeDesk()
    desk.expect("arrive", "Arrive", now=NOW)

    assert not desk.is_waiting("arrive", now=NOW + CODE_TTL_SECONDS + 1)
    assert desk.offer("123456", now=NOW + CODE_TTL_SECONDS + 1) is None


def test_nothing_waiting_means_nothing_taken():
    assert CodeDesk().offer("123456", now=NOW) is None


# --------------------------------------------------------- просьба о помощи

class Tab:
    def __init__(self, url="https://arrivelogisticsapp.okta.com/signin", visible=("#code",)):
        self.url = url
        self.visible = set(visible)
        self.filled = []
        self.clicked = []

    def locator(self, selector):
        return Locator(self, selector)

    def wait_for_timeout(self, _ms):
        pass


class Locator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    def filter(self, **_kwargs):
        return self

    def count(self):
        return 1 if self.selector in self.page.visible else 0

    def fill(self, value, **_kwargs):
        self.page.filled.append(value)

    def click(self, **_kwargs):
        self.page.clicked.append(self.selector)

    def press(self, _key, **_kwargs):
        pass


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)

    def updates_since(self, *_args, **_kwargs):
        pytest.fail("ответа здесь не ждём — опрос идёт дальше")


def source(**login):
    settings = {"code_field": "#code", "submit": "#next", "send_code": "#send",
                "page_match": "arrivelogisticsapp.okta.com", **login}
    return SearchConfig(mode="graphql", find_loads_url="https://carrier.arrivelogistics.com/x",
                        lanes=(Lane(name="л"),), api=ApiSettings(), dom=DomSettings(),
                        name="Arrive", slug="arrive", url_match="arrivelogistics.com",
                        login=LoginSettings(**settings))


@pytest.fixture
def config(tmp_path, telegram_env):
    return Config.load(tmp_path)


@pytest.fixture(autouse=True)
def fresh_desk():
    signin.forget()
    yield
    signin.forget()


def test_the_code_is_requested_without_waiting(config):
    tab = Tab(visible=("#code", "#send"))
    notifier = Notifier()

    signin.help_sign_in(config, [tab], source(), notifier)

    assert "#send" in tab.clicked, "сайт сам высылает код человеку"
    assert any("код" in text for text in notifier.sent)
    assert signin.DESK.is_waiting("arrive")


def test_while_waiting_the_bot_does_not_ask_again(config):
    tab = Tab()
    notifier = Notifier()

    signin.help_sign_in(config, [tab], source(), notifier)
    signin.help_sign_in(config, [tab], source(), notifier)

    assert len(notifier.sent) == 1


def test_a_captcha_is_left_to_the_person(config):
    tab = Tab(visible=("#code", "#captcha"))
    notifier = Notifier()

    signin.help_sign_in(config, [tab], source(captcha="#captcha"), notifier)

    assert any("капча" in text.lower() for text in notifier.sent)
    assert not signin.DESK.is_waiting("arrive")


def test_without_a_tab_a_lasting_one_is_opened(config, monkeypatch):
    """Вкладку Playwright закрыл бы конец цикла — открываем силами браузера."""
    opened = []
    monkeypatch.setattr(signin, "open_tab", lambda _port, url: opened.append(url) or True)
    notifier = Notifier()

    signin.help_sign_in(config, [], source(), notifier)
    signin.help_sign_in(config, [], source(), notifier)

    assert opened == ["https://carrier.arrivelogistics.com/x"], "одну, а не каждый цикл"


def test_the_code_from_the_chat_is_typed_in_on_the_next_cycle(config):
    tab = Tab()
    notifier = Notifier()
    signin.help_sign_in(config, [tab], source(), notifier)
    signin.DESK.offer("123456")

    entered = signin.enter_waiting_code([tab], source(), notifier)

    assert entered
    assert tab.filled == ["123456"]
    assert any("ввёл" in text for text in notifier.sent)


def test_no_code_no_typing(config):
    tab = Tab()

    assert not signin.enter_waiting_code([tab], source(), Notifier())
    assert tab.filled == []


def test_a_code_without_its_tab_is_reported(config):
    signin.DESK.expect("arrive", "Arrive")
    signin.DESK.offer("123456")
    notifier = Notifier()

    assert not signin.enter_waiting_code([], source(), notifier)
    assert any("вкладк" in text for text in notifier.sent)


# --------------------------------------------------------- какая вкладка — вкладка входа

def ch_source():
    return SearchConfig(mode="graphql", find_loads_url="https://www.navispherecarrier.com/find-loads",
                        lanes=(Lane(name="л"),), api=ApiSettings(), dom=DomSettings(),
                        name="CH Robinson", slug="ch", url_match="navispherecarrier.com",
                        login=LoginSettings(code_field="#code"))


def test_the_tab_showing_the_login_form_is_the_sign_in_tab():
    """2.12 CH: 7 вкладок, бот брал первую (поиск грузов) — «Войти» не нажимался."""
    from navisphere.autologin import PASSWORD

    lane = Tab(url="https://www.navispherecarrier.com/find-loads/single?lane=1", visible=())
    login = Tab(url="https://www.navispherecarrier.com/login", visible=(PASSWORD,))

    assert signin.sign_in_tab([lane, login], ch_source()) is login


def test_without_a_form_the_login_address_then_the_main_tab_is_taken():
    lane = Tab(url="https://www.navispherecarrier.com/find-loads/single?lane=1", visible=())
    main = Tab(url="https://www.navispherecarrier.com/find-loads", visible=())
    login = Tab(url="https://www.navispherecarrier.com/login?redirect=x", visible=())
    other = Tab(url="https://example.test/", visible=())

    assert signin.sign_in_tab([lane, login, main], ch_source()) is login
    assert signin.sign_in_tab([lane, main, other], ch_source()) is main
    assert signin.sign_in_tab([other], ch_source()) is None
