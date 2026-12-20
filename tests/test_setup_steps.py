"""Донастройка вкладки под направление: шаги и проверка «та ли вкладка»."""

import pytest

from navisphere.runner import _matches
from navisphere.setup_steps import apply


class FakeLocator:
    def __init__(self, page, selector, broken=False):
        self.page = page
        self.selector = selector
        self.broken = broken

    @property
    def first(self):
        return self

    def click(self, timeout=None):
        if self.broken:
            raise RuntimeError("элемент не кликается")
        self.page.actions.append(("click", self.selector))

    def fill(self, text, timeout=None):
        self.page.actions.append(("fill", self.selector, text))


class FakePage:
    def __init__(self, broken_selector=""):
        self.actions = []
        self.broken_selector = broken_selector
        self.keyboard = self

    def locator(self, selector):
        return FakeLocator(self, selector, broken=selector == self.broken_selector)

    def press(self, key):
        self.actions.append(("press", key))

    def wait_for_timeout(self, ms):
        self.actions.append(("wait", ms))


# ----------------------------------------------------------------------- шаги

def test_clicks_run_in_order():
    page = FakePage()

    assert apply(page, [{"click": "кнопка-1"}, {"click": "кнопка-2"}], "Лейн") is True
    assert [a for a in page.actions if a[0] == "click"] == [
        ("click", "кнопка-1"), ("click", "кнопка-2")]


def test_fill_and_press_are_supported():
    page = FakePage()

    apply(page, [{"fill": "поле", "text": "Dallas"}, {"press": "Enter"}], "Лейн")

    assert ("fill", "поле", "Dallas") in page.actions
    assert ("press", "Enter") in page.actions


def test_each_step_waits_after_itself():
    page = FakePage()

    apply(page, [{"click": "кнопка", "then_wait": 1500}], "Лейн")

    assert ("wait", 1500) in page.actions


def test_explicit_wait_step():
    page = FakePage()

    apply(page, [{"wait": 300}], "Лейн")

    assert page.actions == [("wait", 300)]


def test_failed_step_stops_the_sequence(caplog):
    """Если первый шаг не прошёл, второй уже не имеет смысла."""
    page = FakePage(broken_selector="кнопка-1")

    with caplog.at_level("WARNING"):
        ok = apply(page, [{"click": "кнопка-1"}, {"click": "кнопка-2"}], "Лейн")

    assert ok is False
    assert ("click", "кнопка-2") not in page.actions
    assert any("не выполнен" in record.getMessage() for record in caplog.records)


def test_unknown_step_is_reported(caplog):
    page = FakePage()

    with caplog.at_level("WARNING"):
        assert apply(page, [{"станцевать": "джигу"}], "Лейн") is False


def test_no_steps_is_success():
    page = FakePage()

    assert apply(page, [], "Лейн") is True
    assert page.actions == []


# ----------------------------------------------------------------- «та ли вкладка»

@pytest.mark.parametrize("expect,origin,destination,ok", [
    ({"origin": "Mundelein"}, "Mundelein, IL, USA", "Dallas, TX, USA", True),
    ({"origin": "Dallas"}, "Mundelein, IL, USA", "Dallas, TX, USA", False),
    ({"destination": "San Antonio"}, "Mundelein, IL", "San Antonio, TX", True),
    ({"destination": "Dallas"}, "Mundelein, IL", "San Antonio, TX", False),
    ({"origin": "Dallas", "destination": "Mundelein"}, "Dallas, TX", "Mundelein, IL", True),
    ({"origin": "Dallas", "destination": "Mundelein"}, "Dallas, TX", "Houston, TX", False),
])
def test_direction_check(expect, origin, destination, ok):
    assert _matches(expect, origin, destination) is ok


def test_destination_match_does_not_count_as_origin():
    """«Dallas» в пункте назначения не делает вкладку лейном «из Далласа»."""
    assert _matches({"origin": "Dallas"}, "Mundelein, IL, USA", "Dallas, TX, USA") is False


def test_empty_expectation_never_matches():
    """Без ожиданий вкладку не с чем сверять — считаем, что настроить надо."""
    assert _matches({}, "Mundelein", "Dallas") is False


def test_case_is_ignored():
    assert _matches({"origin": "mundelein"}, "MUNDELEIN, IL", "Dallas") is True


# ------------------------------------------- печать и очистка выбранного

class TypingPage(FakePage):
    """Страница, которая помнит напечатанное и умеет убирать выбранные города."""

    def __init__(self, chips=0):
        super().__init__()
        self.typed = []
        self.clicked = []
        self.filled = []
        self.chips = chips

    def locator(self, selector):
        return TypingLocator(self, selector)


class TypingLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    @property
    def first(self):
        return self

    def count(self):
        return self.page.chips if "chip" in self.selector else 1

    def click(self, **_kwargs):
        self.page.clicked.append(self.selector)
        if "chip" in self.selector:
            self.page.chips = max(0, self.page.chips - 1)

    def fill(self, text, **_kwargs):
        self.page.filled.append((self.selector, text))

    def type(self, text, **_kwargs):
        self.page.typed.append(text)


def test_typing_goes_into_the_field():
    page = TypingPage()

    assert apply(page, [{"type": "#city", "text": "Joliet, IL"}]) is True
    assert page.typed == ["Joliet, IL"]


def test_clearing_removes_every_chosen_city():
    page = TypingPage(chips=3)

    assert apply(page, [{"clear": '[data-testid="origin-location-chip"] svg'}]) is True
    assert page.chips == 0
    assert page.clicked.count('[data-testid="origin-location-chip"] svg') == 3


def test_clearing_nothing_is_fine():
    page = TypingPage(chips=0)

    assert apply(page, [{"clear": '[data-testid="origin-location-chip"] svg'}]) is True
    assert page.clicked == []


def test_clearing_stops_even_if_the_page_keeps_showing_chips():
    """Страница не убирает выбранное — не зацикливаемся."""
    class Stubborn(TypingPage):
        def locator(self, selector):
            locator = TypingLocator(self, selector)
            locator.click = lambda **_kw: self.clicked.append(selector)
            return locator

    page = Stubborn(chips=5)

    assert apply(page, [{"clear": "#chip"}]) is True
    assert len(page.clicked) <= 20, "у очистки должен быть предел"
