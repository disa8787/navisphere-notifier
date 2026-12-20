"""Проверяем распознавание MFA/капчи — то, что бот обязан НЕ обходить."""

import pytest

from navisphere.errors import SessionExpired
from navisphere.session import detect_manual_challenge, ensure_session, is_logged_in


class FakeLocator:
    def __init__(self, visible, text=""):
        self._visible = visible
        self._text = text

    @property
    def first(self):
        return self

    def is_visible(self, timeout=None):
        return self._visible

    def count(self):
        return 1 if self._visible else 0

    def inner_text(self, timeout=None):
        return self._text


class FakePage:
    def __init__(self, url, visible_selectors=()):
        self.url = url
        self.visible = set(visible_selectors)

    def locator(self, selector):
        return FakeLocator(selector in self.visible)


def test_mfa_url_is_detected():
    page = FakePage("https://carrier.okta.com/signin/verify/okta/push")
    assert detect_manual_challenge(page) is not None


def test_captcha_selector_is_detected():
    page = FakePage("https://www.navispherecarrier.com/login",
                    visible_selectors=['iframe[src*="recaptcha"]'])
    assert "recaptcha" in detect_manual_challenge(page)


def test_sms_code_input_is_detected():
    page = FakePage("https://www.navispherecarrier.com/x",
                    visible_selectors=['input[name="passCode"]'])
    assert detect_manual_challenge(page) is not None


def test_clean_page_has_no_challenge():
    assert detect_manual_challenge(FakePage("https://www.navispherecarrier.com/loads")) is None


@pytest.mark.parametrize("url", [
    "https://www.navispherecarrier.com/signin",
    "https://carrier.okta.com/login/login.htm",
])
def test_signin_urls_mean_not_logged_in(url):
    assert is_logged_in(FakePage(url)) is False


def test_login_form_means_not_logged_in():
    page = FakePage("https://www.navispherecarrier.com/home",
                    visible_selectors=["#okta-signin-username"])
    assert is_logged_in(page) is False


def test_app_page_means_logged_in():
    assert is_logged_in(FakePage("https://www.navispherecarrier.com/find-loads")) is True


def test_ensure_session_raises_with_relogin_hint():
    page = FakePage("https://www.navispherecarrier.com/signin")
    with pytest.raises(SessionExpired, match="Войдите в открытом окне"):
        ensure_session(page, config=None)


class FakeContext:
    def __init__(self, urls):
        self.pages = [FakePage(url) for url in urls]


def test_find_portal_page_picks_the_portal_tab():
    from navisphere.session import find_portal_page

    context = FakeContext([
        "https://mail.google.com/",
        "https://www.navispherecarrier.com/find-loads?origin=Dallas",
    ])
    assert "find-loads" in find_portal_page(context, "navispherecarrier.com").url


def test_find_portal_page_lists_open_tabs_when_portal_is_missing():
    from navisphere.session import find_portal_page

    with pytest.raises(SessionExpired, match="mail.google.com"):
        find_portal_page(FakeContext(["https://mail.google.com/"]), "navispherecarrier.com")


def test_find_portal_page_reports_an_empty_browser():
    from navisphere.session import find_portal_page

    with pytest.raises(SessionExpired, match="нет вкладок"):
        find_portal_page(FakeContext([]), "navispherecarrier.com")


def test_find_portal_pages_returns_every_results_tab():
    """Три лейна в трёх вкладках — читаться должны все три."""
    from navisphere.session import find_portal_pages

    context = FakeContext([
        "https://www.navispherecarrier.com/home",
        "https://www.navispherecarrier.com/find-loads/single?originCity=Dallas",
        "https://www.navispherecarrier.com/find-loads/single?originCity=Houston",
        "https://www.navispherecarrier.com/find-loads/single?originCity=Columbus",
    ])

    pages = find_portal_pages(context, "navispherecarrier.com", "find-loads")

    assert len(pages) == 3
    assert all("find-loads" in page.url for page in pages), "домашняя страница не нужна"


def test_find_portal_pages_falls_back_to_any_portal_tab():
    from navisphere.session import find_portal_pages

    context = FakeContext(["https://www.navispherecarrier.com/home"])
    assert len(find_portal_pages(context, "navispherecarrier.com", "find-loads")) == 1


class FakeTab:
    def __init__(self, url):
        self.url = url
        self.visited = None

    def goto(self, url, **_kwargs):
        self.visited = url
        self.url = url


class FakeBrowserContext:
    def __init__(self, urls):
        self.pages = [FakeTab(url) for url in urls]
        self.created = []

    def new_page(self):
        tab = FakeTab("about:blank")
        self.created.append(tab)
        # Настоящий контекст сразу показывает новую вкладку в pages.
        self.pages = [*self.pages, tab]
        return tab


def lane(name, url):
    from navisphere.search_config import Lane

    return Lane(name=name, url=url)


DALLAS = ("https://www.navispherecarrier.com/find-loads/single?originCity=Dallas"
          "&originStateProvinceCode=TX&destinationCity=Mundelein"
          "&destinationStateProvinceCode=IL")
BAYTOWN = ("https://www.navispherecarrier.com/find-loads/single?originCity=Baytown"
           "&originStateProvinceCode=TX&destinationCity=Mundelein"
           "&destinationStateProvinceCode=IL")


def test_missing_lane_tabs_are_opened():
    from navisphere.session import ensure_lane_tabs

    context = FakeBrowserContext([DALLAS])
    pages = ensure_lane_tabs(context, context.pages, [lane("D", DALLAS), lane("B", BAYTOWN)], 5000)

    assert len(pages) == 2
    assert len(context.created) == 1, "открыть нужно только недостающую вкладку"
    assert context.created[0].visited == BAYTOWN


def test_existing_tab_is_reused_even_with_extra_url_parameters():
    """Портал дописывает параметры в адрес — дубликаты вкладок плодить нельзя."""
    from navisphere.session import ensure_lane_tabs

    context = FakeBrowserContext([DALLAS + "&pickupStart=2026-09-14&weightMax=29999"])
    ensure_lane_tabs(context, context.pages, [lane("D", DALLAS)], 5000)

    assert context.created == []


def test_lanes_without_url_are_skipped():
    from navisphere.session import ensure_lane_tabs

    context = FakeBrowserContext([])
    ensure_lane_tabs(context, context.pages, [lane("без ссылки", "")], 5000)

    assert context.created == []


class WindowlessBrowser:
    """Chrome, у которого окно появляется не сразу (только что открыт заново)."""

    def __init__(self, appears_after):
        self.appears_after = appears_after
        self.asked = 0

    @property
    def contexts(self):
        self.asked += 1
        return ["окно"] if self.asked > self.appears_after else []


def test_a_chrome_that_just_opened_gets_time_for_its_window(monkeypatch):
    from navisphere import session

    monkeypatch.setattr(session.time, "sleep", lambda _s: None)
    monkeypatch.setattr(session, "_catch_up", lambda _browser: None)

    assert session._first_window(WindowlessBrowser(appears_after=3)) == "окно"


def test_chrome_without_windows_is_reopened_not_a_reason_to_stop(monkeypatch):
    """Раньше это было «нужен ручной вход» — и бот выключался до утра."""
    from navisphere import session
    from navisphere.errors import BrowserUnavailable

    monkeypatch.setattr(session.time, "sleep", lambda _s: None)
    monkeypatch.setattr(session, "_catch_up", lambda _browser: None)
    monkeypatch.setattr(session, "NO_WINDOW_WAIT_SECONDS", 0)

    with pytest.raises(BrowserUnavailable):
        session._first_window(WindowlessBrowser(appears_after=10**6))
