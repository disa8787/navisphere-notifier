"""Вкладки под каждое направление — чтобы было на что смотреть и чем бронировать.

Грузы бот читает запросом, вкладки тут нужны человеку. Поэтому их настройка
никогда не должна мешать опросу: не вышло — значит не вышло.
"""

import pytest

from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, TabSettings)
from navisphere.tabs import keep_lane_tabs


class FakeLocator:
    def __init__(self, page, selector, found=True):
        self.page = page
        self.selector = selector
        self.found = found

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self.found else 0

    def click(self, **_kwargs):
        self.page.clicks.append(self.selector)

    def inner_text(self, **_kwargs):
        return self.page.places.get(self.selector, "")


class FakePage:
    def __init__(self, url="https://site.test/find-loads", origin="", destination=""):
        self.url = url
        self.clicks = []
        self.places = {"#origin": origin, "#destination": destination}

    def locator(self, selector):
        return FakeLocator(self, selector, found=selector in self.places or True)

    def wait_for_timeout(self, _ms):
        return None


class FakeContext:
    def __init__(self, pages=()):
        self.pages = list(pages)


LANES = (
    Lane(name="Mundelein → Dallas", saved_search="MUN-DAL",
         expect={"origin": "Mundelein", "destination": "Dallas"},
         setup=({"click": "#list"}, {"click": '[role=menuitem]:has-text("MUN-DAL")'})),
    Lane(name="Dallas → Mundelein", saved_search="DAL-MUN",
         expect={"origin": "Dallas", "destination": "Mundelein"},
         setup=({"click": "#list"}, {"click": '[role=menuitem]:has-text("DAL-MUN")'})),
    Lane(name="Mundelein → Houston", saved_search="MUN-HOU",
         expect={"origin": "Mundelein", "destination": "Houston"},
         setup=({"click": "#list"}, {"click": '[role=menuitem]:has-text("MUN-HOU")'})),
)


def source(**extra):
    base = dict(
        mode="graphql", find_loads_url="https://site.test/find-loads", lanes=LANES,
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url="https://site.test/graphql"),
        name="Arrive", slug="arrive", url_match="site.test",
        lane_name_selectors={"origin": "#origin", "destination": "#destination"},
        tabs=TabSettings(keep=True),
    )
    base.update(extra)
    return SearchConfig(**base)


def page_for(lane_origin, lane_destination):
    return FakePage(origin=lane_origin, destination=lane_destination)


@pytest.fixture
def opened():
    calls = []
    yield calls


def run(context, src, opened, *, tabs=None, closed=None):
    """Запускает раскладку так, как её вызывает бот."""
    ids = tabs if tabs is not None else [id(page) for page in context.pages]
    return keep_lane_tabs(
        context, src,
        open_tab=lambda url: opened.append(url) or True,
        site_tabs=lambda: ids,
        live_id=lambda page: id(page),
        close_tab=lambda value: (closed.append(value) if closed is not None else None) or True,
    )


# ------------------------------------------------------------ сколько вкладок

def test_missing_tabs_are_opened(opened):
    context = FakeContext([page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi")])

    run(context, source(), opened)

    assert opened == ["https://site.test/find-loads"] * 2, "до трёх направлений не хватало двух"


def test_a_sleeping_tab_is_replaced(opened):
    """Спящую вкладку не починить — закрываем её и открываем живую взамен."""
    live = page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi")
    closed = []

    run(FakeContext([live]), source(), opened,
        tabs=[id(live), "спящая-1", "спящая-2"], closed=closed)

    assert closed == ["спящая-1", "спящая-2"]
    assert len(opened) == 2, "вместо двух спящих открылись две живые"


def test_all_directions_in_place_means_no_new_tabs(opened):
    pages = [page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi"),
             page_for("Dallas, TX 300 mi", "Mundelein, IL 200 mi"),
             page_for("Mundelein, IL 200 mi", "Houston, TX 300 mi")]

    run(FakeContext(pages), source(), opened)

    assert opened == []


def test_nothing_happens_when_switched_off(opened):
    context = FakeContext([])

    run(context, source(tabs=TabSettings(keep=False)), opened)

    assert opened == []


# --------------------------------------------------------- какое направление

def test_a_tab_on_a_foreign_direction_is_retuned(opened):
    """Вкладка показывает San Antonio — переводим её на свободное направление."""
    stray = page_for("Mundelein, IL 200 mi", "San Antonio, TX 300 mi")
    context = FakeContext([page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi"),
                           page_for("Dallas, TX 300 mi", "Mundelein, IL 200 mi"),
                           stray])

    run(context, source(), opened)

    assert '[role=menuitem]:has-text("MUN-HOU")' in stray.clicks, \
        "осталось незанятым направление на Хьюстон"


def test_tabs_already_in_place_are_left_alone(opened):
    pages = [page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi"),
             page_for("Dallas, TX 300 mi", "Mundelein, IL 200 mi"),
             page_for("Mundelein, IL 200 mi", "Houston, TX 300 mi")]

    run(FakeContext(pages), source(), opened)

    assert all(page.clicks == [] for page in pages), "ничего перенастраивать не нужно"


def test_a_duplicate_direction_is_moved_to_a_free_one(opened):
    """Две вкладки на одном направлении — вторую переводим на пустующее."""
    twin = page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi")
    context = FakeContext([page_for("Mundelein, IL 200 mi", "Dallas, TX 300 mi"), twin,
                           page_for("Dallas, TX 300 mi", "Mundelein, IL 200 mi")])

    run(context, source(), opened)

    assert '[role=menuitem]:has-text("MUN-HOU")' in twin.clicks


def test_sleeping_tabs_are_not_clicked(opened):
    asleep = FakePage(url="")
    context = FakeContext([asleep])

    run(context, source(), opened, tabs=["спящая"])

    assert asleep.clicks == [], "со спящей вкладкой работать нельзя"


# --------------------------------------------------- ошибки не ломают опрос

def test_a_broken_tab_does_not_raise(opened):
    class Grumpy(FakePage):
        def locator(self, selector):
            raise RuntimeError("вкладка не отвечает")

    context = FakeContext([Grumpy()])

    run(context, source(), opened)   # не должно бросить


def test_failing_to_open_is_not_fatal():
    keep_lane_tabs(FakeContext([]), source(), open_tab=lambda _url: False)


# ---------------------------------------- городские направления и лишние вкладки

CITY_LANE = Lane(name="Houston, TX → Miami, FL",
                 lane_filter={"PickupLocation": {"Geolocation": "POINT (-95.37 29.76)"}})


def test_a_city_lane_does_not_open_a_tab_every_cycle(opened):
    """Навести вкладку на городское направление нечем — раньше бот открывал новую каждый цикл."""
    context = FakeContext([page_for("Mundelein", "Dallas"), page_for("Dallas", "Mundelein"),
                           page_for("Mundelein", "Houston")])

    run(context, source(lanes=LANES + (CITY_LANE,)), opened)

    assert opened == [], "все направления, которые можно показать, уже на своих вкладках"


def test_extra_tabs_of_the_site_are_closed(opened):
    """За неделю накопилось 86 вкладок Arrive — лишние закрываем."""
    needed = [page_for("Mundelein", "Dallas"), page_for("Dallas", "Mundelein"),
              page_for("Mundelein", "Houston")]
    extra = [page_for("Pickup Anywhere", "Deliver Anywhere") for _ in range(5)]
    closed = []

    run(FakeContext(needed + extra), source(lanes=LANES + (CITY_LANE,)), opened, closed=closed)

    assert sorted(closed) == sorted(id(page) for page in extra)
    assert opened == []


def test_a_spare_tab_is_reused_before_being_closed(opened):
    """Лишняя вкладка сначала идёт под недостающее направление, и только остальное закрывается."""
    pages = [page_for("Mundelein", "Dallas"), page_for("Pickup Anywhere", "Deliver Anywhere"),
             page_for("Pickup Anywhere", "Deliver Anywhere"),
             page_for("Pickup Anywhere", "Deliver Anywhere")]
    closed = []

    run(FakeContext(pages), source(), opened, closed=closed)

    assert len(closed) == 1, "две лишние ушли под DAL-MUN и MUN-HOU, третья закрыта"
    assert opened == []


def test_sleeping_extra_tabs_are_closed_even_when_nothing_is_missing(opened):
    pages = [page_for("Mundelein", "Dallas"), page_for("Dallas", "Mundelein"),
             page_for("Mundelein", "Houston")]
    closed = []

    run(FakeContext(pages), source(), opened,
        tabs=[id(page) for page in pages] + ["спящая-1", "спящая-2", "спящая-3"], closed=closed)

    assert closed == ["спящая-1", "спящая-2", "спящая-3"]
    assert opened == []
