"""Вкладка «Биржи»: по паузе видно, сколько ждёт новый груз и насколько чаще читать безопасно."""

import json
import time

import pytest

from navisphere.echo import proven_interval
from navisphere.webapi import Api
from navisphere.webserver import MenuServer
from tests.test_menu_feed_e2e import _launch, expect, playwright_api

LANE = {"name": "Dallas → Chicago", "filter": {"origin": {"city": "Dallas", "state": "TX"},
                                              "destination": {"city": "Chicago", "state": "IL"}}}


def lanes(count, **more):
    return [{**LANE, "name": f"Лейн {number}", "filter": {**LANE["filter"], **more}}
            for number in range(count)]


def test_the_proven_interval_follows_the_number_of_requests():
    assert proven_interval(lanes(4)) == 15
    assert proven_interval(lanes(8)) == 30
    assert proven_interval(lanes(4, truckTypes=["Van", "Reefer"])) == 30, "два трейлера — два запроса"
    assert proven_interval(lanes(1)) == 10 and proven_interval([]) == 10


@pytest.fixture
def menu(tmp_path):
    search = {"sources": [
        {"name": "Echo", "slug": "echo", "mode": "graphql", "url_match": "echodrive.echo.com",
         "find_loads_url": "https://echodrive.echo.com/carrier/1/availableLoads",
         "graphql": {"url": "https://echodrive-api.echo.com/x", "kind": "echo"},
         "min_interval_seconds": 30, "lanes": lanes(4)},
        {"name": "Emerge", "slug": "emerge", "mode": "graphql", "url_match": "emergemarket.io",
         "find_loads_url": "https://app.emergemarket.io", "graphql": {"url": "https://e.test/graphql",
                                                                     "kind": "emerge"}, "lanes": []}]}
    (tmp_path / "search.json").write_text(json.dumps(search, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "status.json").write_text(json.dumps({"at": time.time(), "by_source": {}}), encoding="utf-8")
    server = MenuServer(Api(search_path=tmp_path / "search.json", status_path=tmp_path / "status.json",
                            key="e2e-menu-key", routes_path=tmp_path / "routes.json"), port=0)
    server.start()
    yield server
    server.stop()


def test_the_pause_of_a_board_says_what_it_costs(menu, tmp_path):
    with playwright_api.sync_playwright() as play:
        browser = _launch(play)
        page = browser.new_context().new_page()
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(menu.base_url) else route.abort())
        page.add_init_script("localStorage.setItem('navisphere-tab', 'boards')")
        page.goto(menu.menu_url)
        hint = page.locator("[data-wait=echo]")
        expect(hint).to_have_text("Новый груз ждёт в среднем 15 с. Можно раз в 15 с — такая частота проверена.")
        expect(page.locator("[data-wait=emerge]")).to_have_count(0)

        every = page.get_by_label("читать не чаще, секунд").first
        every.fill("15")
        every.press("Enter")
        expect(hint).to_have_text("Новый груз ждёт в среднем 8 с.")
        every.fill("6")
        every.press("Enter")
        expect(hint).to_contain_text("рискованно: сайт уже отзывал вход")
        browser.close()
    saved = json.loads((tmp_path / "search.json").read_text(encoding="utf-8"))
    assert saved["sources"][0]["min_interval_seconds"] == 6
