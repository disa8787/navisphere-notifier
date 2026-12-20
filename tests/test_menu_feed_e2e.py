"""Лента грузов в меню — в настоящем браузере: карточка, поиск, номер в буфер, «новые».

Меню поднимается на своих данных во временной папке; наружу страница не ходит — запросы
не к этому серверу отклоняются (скрипт Telegram в том числе). Браузер — Edge (тот же движок,
что в окне программы) или Chromium от Playwright; без них тест пропускается.
"""

import json
import time
from types import SimpleNamespace

import pytest

from navisphere.webapi import Api
from navisphere.webserver import MenuServer

playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect

NOW = time.time()
# Свежие — первыми, как их показывает меню. Первый — только что, второй — 10 минут назад.
FEED = [
    {"at": NOW - 20, "board": "C.H. Robinson", "slug": "ch", "load_id": "582114307",
     "origin": "Dallas, TX", "destination": "Mundelein, IL", "lane": "Dallas → Mundelein",
     "pickup": "Fri Dec 12", "delivery": "Mon Dec 15", "rate": "$2,900", "rpm": 3.0,
     "miles": "967", "weight": "25,000", "equipment": "Van", "booking": "Contact CHR",
     "hot": True, "why": "new", "url": "https://www.navispherecarrier.com/find-loads"},
    {"at": NOW - 600, "board": "Emerge", "slug": "emerge", "load_id": "Q114350021",
     "origin": "Houston, TX", "destination": "Lake Station, IN", "lane": "Houston → Lake Station",
     "pickup": "Sat Dec 13", "delivery": "", "rate": "$2,150", "rpm": 1.9, "miles": "1,130",
     "weight": "38,000", "equipment": "Van", "booking": "Book now", "hot": False, "why": "new",
     "url": ""},
    {"at": NOW - 5000, "board": "Echo", "slug": "echo", "load_id": "99112",
     "origin": "Mundelein, IL", "destination": "Houston, TX", "lane": "Mundelein → Houston",
     "pickup": "Mon Dec 15", "delivery": "", "rate": "Bid", "rpm": 0, "miles": "1,090",
     "weight": "", "equipment": "Reefer", "booking": "", "hot": False, "why": "changed", "url": ""},
]
SEARCH = {"sources": [
    {"name": "C.H. Robinson", "slug": "ch", "url_match": "navispherecarrier.com", "mode": "dom",
     "find_loads_url": "https://www.navispherecarrier.com/find-loads",
     "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
     "lanes": [{"name": "Dallas → Mundelein",
                "url": "https://www.navispherecarrier.com/find-loads?originCity=Dallas"}]},
]}
STATUS = {"at": NOW - 2, "total": 10, "new": 1, "sent": 1, "failed": [],
          "by_source": {"C.H. Robinson": 10}}
CHANNELS = ("msedge", "chromium", "chrome")


@pytest.fixture
def menu(tmp_path):
    (tmp_path / "search.json").write_text(json.dumps(SEARCH, ensure_ascii=False), encoding="utf-8")
    # Время — от начала этого теста, а не всего прогона: иначе «только что» успевает устареть.
    late = time.time() - NOW
    (tmp_path / "status.json").write_text(json.dumps({**STATUS, "at": STATUS["at"] + late}),
                                          encoding="utf-8")
    (tmp_path / "recent_loads.jsonl").write_text(
        "".join(json.dumps({**item, "at": item["at"] + late}, ensure_ascii=False) + "\n"
                for item in reversed(FEED)),
        encoding="utf-8")
    api = Api(search_path=tmp_path / "search.json", status_path=tmp_path / "status.json",
              key="e2e-menu-key", routes_path=tmp_path / "routes.json")
    server = MenuServer(api, port=0)
    server.start()
    yield server
    server.stop()


def _launch(play):
    problems = []
    for channel in CHANNELS:
        try:
            return play.chromium.launch(channel=channel, headless=True)
        except Exception as exc:  # noqa: BLE001 — этого браузера нет, пробуем следующий
            problems.append(f"{channel}: {str(exc).splitlines()[0]}")
    pytest.skip("Нет браузера для проверки меню: " + "; ".join(problems))


@pytest.fixture
def view(menu):
    with playwright_api.sync_playwright() as play:
        browser = _launch(play)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=menu.base_url)
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(menu.base_url) else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def open_menu(*, tab="loads", seen_at=None):
            remembered = {"navisphere-tab": tab}
            if seen_at is not None:
                remembered["navisphere-seen-at"] = str(seen_at)
            page.add_init_script("for (const [k, v] of Object.entries(%s)) localStorage.setItem(k, v);"
                                 % json.dumps(remembered))
            page.goto(menu.menu_url)
            return page

        yield SimpleNamespace(open=open_menu, errors=errors)
        browser.close()


def cards(page):
    return page.locator("#tab-loads .load")


def test_a_card_puts_the_money_on_the_right_and_marks_a_fresh_load(view):
    page = view.open()
    expect(cards(page)).to_have_count(3)

    first = cards(page).nth(0)
    expect(first.locator(".pill.new")).to_have_text("новый")
    expect(first.locator(".price b")).to_have_text("$2,900")
    expect(first.locator(".price .rpm")).to_have_text("$3.00/mi")
    assert "fresh" in first.get_attribute("class") and "hot" in first.get_attribute("class")
    assert "fresh" not in cards(page).nth(2).get_attribute("class"), "старый груз — без подсветки"
    expect(cards(page).nth(2).locator(".price b")).to_have_text("Bid")
    assert view.errors == []


def test_search_narrows_the_feed_by_city_number_and_equipment(view):
    page = view.open()
    expect(cards(page)).to_have_count(3)

    page.fill("#feed-search", "houston")
    expect(cards(page)).to_have_count(2)
    page.fill("#feed-search", "reefer HOUSTON")         # все слова сразу, регистр не важен
    expect(cards(page)).to_have_count(1)
    page.fill("#feed-search", "Q11435")                 # по части номера груза
    expect(cards(page)).to_have_count(1)
    expect(cards(page).first.locator(".route")).to_contain_text("Lake Station")

    page.fill("#feed-search", "нет такого груза")
    expect(page.locator("#tab-loads .empty")).to_contain_text("Ничего не нашлось")
    page.get_by_role("button", name="Сбросить поиск").click()
    expect(cards(page)).to_have_count(3)
    expect(page.locator("#feed-search")).to_have_value("")
    assert view.errors == []


def test_the_load_number_goes_to_the_clipboard_in_one_click(view):
    page = view.open()
    cards(page).first.get_by_role("button", name="Скопировать номер 582114307").click()

    expect(page.locator("#toast")).to_contain_text("582114307 скопирован")
    assert page.evaluate("navigator.clipboard.readText()") == "582114307"


def test_new_loads_are_counted_until_the_loads_tab_is_opened(view):
    page = view.open(tab="boards", seen_at=NOW - 1000)
    badge = page.locator("[data-tab=loads] .count")
    expect(badge).to_have_text("2")                     # два груза пришли после прошлого взгляда

    page.keyboard.press("Control+Digit1")               # «Грузы» — первый раздел
    expect(page.locator("#tab-loads")).to_be_visible()
    expect(badge).to_have_count(0)
    assert view.errors == []


def test_ctrl_f_jumps_to_the_search_from_any_tab(view):
    page = view.open(tab="boards")
    expect(page.locator("#tab-boards")).to_be_visible()

    page.keyboard.press("Control+KeyF")

    expect(page.locator("#feed-search")).to_be_focused()
    assert view.errors == []


def test_hot_filter_rpm_order_and_reset_on_mobile(view):
    page = view.open()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(cards(page)).to_have_count(3)
    page.get_by_text("Только высокая ставка", exact=True).click()
    expect(cards(page)).to_have_count(1)
    page.get_by_text("Сбросить всё", exact=True).click()
    expect(cards(page)).to_have_count(3)
    page.get_by_text("Сначала выше $/mi", exact=True).click()
    expect(cards(page).first.locator(".price b")).to_have_text("$2,900")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert not view.errors


def test_search_reaches_beyond_first_120_and_more_reveals_all(view, tmp_path):
    (tmp_path / "recent_loads.jsonl").write_text("".join(
        json.dumps({**FEED[0], "load_id": f"item-{i}", "rpm": 200 - i}) + "\n"
        for i in range(125)), encoding="utf-8")
    page = view.open()
    expect(cards(page)).to_have_count(40)
    page.get_by_text("Сначала выше $/mi", exact=True).click()
    expect(cards(page).first.locator(".rpm")).to_have_text("$200.00/mi")
    page.get_by_text("Сбросить всё", exact=True).click()
    for count in (80, 120, 125):
        page.get_by_text("Показать ещё", exact=False).first.click()
        expect(cards(page)).to_have_count(count)
    page.locator("#feed-search").fill("item-0 Dallas")
    expect(cards(page)).to_have_count(1)
    assert not view.errors


def test_out_of_order_route_replies_do_not_replace_the_selection(view):
    page = view.open()
    expect(cards(page)).to_have_count(3)
    delayed = []
    page.route("**/api/loads?*", lambda route: delayed.append(route)
               if route.request.post_data_json["lane"] == FEED[0]["lane"] else route.continue_())
    picker = page.locator("#tab-loads .route-pick")
    with page.expect_request("**/api/loads?*"):
        picker.select_option(FEED[0]["lane"])
    picker.select_option(FEED[1]["lane"])
    expect(cards(page)).to_have_count(1)
    with page.expect_response("**/api/loads?*"):
        delayed[0].fulfill(json={"loads": [FEED[0]]})
    expect(picker).to_have_value(FEED[1]["lane"])
    expect(cards(page).first.locator(".route")).to_contain_text("Lake Station")
    assert not view.errors


def test_slow_statistics_do_not_block_cards_or_reset(view):
    page = view.open()
    expect(cards(page)).to_have_count(3)
    held = []
    page.route("**/api/stats?*", lambda route: held.append(route))
    page.reload()
    expect(cards(page)).to_have_count(3)
    picker = page.locator("#tab-loads .route-pick")
    picker.select_option(FEED[0]["lane"])
    expect(cards(page)).to_have_count(1)
    page.get_by_text("Сбросить всё", exact=True).click()
    expect(cards(page)).to_have_count(3)
    expect(picker).to_have_value("")
    assert held
    for route in held:
        route.abort()
    assert not view.errors


def test_favorite_and_copy_trip(view):
    page = view.open()
    expect(cards(page)).to_have_count(3)
    cards(page).first.locator(".star").click()
    page.reload()
    page.get_by_text("★ Избранное", exact=True).click()
    expect(cards(page)).to_have_count(1)
    cards(page).first.get_by_text("Копировать рейс").click()
    expect(page.locator("#toast")).to_contain_text("Данные рейса скопированы")
    copied = page.evaluate("navigator.clipboard.readText()")
    assert "Dallas" in copied and "$2,900" in copied and "582114307" in copied
    cards(page).first.locator(".star").click()
    expect(cards(page)).to_have_count(0)
    page.get_by_text("Сбросить всё", exact=True).click()
    expect(cards(page)).to_have_count(3)
    assert not view.errors
