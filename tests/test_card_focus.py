"""Карточка груза у Arrive раскрывается только на вкладке переднего плана.

В фоне строка остаётся свёрнутой (`aria-expanded=false`), панель пустая — и груз
уходил в Telegram без комодити и паллет.
"""

from navisphere.fetcher import _expand_details
from navisphere.loads import Load
from navisphere.search_config import DomSettings


class FakeLocator:
    def __init__(self, page, name):
        self.page = page
        self.name = name

    @property
    def first(self):
        return self

    def locator(self, selector):
        return FakeLocator(self.page, selector)

    def click(self, **_kwargs):
        self.page.clicks.append(self.name)


class FakeContext:
    def __init__(self, pages):
        self.pages = pages


class FakePage:
    def __init__(self, values=None, focused=False):
        self.url = "https://carrier.arrivelogistics.com/find-loads"
        self.clicks = []
        self.fronted = 0
        self.focused = focused
        self.values = list(values or [{"commodity": "Grocery Items", "pallets": "60 pallets"}])
        self.context = FakeContext([self])

    def locator(self, selector):
        return FakeLocator(self, selector)

    def bring_to_front(self):
        self.fronted += 1

    def wait_for_selector(self, *_a, **_k):
        return None

    def wait_for_timeout(self, *_a, **_k):
        return None

    def evaluate(self, script, arg=None):
        if "hasFocus" in script:
            return self.focused
        return self.values.pop(0) if self.values else {}


def _dom(**extra):
    expand = {
        "row": '[data-testid="load-row-{load_id}"]',
        "button": '[data-testid="carat"]',
        "panel": '[data-testid="load-details-{load_id}"]',
        "field_selectors": {"commodity": ".c", "pallets": ".p"},
        "wait_ms": 10,
    }
    expand.update(extra)
    return DomSettings(row_selector="tr", field_selectors={"a": ".a"}, expand=expand)


def test_tab_is_fronted_before_opening_a_card():
    page = FakePage()
    load = Load(load_id="9609244")

    result = _expand_details(page, _dom(needs_focus=True), [load], lambda _l: True)

    assert page.fronted == 1, "без переднего плана Arrive не раскрывает строку"
    assert result[0].commodity == "Grocery Items"
    assert result[0].pallets == "60 pallets"


def test_without_the_flag_the_tab_is_left_alone():
    """Emerge и CH фокус не требуют — чужую вкладку дёргать незачем."""
    page = FakePage()

    _expand_details(page, _dom(), [Load(load_id="1")], lambda _l: True)

    assert page.fronted == 0


def test_the_previous_tab_comes_back():
    page = FakePage()
    other = FakePage(focused=True)
    page.context.pages = [other, page]

    _expand_details(page, _dom(needs_focus=True), [Load(load_id="1")], lambda _l: True)

    assert other.fronted == 1, "вкладку пользователя надо вернуть на место"


def test_the_tab_is_fronted_once_for_the_whole_batch():
    page = FakePage(values=[{"commodity": "A"}, {"commodity": "B"}])

    _expand_details(page, _dom(needs_focus=True),
                    [Load(load_id="1"), Load(load_id="2")], lambda _l: True)

    assert page.fronted == 1


def test_an_already_open_row_is_clicked_again():
    """Первый клик мог не раскрыть, а свернуть уже открытую строку."""
    page = FakePage(values=[{}, {"commodity": "Grocery Items"}])

    result = _expand_details(page, _dom(needs_focus=True), [Load(load_id="1")], lambda _l: True)

    assert result[0].commodity == "Grocery Items"


# --------------------------------------- «кому нужна карточка» доходит до чтения

def test_needs_detail_reaches_the_tab_reader(tmp_path, monkeypatch, telegram_env):
    """Признак «груз новый» вычислялся, но до чтения вкладок не доезжал."""
    from navisphere import runner
    from navisphere.config import Config
    from navisphere.details import AuthCapture
    from navisphere.search_config import ApiSettings, Lane, SearchConfig
    from navisphere.seen_store import SeenStore

    source = SearchConfig(
        mode="dom", find_loads_url="https://arrive.test/find-loads",
        lanes=(Lane(name="Лейн"),), api=ApiSettings(), dom=_dom(needs_focus=True),
        name="Arrive", slug="arrive", url_match="arrive.test",
    )
    seen = {}

    def fake_read(_config, _context, _pages, _search, _auth=None, _kinds=None, needs_detail=None):
        seen["callback"] = needs_detail
        return []

    monkeypatch.setattr(runner, "read_open_tabs", fake_read)
    monkeypatch.setattr(runner, "ensure_lane_tabs", lambda _c, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "_open_missing_plain_tabs", lambda *_a, **_k: [])

    config = Config.load(tmp_path)
    store = SeenStore.empty().remember(["arrive:id:known"])
    runner._read_source(config, object(), [], source,
                        AuthCapture(""), frozenset(), store)

    assert seen["callback"] is not None, "без этого карточки никогда не раскроются"
    assert seen["callback"](Load(load_id="new")) is True
    assert seen["callback"](Load(load_id="known")) is False


# ------------------------------------- вкладки, которые открывает сама карточка

class SpawnedPage:
    def __init__(self, url):
        self.url = url
        self.closed = False

    def close(self):
        self.closed = True


def test_tabs_opened_by_the_card_are_closed():
    """Клик по строке Arrive открывает ещё и страницу груза — её надо убрать."""
    page = FakePage()
    page.url = "https://carrier.arrivelogistics.com/find-loads"
    spawned = SpawnedPage("https://carrier.arrivelogistics.com/load/9740850")

    def evaluate(script, arg=None, _original=page.evaluate):
        page.context.pages = [page, spawned]      # карточка открыла вкладку
        return _original(script, arg)

    page.evaluate = evaluate

    _expand_details(page, _dom(needs_focus=True), [Load(load_id="9740850")], lambda _l: True)

    assert spawned.closed, "иначе вкладки копятся в браузере пользователя"


def test_a_foreign_tab_is_left_alone():
    """Вкладку другого сайта бот не трогает — вдруг её открыл человек."""
    page = FakePage()
    page.url = "https://carrier.arrivelogistics.com/find-loads"
    foreign = SpawnedPage("https://mail.google.com/")

    def evaluate(script, arg=None, _original=page.evaluate):
        page.context.pages = [page, foreign]
        return _original(script, arg)

    page.evaluate = evaluate

    _expand_details(page, _dom(needs_focus=True), [Load(load_id="1")], lambda _l: True)

    assert not foreign.closed
