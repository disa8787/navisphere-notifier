"""Вход для запросов к сайту: откуда бот берёт токен.

Chrome умеет усыплять фоновые вкладки — Playwright такую вкладку видит без
адреса и работать с ней не может. Поэтому бот не зависит от вкладок: если живой
вкладки сайта нет, он открывает свою на пару секунд и закрывает.
"""

import pytest

from navisphere import embedded, headers
from navisphere.errors import FetchError, SessionExpired, SignInNeeded
from navisphere.headers import (LOGIN_RETRY_SECONDS, forget_headers, headers_for_site, side_headers,
                                site_page)
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      LoginSettings, SearchConfig)


class FakeLocator:
    def __init__(self, page, found=True):
        self.page = page
        self.found = found

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self.found else 0

    def click(self, **_kwargs):
        self.page.fire()


class FakeRequest:
    def __init__(self, url, headers):
        self.url = url
        self._headers = headers

    def all_headers(self):
        return dict(self._headers)


class FakePage:
    def __init__(self, url="", headers=None, goes_to="https://site.test/board"):
        self.url = url
        self.goes_to = goes_to
        self.context = None      # закрытая вкладка исчезает из списка страниц
        self.closed = False
        self.visited = []
        self.listeners = []
        self.headers = headers if headers is not None else {
            "authorization": "Bearer live", "okta-auth": "ok", "cookie": "secret"}

    def on(self, event, handler):
        if event == "request":
            self.listeners.append(handler)

    def remove_listener(self, event, handler):
        if handler in self.listeners:
            self.listeners.remove(handler)

    def locator(self, _selector):
        return FakeLocator(self)

    def goto(self, url, **_kwargs):
        self.visited.append(url)
        self.url = self.goes_to
        self.fire()

    def reload(self, **_kwargs):
        self.fire()

    def wait_for_timeout(self, _ms):
        return None

    def close(self):
        self.closed = True
        if self.context is not None and self in self.context.pages:
            self.context.pages.remove(self)

    def fire(self):
        for handler in list(self.listeners):
            handler(FakeRequest("https://site.test/graphql", self.headers))


class FakeContext:
    def __init__(self, pages=(), new_page=None):
        self.pages = list(pages)
        self._new_page = new_page
        self.opened = 0

    def new_page(self):
        self.opened += 1
        page = self._new_page or FakePage()
        page.context = self
        self.pages.append(page)
        return page


def source(**extra):
    base = dict(
        mode="graphql", find_loads_url="https://site.test/board",
        lanes=(Lane(name="Лейн", saved_search="X"),),
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url="https://site.test/graphql", refresh_button="#refresh"),
        name="Arrive", slug="arrive", url_match="site.test",
    )
    base.update(extra)
    return SearchConfig(**base)


@pytest.fixture(autouse=True)
def clean_cache():
    forget_headers()
    yield
    forget_headers()


def test_a_live_tab_is_used_as_is():
    live = FakePage(url="https://site.test/board")
    context = FakeContext(pages=[live])

    headers = headers_for_site(context, source())

    assert headers["authorization"] == "Bearer live"
    assert context.opened == 0, "своя вкладка не нужна, когда есть живая"
    assert live.closed is False, "чужую вкладку не закрываем"


def test_a_sleeping_tab_is_skipped_and_our_own_is_opened():
    """Усыплённая вкладка приходит без адреса — работать с ней нельзя."""
    sleeping = FakePage(url="")
    context = FakeContext(pages=[sleeping])

    headers = headers_for_site(context, source())

    assert headers["authorization"] == "Bearer live"
    assert context.opened == 1
    assert context.pages == [sleeping], "своя вкладка закрылась и ушла из списка"
    assert sleeping.closed is False, "чужую вкладку не трогаем"


def test_without_any_tab_the_bot_opens_one():
    context = FakeContext(pages=[])

    headers = headers_for_site(context, source())

    assert headers["authorization"] == "Bearer live"
    assert context.opened == 1


def test_the_token_is_reused_for_a_while():
    context = FakeContext(pages=[])

    first = headers_for_site(context, source())
    second = headers_for_site(context, source())

    assert first == second
    assert context.opened == 1, "второй раз вкладку открывать незачем"


def test_forgetting_makes_the_bot_ask_again():
    context = FakeContext(pages=[])

    headers_for_site(context, source())
    forget_headers("arrive")
    headers_for_site(context, source())

    assert context.opened == 2


def test_each_site_has_its_own_token():
    context = FakeContext(pages=[])

    headers_for_site(context, source())
    headers_for_site(context, source(slug="emerge", name="Emerge"))

    assert context.opened == 2


def test_no_token_means_the_session_died():
    context = FakeContext(pages=[], new_page=FakePage(headers={"user-agent": "Chrome"}))

    own = context._new_page

    with pytest.raises(SessionExpired, match="войд"):
        headers_for_site(context, source())

    assert own.closed is True, "вкладку убираем и когда не вышло"


def test_an_open_login_page_means_sign_in_without_extra_tabs():
    """Сайт уже на странице входа: своя вкладка попала бы туда же — не мелькаем."""
    from navisphere.search_config import LoginSettings

    login = FakePage(url="https://site-auth.test/u/login?state=x")
    context = FakeContext(pages=[login])

    with pytest.raises(SessionExpired, match="войд"):
        headers_for_site(context, source(login=LoginSettings(page_match="site-auth.test")))

    assert context.opened == 0


def test_sleeping_tabs_are_reported_once(caplog):
    """Про усыплённые вкладки надо сказать: иначе непонятно, куда делись грузы."""
    from navisphere.runner import warn_about_sleeping_tabs

    pages = [FakePage(url="https://site.test/board"), FakePage(url=""), FakePage(url="")]

    with caplog.at_level("WARNING"):
        warn_about_sleeping_tabs(pages)

    messages = [record.getMessage() for record in caplog.records]
    assert any("2" in text and "усыпил" in text for text in messages)


def test_no_warning_when_everything_is_awake(caplog):
    with caplog.at_level("WARNING"):
        from navisphere.runner import warn_about_sleeping_tabs

        warn_about_sleeping_tabs([FakePage(url="https://site.test/board")])

    assert caplog.records == []


class LoginShownPage(FakePage):
    """Вкладка с адресом биржи, а на деле — страница входа (адрес у Playwright старый)."""

    def __init__(self):
        super().__init__(url="https://site.test/board", headers={"user-agent": "Chrome"})
        self.reloads = 0

    def evaluate(self, _script):
        return "https://site-auth.test/oauth2/v1/authorize?client_id=x"

    def reload(self, **_kwargs):
        self.reloads += 1
        self.fire()


def test_a_tab_showing_the_login_page_is_not_reloaded():
    """Перезагрузка стёрла бы то, что человек вводит на странице входа."""
    from navisphere.search_config import LoginSettings

    page = LoginShownPage()
    context = FakeContext(pages=[page])

    with pytest.raises(SessionExpired, match="войд"):
        headers_for_site(context, source(login=LoginSettings(page_match="site-auth.test")))

    assert page.reloads == 0 and context.opened == 0


def test_after_a_refusal_the_bot_waits_a_minute_before_trying_again(monkeypatch):
    import navisphere.headers as headers

    page = FakePage(url="https://site.test/board", headers={"user-agent": "Chrome"})
    reloads = []
    page.reload = lambda **_k: reloads.append(1) or page.fire()
    page.locator = lambda _s: FakeLocator(page, found=False)
    context = FakeContext(pages=[page])

    with pytest.raises(SessionExpired):
        headers_for_site(context, source())
    with pytest.raises(SessionExpired, match="раз в минуту"):
        headers_for_site(context, source())
    assert len(reloads) == 1, "второй раз вкладку не трогали"

    # Пришёл код из чата — бот забывает отказ и пробует сразу.
    forget_headers("arrive")
    page.headers = {"authorization": "Bearer live"}
    assert headers_for_site(context, source())["authorization"] == "Bearer live"

    # И через минуту тоже пробует сам.
    forget_headers()
    page.headers = {"user-agent": "Chrome"}
    with pytest.raises(SessionExpired):
        headers_for_site(context, source())
    monkeypatch.setattr(headers.time, "time", lambda: 10**10)
    page.headers = {"authorization": "Bearer again"}
    assert headers_for_site(context, source())["authorization"] == "Bearer again"


# ------------------------------------------------- биржа без входа: вкладки зря не открываем

LOGIN_PAGE = "https://site-auth.test/u/login?state=x"


def _read_through(context, src, problem=None):
    with site_page(context, src) as page:
        if problem is not None:
            raise problem
        return page


def test_site_page_opens_nothing_while_the_login_page_is_open():
    context = FakeContext(pages=[FakePage(url=LOGIN_PAGE)])

    with pytest.raises(SignInNeeded, match="войд"):
        _read_through(context, source(login=LoginSettings(page_match="site-auth.test")))

    assert context.opened == 0, "своя вкладка попала бы туда же и только мелькала"


def test_a_refused_own_tab_is_not_reopened_for_a_minute(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(headers.time, "time", lambda: clock[0])
    context = FakeContext(pages=[])
    refusal = SessionExpired("вкладка на странице входа")

    with pytest.raises(SignInNeeded):
        _read_through(context, source(), refusal)
    assert context.opened == 1 and context.pages == [], "свою вкладку закрываем и при отказе"

    clock[0] += LOGIN_RETRY_SECONDS - 1
    with pytest.raises(SignInNeeded):
        _read_through(context, source(), refusal)
    assert context.opened == 1, "минуту вкладку не открываем"

    clock[0] += 2
    with pytest.raises(SignInNeeded):
        _read_through(context, source(), refusal)
    assert context.opened == 2


def test_signing_in_is_noticed_at_once():
    """Человек вошёл, вкладка снова на сайте: минутная пауза чтение не держит."""
    context = FakeContext(pages=[])
    with pytest.raises(SignInNeeded):
        _read_through(context, source(), SessionExpired("не пускает"))
    live = FakePage(url="https://site.test/board")
    context.pages.append(live)

    assert _read_through(context, source()) is live


def test_a_refusal_on_a_live_tab_stays_a_stale_login():
    """Живая вкладка: токен мог протухнуть, такой отказ можно повторить со свежим входом."""
    context = FakeContext(pages=[FakePage(url="https://site.test/board")])

    with pytest.raises(SessionExpired) as caught:
        _read_through(context, source(), SessionExpired("HTTP 403"))

    assert not isinstance(caught.value, SignInNeeded)


def test_no_token_is_asked_again_only_after_a_minute():
    context = FakeContext(pages=[], new_page=FakePage(headers={"user-agent": "Chrome"}))

    for _attempt in range(3):
        with pytest.raises(SignInNeeded):
            headers_for_site(context, source())

    assert context.opened == 1


# ------------------------------------------------- программа: вкладки открывает только окно


@pytest.fixture
def in_the_program(monkeypatch):
    monkeypatch.setenv(embedded.BRIDGE_ENV, "http://127.0.0.1:9")


def test_in_the_program_site_page_opens_no_tab(in_the_program):
    """Вкладка, открытая через порт, всплывает у WebView2 отдельным окном."""
    context = FakeContext(pages=[])

    with pytest.raises(FetchError, match="вкладк"):
        _read_through(context, source())

    assert context.opened == 0


def test_in_the_program_headers_open_no_tab(in_the_program):
    context = FakeContext(pages=[])

    with pytest.raises(FetchError, match="вкладк"):
        headers_for_site(context, source())

    assert context.opened == 0


def test_in_the_program_side_headers_open_no_tab(in_the_program):
    context = FakeContext(pages=[])
    src = source(graphql=GraphQLSettings(url="https://site.test/graphql",
                                         capture_also=("/prices",)))

    with pytest.raises(FetchError, match="вкладк"):
        side_headers(context, src)

    assert context.opened == 0


def test_in_the_program_a_late_tab_is_read_without_a_pause(in_the_program):
    """Вкладка биржи ещё открывалась: как только она на сайте, сразу читаем."""
    context = FakeContext(pages=[])
    with pytest.raises(FetchError):
        headers_for_site(context, source())

    context.pages.append(FakePage(url="https://site.test/board"))

    assert headers_for_site(context, source())["authorization"] == "Bearer live"


def test_in_the_program_a_login_tab_still_asks_to_sign_in(in_the_program):
    context = FakeContext(pages=[FakePage(url=LOGIN_PAGE)])
    src = source(login=LoginSettings(page_match="site-auth.test"))

    with pytest.raises(SignInNeeded, match="войд"):
        _read_through(context, src)
    forget_headers()
    with pytest.raises(SignInNeeded, match="войд"):
        headers_for_site(context, src)

    assert context.opened == 0

class PasswordFormPage(FakePage):
    """Страница входа на адресе самой биржи: узнать её можно только по полю пароля."""

    def __init__(self):
        super().__init__(url="https://site.test/login", headers={"user-agent": "Chrome"})
        self.reloads = 0

    def evaluate(self, script):
        return True if "password" in script else self.url

    def reload(self, **_kwargs):
        self.reloads += 1


def test_a_password_form_on_the_boards_address_is_not_reloaded():
    """Раз в минуту бот перезагружал такую вкладку и стирал набранный пароль."""
    page = PasswordFormPage()
    context = FakeContext(pages=[page])

    with pytest.raises(SignInNeeded, match="войд"):
        headers_for_site(context, source())

    assert page.reloads == 0 and context.opened == 0

def test_requests_go_through_the_board_tab_not_a_search_tab():
    """30.11: Uber слал запросы из вкладки направления — окно её усыпило посреди запроса
    («Target page… has been closed»). Вкладки направлений теперь ещё и освежаются в фоне.
    Запросы — через вкладку биржи: у неё адрес без фильтров направления."""
    lane = FakePage(url="https://site.test/board?origin=Dallas&destination=Mundelein&radius=150")
    board = FakePage(url="https://site.test/board")
    context = FakeContext(pages=[lane, board])

    assert _read_through(context, source()) is board


def test_a_tab_on_the_login_page_is_not_used_while_a_signed_in_one_exists():
    """2.12 CH: после автовхода вкладка направления осталась на /login (короче всех адресов) —
    движок брал её и 5 минут считал, что CH «ждёт входа»."""
    stuck = FakePage(url="https://site.test/login")
    lane = FakePage(url="https://site.test/board?origin=Dallas&destination=Mundelein")
    context = FakeContext(pages=[stuck, lane])

    assert headers._live_tab(context, source()) is lane
