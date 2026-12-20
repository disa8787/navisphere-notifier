"""Вкладка «G-chat» меню в настоящем браузере: чей чат, готов ли он, как поставить расширение.

17.12: «чтобы была настройка: каждый G-чат он у меня открыт, с каждым брокером». Чат
брокера выбирают из открытых — по имени, без ссылок.
"""

import json
import time
from types import SimpleNamespace

import pytest

from navisphere.webapi import Api
from navisphere.webserver import MenuServer
from test_menu_feed_e2e import _launch

playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect

COMMON = "https://chat.google.com/room/COMMON12345"
UBER = "https://chat.google.com/room/UBERuber999"
SEARCH = {"sources": [
    {"name": "C.H. Robinson", "slug": "ch", "url_match": "navispherecarrier.com", "lanes": []},
    {"name": "Uber Freight", "slug": "uber", "url_match": "uber.com", "lanes": []}],
    "gchat": {"url": COMMON, "boards": ["ch"]}}
OPEN_CHATS = [
    {"key": "COMMON12345", "url": COMMON, "title": "Dispatch", "state": "ready"},
    {"key": "UBERuber999", "url": UBER, "title": "Mike Uber", "state": "ready"}]


@pytest.fixture
def menu(tmp_path):
    (tmp_path / "search.json").write_text(json.dumps(SEARCH, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "status.json").write_text(json.dumps({"at": time.time()}), encoding="utf-8")
    api = Api(search_path=tmp_path / "search.json", status_path=tmp_path / "status.json",
              key="e2e-menu-key", routes_path=tmp_path / "routes.json", admin=True)
    server = MenuServer(api, port=0)
    server.start()

    def extension(tabs, *, connected=True, problem=""):
        (tmp_path / "gchat_state.json").write_text(json.dumps({
            "at": time.time(), "connected": connected, "tabs": tabs, "problem": problem}),
            encoding="utf-8")

    def saved():
        return json.loads((tmp_path / "search.json").read_text(encoding="utf-8"))["gchat"]

    yield SimpleNamespace(server=server, extension=extension, saved=saved)
    server.stop()


@pytest.fixture
def view(menu):
    with playwright_api.sync_playwright() as play:
        browser = _launch(play)
        context = browser.new_context(viewport={"width": 1280, "height": 1000})
        context.grant_permissions(["clipboard-read", "clipboard-write"],
                                  origin=menu.server.base_url)
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(menu.server.base_url) else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("localStorage.setItem('navisphere-tab', 'gchat')")
        page.goto(menu.server.menu_url)
        yield page
        assert errors == []
        browser.close()


def broker(page, slug):
    return page.locator(f"#tab-gchat [data-broker={slug}]")


def test_without_the_extension_the_page_says_how_to_install_it(menu, view):
    steps = view.locator("#gchat-setup")
    expect(steps).to_contain_text("Режим разработчика")
    expect(steps).to_contain_text("Загрузить распакованное")

    steps.get_by_role("button", name="Скопировать адрес").click()

    assert view.evaluate("navigator.clipboard.readText()") == "chrome://extensions"


def test_a_brokers_chat_is_chosen_by_name_among_the_open_ones(menu, view):
    menu.extension(OPEN_CHATS)
    expect(view.locator("#gchat-link")).to_contain_text("на связи")
    expect(broker(view, "ch")).to_contain_text("готов")

    broker(view, "uber").get_by_label("чат Uber Freight").select_option(label="Mike Uber")

    expect(broker(view, "uber").locator(".pill")).to_have_text("готов")
    assert menu.saved()["chats"] == {"uber": {"url": UBER, "template": ""}}
    assert menu.saved()["boards"] == ["ch", "uber"], "кнопка под грузами Uber появилась сама"


def test_a_link_can_be_pasted_and_the_broker_returned_to_the_common_chat(menu, view):
    menu.extension([])
    picker = broker(view, "uber").get_by_label("чат Uber Freight")
    picker.select_option(label="Вставить ссылку…")
    field = broker(view, "uber").get_by_placeholder("https://chat.google.com/…")
    field.fill(UBER)
    field.press("Enter")
    expect(view.locator("#toast")).to_contain_text("Uber Freight")
    assert menu.saved()["chats"]["uber"]["url"] == UBER

    broker(view, "uber").get_by_label("чат Uber Freight").select_option(label="Общий чат")

    expect(view.locator("#toast")).to_contain_text("пишет в общий чат")
    expect(broker(view, "uber").get_by_label("чат Uber Freight")).to_have_value("")
    assert menu.saved()["chats"] == {}


def test_a_chat_that_needs_attention_is_shown_at_once(menu, view):
    menu.extension(OPEN_CHATS)
    expect(broker(view, "ch").locator(".pill")).to_have_text("готов")

    menu.extension([{**OPEN_CHATS[0], "state": "login"}])

    expect(broker(view, "ch").locator(".pill")).to_have_text("войдите в Google")


def test_the_page_does_not_redraw_under_the_persons_hands(menu, view):
    menu.extension(OPEN_CHATS)
    broker(view, "uber").get_by_label("чат Uber Freight").select_option(label="Вставить ссылку…")
    field = broker(view, "uber").get_by_placeholder("https://chat.google.com/…")
    field.type("https://chat.goo")
    menu.extension(OPEN_CHATS[:1])
    view.wait_for_timeout(3500)

    expect(field).to_have_value("https://chat.goo")
    expect(field).to_be_focused()
