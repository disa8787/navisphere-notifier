"""Свежий вход заранее: пока вкладка биржи ходит за новым, остальные биржи читаются.

Замер 17.12: вход Echo живёт пять минут, и каждые пять минут чтение Uber вставало на ~10 секунд —
главный поток ждал, пока вкладка Echo перезагрузится.
"""

import base64
import json
import time
from types import SimpleNamespace

import pytest

from navisphere import headers as logins
from navisphere import login_ahead
from navisphere.headers import (cached_headers, cached_side_headers, forget_headers, headers_for_site,
                                login_expired)
from navisphere.login_ahead import (GAP_SECONDS, GIVE_UP_AFTER, LEAD_SECONDS, WAIT_SECONDS, renew_ahead,
                                    renewing)
from navisphere.search_config import ApiSettings, DomSettings, GraphQLSettings, Lane, SearchConfig

API, PRICES = "api.site.test/search", "web.site.test/v1"


class Clock:
    """Время, которое двигает тест."""

    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    ticking = Clock()
    monkeypatch.setattr(logins.time, "time", ticking)
    forget_headers()
    login_ahead.forget()
    yield ticking
    forget_headers()
    login_ahead.forget()


def token(left, clock, mark="a"):
    """Вход, который сам говорит, когда кончится (JWT с `exp`)."""
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"Bearer {part({'alg': 'x'})}.{part({'exp': int(clock.now + left), 'n': mark})}.sign"


class Tab:
    """Вкладка биржи. Перезагрузка здесь ничего не ждёт: запросы придут, когда скажет тест."""

    def __init__(self, url="https://site.test/board"):
        self.url = url
        self.listeners = []
        self.asked = []            # чем просили страницу сходить на сервер
        self.waited = 0
        self.password = False
        self.on_wait = None

    def on(self, _event, handler):
        self.listeners.append(handler)

    def remove_listener(self, _event, handler):
        self.listeners.remove(handler)

    def evaluate(self, script, arg=None):
        if script == logins.SHOWS_PASSWORD_JS:
            return self.password
        if script == login_ahead.NUDGE_JS:
            self.asked.append(arg)
            return None
        return self.url

    def reload(self, **_kwargs):
        self.asked.append("ждём перезагрузку")

    def locator(self, _selector):
        return SimpleNamespace(first=SimpleNamespace(count=lambda: 0))

    def wait_for_timeout(self, _ms):
        self.waited += 1
        if self.on_wait:
            self.on_wait()

    def request(self, url, authorization):
        sent = {"authorization": authorization, "cookie": "secret", "x-api-key": "k"}
        for handler in list(self.listeners):
            handler(SimpleNamespace(url="https://" + url, all_headers=lambda: dict(sent)))


def board(**extra):
    base = dict(mode="graphql", find_loads_url="https://site.test/board",
                lanes=(Lane(name="Лейн", saved_search="X"),), api=ApiSettings(), dom=DomSettings(),
                graphql=GraphQLSettings(url="https://api.site.test/search", kind="echo", capture=API,
                                        capture_also=(PRICES,)),
                name="Echo", slug="echo", url_match="site.test/board")
    base.update(extra)
    return SearchConfig(**base)


def signed_in(tab, source, authorization):
    """Первый вход — как при запуске бота: вкладка перезагружается, бот ждёт."""
    def page_loads():
        tab.request(API, authorization)
        tab.request(PRICES, authorization)

    tab.on_wait = page_loads
    found = headers_for_site(SimpleNamespace(pages=[tab]), source)
    tab.on_wait = None
    tab.asked.clear()
    tab.waited = 0
    return found


def test_a_login_about_to_end_is_renewed_without_waiting(clock):
    tab, source = Tab(), board()
    context = SimpleNamespace(pages=[tab])
    old, new = token(300, clock, "old"), token(600, clock, "new")
    signed_in(tab, source, old)

    clock.now += 300 - LEAD_SECONDS - 5
    renew_ahead(context, [source])
    assert tab.asked == [], "до конца ещё далеко — вкладку не трогаем"

    clock.now += 10
    renew_ahead(context, [source])
    assert len(tab.asked) == 1 and tab.waited == 0, "вкладку попросили и пошли дальше, не дожидаясь"
    assert renewing("echo")
    assert cached_headers(source)["authorization"] == old, "пока новый в пути — читаем со старым"

    tab.request(API, new)
    renew_ahead(context, [source])
    assert cached_headers(source)["authorization"] == old, "сервер цен ещё не ответил — ждём оба"
    tab.request(PRICES, new)
    renew_ahead(context, [source])

    assert cached_headers(source)["authorization"] == new
    assert cached_side_headers(source)[PRICES]["authorization"] == new
    assert "cookie" not in cached_headers(source), "куки не берём и здесь"
    assert tab.listeners == [] and tab.waited == 0 and len(tab.asked) == 1
    assert not renewing("echo")


def test_without_an_end_date_the_bot_learns_how_long_a_login_lives(clock):
    """Вход не говорит, когда кончится: один раз кончился сам — дальше обновляем раньше."""
    tab, source = Tab(), board()
    context = SimpleNamespace(pages=[tab])
    signed_in(tab, source, "Bearer opaque-1")
    clock.now += 308
    renew_ahead(context, [source])
    assert tab.asked == [], "пока не знаем, сколько живёт вход, — не перезагружаем зря"

    login_expired("echo")                       # сервер ответил «не пущу»
    assert cached_headers(source) is None
    signed_in(tab, source, "Bearer opaque-2")

    clock.now += 308 - LEAD_SECONDS - 5
    renew_ahead(context, [source])
    assert tab.asked == []
    clock.now += 10
    renew_ahead(context, [source])
    assert len(tab.asked) == 1


def test_a_login_killed_at_once_teaches_nothing(clock):
    """Сайт выгнал через 20 секунд — это не «срок входа», перезагружать вкладку без конца нельзя."""
    tab, source = Tab(), board()
    signed_in(tab, source, "Bearer opaque-1")
    clock.now += 20
    login_expired("echo")
    signed_in(tab, source, "Bearer opaque-2")

    for _ in range(50):
        clock.now += 10
        renew_ahead(SimpleNamespace(pages=[tab]), [source])
    assert tab.asked == []


def test_a_long_login_is_renewed_by_its_age(clock):
    """Вход на сутки всё равно снимаем заново раз в 20 минут — но теперь тоже заранее."""
    tab, source = Tab(), board()
    signed_in(tab, source, token(86_400, clock))

    clock.now += logins.TOKEN_TTL_SECONDS - LEAD_SECONDS + 1
    assert cached_headers(source) is not None
    renew_ahead(SimpleNamespace(pages=[tab]), [source])

    assert len(tab.asked) == 1


def test_a_silent_page_leaves_the_old_login_and_is_asked_again_later(clock):
    tab, source = Tab(), board()
    context = SimpleNamespace(pages=[tab])
    old = token(300, clock)
    signed_in(tab, source, old)
    clock.now += 300 - LEAD_SECONDS + 1
    renew_ahead(context, [source])

    clock.now += WAIT_SECONDS + 0.1
    renew_ahead(context, [source])
    assert not renewing("echo") and tab.listeners == [], "не дождались — больше не слушаем"
    assert cached_headers(source)["authorization"] == old
    assert len(tab.asked) == 1, "и сразу снова не дёргаем"

    clock.now += GAP_SECONDS
    renew_ahead(context, [source])
    assert len(tab.asked) == 2


def test_a_wrong_computer_clock_does_not_reload_the_tab_forever(clock):
    """Часы спешат на час: каждый новый вход выглядит кончившимся."""
    tab, source = Tab(), board()
    context = SimpleNamespace(pages=[tab])
    signed_in(tab, source, token(-3300, clock))

    for _ in range(200):
        clock.now += 5
        before = len(tab.asked)
        renew_ahead(context, [source])
        if len(tab.asked) > before:
            fresh = token(-3300, clock)
            tab.request(API, fresh)
            tab.request(PRICES, fresh)

    assert len(tab.asked) <= GIVE_UP_AFTER


def test_the_tab_is_left_alone_while_a_person_signs_in(clock):
    tab, source = Tab(), board()
    signed_in(tab, source, token(300, clock))
    clock.now += 290
    tab.password = True

    renew_ahead(SimpleNamespace(pages=[tab]), [source])

    assert tab.asked == [] and not renewing("echo"), "перезагрузка стёрла бы то, что вводит человек"


def test_without_a_live_tab_nothing_is_opened(clock):
    tab, source = Tab(), board()
    signed_in(tab, source, token(300, clock))
    clock.now += 290

    renew_ahead(SimpleNamespace(pages=[]), [source])        # new_page здесь даже нет
    assert not renewing("echo")


def test_the_second_try_reloads_the_page_when_the_button_gave_the_same_login(clock):
    """Кнопка обновления отдала тот же вход: он вот-вот кончится — нужна перезагрузка."""
    source = board(graphql=GraphQLSettings(url="https://api.site.test/search", kind="emerge", capture=API,
                                           refresh_button="#refresh"))
    tab = Tab()
    context = SimpleNamespace(pages=[tab])
    old = token(300, clock)
    signed_in(tab, source, old)
    clock.now += 300 - LEAD_SECONDS + 1

    renew_ahead(context, [source])
    tab.request(API, old)
    renew_ahead(context, [source])
    clock.now += GAP_SECONDS
    renew_ahead(context, [source])

    assert tab.asked == ["#refresh", ""]


def test_a_read_that_needs_the_login_now_joins_the_renewal(clock):
    """Вход кончился раньше срока, а за новым уже пошли: ждём его, а не перезагружаем ещё раз."""
    tab, source = Tab(), board()
    context = SimpleNamespace(pages=[tab])
    signed_in(tab, source, token(300, clock))
    clock.now += 300 - LEAD_SECONDS + 1
    renew_ahead(context, [source])
    forget_headers("echo")
    new = token(600, clock, "new")

    def page_loads():
        tab.request(API, new)
        tab.request(PRICES, new)

    tab.on_wait = page_loads
    found = headers_for_site(context, source)

    assert found["authorization"] == new
    assert len(tab.asked) == 1, "вторая перезагрузка сбила бы первую"
    assert not renewing("echo") and tab.listeners == []


def test_a_closed_tab_does_not_break_the_search(clock):
    tab, source = Tab(), board()
    signed_in(tab, source, token(300, clock))
    clock.now += 290

    def closed(*_args):
        raise RuntimeError("Target page, context or browser has been closed")

    tab.evaluate = closed
    renew_ahead(SimpleNamespace(pages=[tab]), [source])

    assert not renewing("echo") and tab.listeners == []


def test_the_login_itself_never_reaches_the_journal(clock, caplog):
    tab, source = Tab(), board()
    context = SimpleNamespace(pages=[tab])
    with caplog.at_level("DEBUG"):
        signed_in(tab, source, token(300, clock, "old"))
        clock.now += 290
        renew_ahead(context, [source])
        new = token(600, clock, "new")
        tab.request(API, new)
        tab.request(PRICES, new)
        renew_ahead(context, [source])

    assert new.split()[1] not in caplog.text and "Bearer" not in caplog.text
