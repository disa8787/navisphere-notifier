"""Источник, который читается через GraphQL, а не через разметку.

Вкладка нужна только затем, чтобы снять у неё заголовок входа: дальше бот
спрашивает сайт напрямую.
"""

from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.errors import SessionExpired
from navisphere.headers import capture_headers
from navisphere.loads import Load
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)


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
        self.page.clicked = True
        self.page.fire()


class FakeRequest:
    def __init__(self, url, headers):
        self.url = url
        self._headers = headers

    def all_headers(self):
        return dict(self._headers)


class FakePage:
    """Вкладка, которая при клике по кнопке шлёт запрос с заголовками."""

    def __init__(self, url="https://site.test/board", headers=None, request_url=None):
        self.url = url
        self.clicked = False
        self.reloaded = False
        self.listeners = []
        self.headers = headers if headers is not None else {
            "authorization": "Bearer live", "okta-auth": "ok",
            "cookie": "secret", "user-agent": "Chrome"}
        self.request_url = request_url or "https://site.test/graphql"

    def on(self, event, handler):
        if event == "request":
            self.listeners.append(handler)

    def remove_listener(self, event, handler):
        if handler in self.listeners:
            self.listeners.remove(handler)

    def locator(self, _selector):
        return FakeLocator(self)

    def reload(self, **_kwargs):
        self.reloaded = True
        self.fire()

    def wait_for_timeout(self, _ms):
        return None

    def fire(self):
        for handler in list(self.listeners):
            handler(FakeRequest(self.request_url, self.headers))


# ------------------------------------------------------------- снятие заголовков

def test_headers_are_taken_from_the_page_request():
    page = FakePage()

    headers = capture_headers(page, "/graphql", trigger="#refresh", wait_ms=1)

    assert headers["authorization"] == "Bearer live"
    assert headers["okta-auth"] == "ok"
    assert page.clicked, "кнопку обновления нажали, чтобы страница сходила на сервер"


def test_cookies_are_not_copied():
    """Куки подставит сам браузер; таскать их в своих запросах незачем."""
    page = FakePage()

    headers = capture_headers(page, "/graphql", trigger="#refresh", wait_ms=1)

    assert "cookie" not in headers


def test_without_a_token_it_is_a_login_problem():
    page = FakePage(headers={"user-agent": "Chrome"})

    with pytest.raises(SessionExpired, match="войд"):
        capture_headers(page, "/graphql", trigger="#refresh", wait_ms=1)


def test_reload_is_the_fallback_when_there_is_no_button():
    page = FakePage()
    page.locator = lambda _s: FakeLocator(page, found=False)

    headers = capture_headers(page, "/graphql", trigger="#refresh", wait_ms=1)

    assert page.reloaded and headers["authorization"] == "Bearer live"


# --------------------------------------------------------- источник целиком

def _source():
    return SearchConfig(
        mode="graphql",
        find_loads_url="https://site.test/board",
        lanes=(Lane(name="Dallas → Mundelein", saved_search="DAL-MUN"),),
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url="https://site.test/graphql",
                                refresh_button="#refresh", page_size=100),
        name="Arrive", slug="arrive", url_match="site.test",
    )


class FakeContext:
    """Контекст браузера: бот может открыть в нём свою вкладку."""

    def __init__(self, pages=()):
        self.pages = list(pages)
        self.opened = 0

    def new_page(self):
        self.opened += 1
        page = FakePage(url="")
        page.goto = lambda url, **_kw: (setattr(page, "url", url), page.fire())[0]
        page.close = lambda: self.pages.remove(page) if page in self.pages else None
        self.pages.append(page)
        return page


@pytest.fixture(autouse=True)
def clean_tokens():
    from navisphere.headers import forget_headers

    forget_headers()
    yield
    forget_headers()


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


def test_source_is_read_through_the_api(config, monkeypatch):
    page = FakePage(url="https://site.test/board")
    seen = {}

    context = FakeContext([page])

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (context, context.pages)

    def fake_fetch(client, lanes, **kwargs):
        seen["url"] = client.url
        seen["token"] = client.headers.get("authorization")
        seen["lanes"] = [lane.saved_search for lane in lanes]
        seen["page_size"] = kwargs.get("page_size")
        return [Load(load_id="1", origin="Dallas, TX (5 mi)")]

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "fetch_arrive_loads", fake_fetch)

    result = runner.poll_once(config, Sites(sources=(_source(),)), object(), dry_run=True)

    assert result.total == 1
    assert seen["url"] == "https://site.test/graphql"
    assert seen["token"] == "Bearer live"
    assert seen["lanes"] == ["DAL-MUN"]
    assert seen["page_size"] == 100


def test_without_any_tab_the_bot_opens_its_own(config, monkeypatch):
    """Вкладки сайта нет — бот открывает свою, а не сдаётся."""
    context = FakeContext([FakePage(url="https://other.test/x")])
    seen = {}

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (context, context.pages)

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "fetch_arrive_loads",
                        lambda client, *_a, **_k: seen.setdefault("token", client.headers)
                        and [] or [Load(load_id="1")])

    result = runner.poll_once(config, Sites(sources=(_source(),)), object(), dry_run=True)

    assert context.opened == 1, "бот сам открыл вкладку сайта"
    assert result.total == 1
    assert seen["token"]["authorization"] == "Bearer live"


def test_a_sleeping_tab_does_not_stop_the_bot(config, monkeypatch):
    """Chrome усыпил вкладку — она приходит без адреса и работать с ней нельзя."""
    context = FakeContext([FakePage(url="")])

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (context, context.pages)

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "fetch_arrive_loads", lambda *_a, **_k: [Load(load_id="1")])

    result = runner.poll_once(config, Sites(sources=(_source(),)), object(), dry_run=True)

    assert context.opened == 1, "вместо спящей вкладки бот открыл свою"
    assert result.total == 1


def test_distance_filter_still_applies(config, monkeypatch):
    context = FakeContext([FakePage(url="https://site.test/board")])
    source = _source()
    source = type(source)(**{**source.__dict__, "max_lane_miles": 100})

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (context, context.pages)

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "fetch_arrive_loads", lambda *_a, **_k: [
        Load(load_id="1", origin="Dallas, TX (5 mi)", destination="Mundelein, IL (20 mi)",
             lane="Dallas → Mundelein"),
        Load(load_id="2", origin="Dallas, TX (5 mi)", destination="Galesburg, MI (130 mi)",
             lane="Dallas → Mundelein"),
    ])

    result = runner.poll_once(config, Sites(sources=(source,)), object(), dry_run=True)

    assert result.total == 1, "дальний груз отсекается и в режиме API"


# ------------------------------------------- тот же режим, другая биржа

def test_an_emerge_source_is_read_by_its_own_reader(config, monkeypatch):
    from navisphere.search_config import GraphQLSettings

    context = FakeContext([FakePage(url="https://site.test/board")])
    seen = {}

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (context, context.pages)

    def fake_emerge(client, lanes, **kwargs):
        seen["lanes"] = [lane.name for lane in lanes]
        return [Load(load_id="Q1")]

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "fetch_emerge_loads", fake_emerge)
    monkeypatch.setattr(runner, "fetch_arrive_loads",
                        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("не та биржа")))

    source = _source()
    source = type(source)(**{**source.__dict__, "slug": "emerge", "name": "Emerge",
                             "graphql": GraphQLSettings(url="https://site.test/graphql",
                                                        kind="emerge")})

    result = runner.poll_once(config, Sites(sources=(source,)), object(), dry_run=True)

    assert result.total == 1 and seen["lanes"] == ["Dallas → Mundelein"]


def test_emerge_needs_its_organization_header():
    """Без organization-id сервер Emerge не отвечает — заголовок надо переносить."""
    from navisphere.headers import WANTED

    assert "organization-id" in WANTED
