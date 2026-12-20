"""EchoDrive (Echo Global Logistics): поиск грузов запросом самого сайта.

Echo ищет запросом `getOpenBoardLoadsV3` на echodrive-api, а цену Book Now
отдаёт отдельным запросом `bookNowPrice` на echodrive-web. Вход у них общий
(токен Auth0), но ключ `x-api-key` у каждого сервера свой — поэтому заголовки
снимаются для обоих серверов.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from navisphere import echo, runner
from navisphere.echo import (PRICES, carrier_of, fetch_echo_loads, load_from_item, place_of,
                             search_body)
from navisphere.errors import SessionExpired
from navisphere.headers import forget_headers, headers_for_site, side_headers
from navisphere.lane_builder import build_lane
from navisphere.places import Place
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig)
from navisphere.settings import read as read_settings
from navisphere.settings import set_radius

BOARD = "https://echodrive.echo.com/carrier/163998/availableLoads"
TODAY = date(2026, 10, 21)


def item(load_id="69598339", *, pick_dh=19, drop_dh=192, services=(), kinds=("Van",)):
    """Строка выдачи Echo — в том виде, в каком её отдаёт getOpenBoardLoadsV3."""
    return {
        "loadId": load_id,
        "loadedMiles": 1012,
        "weight": 42000,
        "loadStops": [
            {"city": "LEWISVILLE", "state": "TX", "deadHead": pick_dh,
             "appointmentTime": {"startTime": "10/23/2026 13:00:00",
                                 "endTime": "10/23/2026 17:00:00"},
             "location": {"lat": 33.04, "lon": -96.99}, "stopType": "Pick", "stopOrder": 1,
             "postalCode": "75057", "countryCode": "US",
             "stopTimezoneInfo": {"abbreviation": "CT"}, "locationName": "ACME WAREHOUSE"},
            {"city": "LA CROSSE", "state": "WI", "deadHead": drop_dh,
             "appointmentTime": {"startTime": "10/26/2026 08:00:00",
                                 "endTime": "10/27/2026 15:00:00"},
             "location": {"lat": 43.8, "lon": -91.23}, "stopType": "Drop", "stopOrder": 2,
             "postalCode": "54601", "countryCode": "US",
             "stopTimezoneInfo": {"abbreviation": "CT"}, "locationName": "Some DC"},
        ],
        "equipment": [{"truckType": kind, "truckLength": 53, "displayName": f"{kind} 53'"}
                      for kind in kinds],
        "specialServices": [{"name": name} for name in services],
        "commodity": ["Paper rolls"],
        "bookNowPrice": 0,
        "customerKey": "c-1",
        "isNewLoad": False,
    }


def lane_filter(**extra):
    base = {"origin": {"city": "Dallas", "state": "TX"},
            "destination": {"city": "Mundelein", "state": "IL"},
            "originDeadhead": 250, "destinationDeadhead": 200,
            "truckType": "Van", "truckLength": 53, "days": 3}
    base.update(extra)
    return base


def lane(**extra):
    return Lane(name="Dallas, TX → Mundelein, IL", lane_filter=lane_filter(**extra))


@pytest.fixture(autouse=True)
def clean_memory():
    PRICES.clear()
    forget_headers()
    yield
    PRICES.clear()
    forget_headers()


# ------------------------------------------------------------------ тело поиска

def test_carrier_number_is_taken_from_the_board_address():
    assert carrier_of(BOARD) == "163998"
    assert carrier_of("https://echodrive.echo.com/") == ""


def test_search_body_is_what_the_page_sends():
    body = search_body(lane_filter(), "163998", today=TODAY)

    assert body["carrierId"] == "163998"
    assert body["origin"] == {"city": "Dallas", "state": "TX", "states": [], "deadhead": 250,
                              "zones": [], "postalCode": "", "countryCode": "US"}
    assert body["destination"]["city"] == "Mundelein"
    assert body["destination"]["deadhead"] == 200
    assert body["pickupDate"] == ["10-21-2026", "10-22-2026", "10-23-2026"]
    assert body["truckType"] == "Van" and body["truckLength"] == 53
    # Как на CH и Uber: hazmat не показываем (Echo отсекает его, если не попросить).
    assert {service["name"] for service in body["specialServices"]} == {
        "Team Service", "Temp Control"}


def test_hazmat_can_be_turned_back_on_in_the_lane():
    body = search_body(lane_filter(hazmat=True), "163998", today=TODAY)
    assert {"name": "Hazmat"} in body["specialServices"]


def test_dates_reach_as_far_as_the_other_boards_by_default():
    """CH, Uber, Emerge и Arrive даты не ограничивают; Echo без дат не ищет — берём месяц."""
    lane = {key: value for key, value in lane_filter().items() if key != "days"}
    body = search_body(lane, "163998", today=TODAY)
    assert len(body["pickupDate"]) == echo.DEFAULT_DAYS == 30


def test_a_state_instead_of_a_city_searches_the_whole_state():
    body = search_body(lane_filter(destination={"states": ["tx"]}), "163998", today=TODAY)

    assert body["destination"]["states"] == ["TX"]
    assert body["destination"]["city"] == "" and body["destination"]["deadhead"] == 0


def test_no_destination_means_anywhere():
    body = search_body(lane_filter(destination={}), "163998", today=TODAY)

    assert body["destination"] == {"city": "", "state": "", "states": [], "deadhead": 0,
                                   "zones": [], "postalCode": "", "countryCode": ""}


def test_deadhead_and_days_stay_within_what_echo_accepts():
    body = search_body(lane_filter(originDeadhead=900, destinationDeadhead=None, days=60),
                       "163998", today=TODAY)

    assert body["origin"]["deadhead"] == 500
    assert body["destination"]["deadhead"] == 150
    assert len(body["pickupDate"]) == echo.MAX_DAYS


# ------------------------------------------------------------------ груз

def test_a_row_becomes_our_load():
    load = load_from_item(item(), lane(), carrier_id="163998",
                          quote={"price": 2150, "topSpend": 2400.0, "isBookable": True})

    assert load.load_id == "69598339"
    assert load.origin == "Lewisville, TX (19 mi)"
    assert load.destination == "La Crosse, WI (192 mi)"
    assert load.pickup_date == "Fri Oct 23, 13:00–17:00 CT"
    assert load.delivery_date == "Mon Oct 26, 08:00 – Tue Oct 27, 15:00 CT"
    assert load.miles == "1,012" and load.weight == "42,000" and load.stops == "2"
    assert load.equipment == "Van 53'"
    assert load.rate == "$2,150" and load.booking == "Book Now"
    assert load.commodity == "Paper rolls"
    assert load.shipper == "Acme Warehouse"
    assert load.lane == "Dallas, TX → Mundelein, IL"
    # Ссылка открывает именно этот груз — бронирует человек сам.
    assert load.url == BOARD + "?loadId=69598339"


def test_price_is_the_lower_of_price_and_top_spend_like_on_the_site():
    load = load_from_item(item(), lane(), carrier_id="163998",
                          quote={"price": 2700, "topSpend": 2500.0, "isBookable": True})
    assert load.rate == "$2,500"


def test_without_book_now_the_load_is_bid_only():
    load = load_from_item(item(), lane(), carrier_id="163998",
                          quote={"isBookable": False, "topSpend": 750.0})

    assert load.rate == ""
    assert "Bid" in load.booking


def test_special_services_and_mixed_trailers_are_shown():
    load = load_from_item(item(services=("Hazmat",), kinds=("Van", "Reefer")), lane(),
                          carrier_id="163998")

    assert load.requirements == "Hazmat"
    assert load.equipment == "Van 53', Reefer 53'"


def test_missing_deadhead_is_not_invented():
    load = load_from_item(item(drop_dh=None), lane(), carrier_id="163998")
    assert load.destination == "La Crosse, WI"


# ------------------------------------------------------------------ чтение и цены

def answer(*rows):
    return {"status": {"code": 200}, "data": {"count": len(rows), "items": list(rows),
                                              "searchFileKey": "163998 - key.json"}}


def test_every_lane_is_searched_with_its_own_filter():
    asked = []

    def search(body):
        asked.append(body)
        return answer(item("1"), item("2"))

    second = Lane(name="Mundelein, IL → Dallas, TX",
                  lane_filter=lane_filter(origin={"city": "Mundelein", "state": "IL"},
                                          destination={"city": "Dallas", "state": "TX"}))
    loads = fetch_echo_loads(search, [lane(), second], carrier_id="163998", today=TODAY)

    assert [body["origin"]["city"] for body in asked] == ["Dallas", "Mundelein"]
    assert [load.lane for load in loads] == [lane().name] * 2 + [second.name] * 2


def test_a_lane_without_filter_is_skipped():
    loads = fetch_echo_loads(lambda _body: pytest.fail("искать нечего"),
                             [Lane(name="Пустой")], carrier_id="163998", today=TODAY)
    assert loads == []


def test_prices_are_asked_once_for_new_loads_only():
    asked = []

    def price(body):
        asked.append(body)
        return {"status": {"code": 200}, "data": [
            {"loadId": int(row["loadId"]), "price": 1500, "isBookable": True, "topSpend": 1500.0}
            for row in body["loads"]]}

    new = lambda load: load.load_id != "202"  # noqa: E731
    loads = fetch_echo_loads(lambda _b: answer(item("101"), item("202")), [lane()],
                             carrier_id="163998", price=price, needs_detail=new, today=TODAY)

    assert [row["loadId"] for row in asked[0]["loads"]] == ["101"]
    assert asked[0]["searchFileKey"] == "163998 - key.json"
    sent = asked[0]["loads"][0]
    assert sent["carrierId"] == 163998 and sent["equipmentType"] == "V"
    assert sent["pickupDate"] == "10/23/2026 17:00:00" and sent["totalMileage"] == 1012
    assert sent["stops"][0]["lat"] == 33.04 and sent["stops"][0]["long"] == -96.99
    assert {load.load_id: load.rate for load in loads} == {"101": "$1,500", "202": ""}

    # Следующий цикл: цена уже в памяти — сервер не спрашиваем.
    fetch_echo_loads(lambda _b: answer(item("101")), [lane()], carrier_id="163998",
                     price=price, needs_detail=new, today=TODAY)
    assert len(asked) == 1


def test_a_price_failure_does_not_lose_the_loads():
    def price(_body):
        raise SessionExpired("bookNowPrice: сайт не принял вход (HTTP 403)")

    loads = fetch_echo_loads(lambda _b: answer(item("1")), [lane()], carrier_id="163998",
                             price=price, needs_detail=lambda _l: True, today=TODAY)

    assert [load.load_id for load in loads] == ["1"]
    assert loads[0].rate == ""
    # Цену не узнали — это не значит, что груз только под торг.
    assert loads[0].booking == ""


@pytest.mark.parametrize("reply", [
    {"status": {"code": 200}},                                   # выдачи нет вовсе
    {"status": {"code": 500, "message": ["Server error"]}, "data": None},
    {"data": {"loads": []}},                                     # сайт поменял ответ
    "<html>maintenance</html>",
])
def test_a_strange_answer_is_a_failure_not_an_empty_board(reply):
    """Пустая выдача и сломанный поиск — разные вещи: о втором бот должен написать."""
    from navisphere.errors import FetchError

    with pytest.raises(FetchError, match="Echo"):
        fetch_echo_loads(lambda _body: reply, [lane()], carrier_id="163998", today=TODAY)


def test_an_honestly_empty_board_is_not_a_failure():
    assert fetch_echo_loads(lambda _body: answer(), [lane()], carrier_id="163998",
                            today=TODAY) == []


def test_the_search_refusing_login_is_a_login_problem():
    def search(_body):
        raise SessionExpired("getOpenBoardLoadsV3: сайт не принял вход (HTTP 403)")

    with pytest.raises(SessionExpired):
        fetch_echo_loads(search, [lane()], carrier_id="163998", today=TODAY)


# ------------------------------------------------------------------ направления из городов

def test_a_route_from_cities_becomes_an_echo_lane():
    source = {"slug": "echo", "graphql": {"kind": "echo"},
              "lane_filter": {"originDeadhead": 150, "destinationDeadhead": 150,
                              "truckType": "Van", "truckLength": 53, "days": 7}}
    origin = Place(city="Houston", state="TX", latitude=29.76, longitude=-95.37)
    destination = Place(city="Miami", state="FL", latitude=25.76, longitude=-80.19)

    built = build_lane(source, origin, destination)

    assert built["name"] == "Houston, TX → Miami, FL"
    assert built["filter"]["origin"] == {"city": "Houston", "state": "TX"}
    assert built["filter"]["destination"] == {"city": "Miami", "state": "FL"}
    assert built["filter"]["originDeadhead"] == 150 and built["filter"]["days"] == 7


def test_place_without_city_is_a_whole_state():
    assert place_of(Place(city="", state="TX", latitude=0, longitude=0)) == {"states": ["TX"]}


def test_radius_from_the_menu_reaches_echo(tmp_path: Path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": [{
        "name": "Echo", "slug": "echo", "mode": "graphql", "graphql": {"kind": "echo"},
        "lanes": [{"name": "Dallas, TX → Mundelein, IL", "filter": lane_filter()}],
    }]}), encoding="utf-8")

    assert read_settings(path)["routes"][0]["origin"] == 250
    set_radius(path, "Dallas, TX → Mundelein, IL", origin=120, destination=80)

    saved = json.loads(path.read_text(encoding="utf-8"))["sources"][0]["lanes"][0]
    assert saved["filter"]["originDeadhead"] == 120
    assert saved["filter"]["destinationDeadhead"] == 80
    assert saved["filter"]["origin"] == {"city": "Dallas", "state": "TX"}


# ------------------------------------------------------------------ вход двух серверов

class FakeRequest:
    def __init__(self, url, headers):
        self.url = url
        self._headers = headers

    def all_headers(self):
        return dict(self._headers)


class EchoPage:
    """Вкладка Echo: при перезагрузке страница ходит на оба своих сервера."""

    url = BOARD

    def __init__(self, web=True):
        self.listeners = []
        self.reloads = 0
        self.web = web

    def on(self, event, handler):
        if event == "request":
            self.listeners.append(handler)

    def remove_listener(self, _event, handler):
        if handler in self.listeners:
            self.listeners.remove(handler)

    def locator(self, _selector):
        raise AssertionError("кнопок у Echo не жмём")

    def reload(self, **_kwargs):
        self.reloads += 1
        requests = [FakeRequest("https://echodrive-api.echo.com/load/available/getBids/1/2",
                                {"authorization": "Bearer t", "x-api-key": "core",
                                 "x-access-token": "t", "cookie": "secret"})]
        if self.web:
            requests.append(FakeRequest("https://echodrive-web.echo.com/v1/carriers/1",
                                        {"authorization": "Bearer t", "x-api-key": "web",
                                         "x-access-token": "t"}))
        for request in requests:
            for handler in list(self.listeners):
                handler(request)

    def wait_for_timeout(self, _ms):
        return None


class Context:
    def __init__(self, page):
        self.pages = [page]


def echo_source(**extra):
    base = dict(
        mode="graphql", find_loads_url=BOARD, lanes=(lane(),),
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url=echo.SEARCH_URL, kind="echo",
                                capture="echodrive-api.echo.com",
                                capture_also=("echodrive-web.echo.com/v",)),
        name="Echo", slug="echo", url_match="echodrive.echo.com",
    )
    base.update(extra)
    return SearchConfig(**base)


def test_both_servers_keys_are_taken_in_one_reload():
    page = EchoPage()
    context = Context(page)

    main = headers_for_site(context, echo_source())
    side = side_headers(context, echo_source())

    assert main["x-api-key"] == "core" and main["x-access-token"] == "t"
    assert side == {"echodrive-web.echo.com/v": {"authorization": "Bearer t",
                                                 "x-api-key": "web", "x-access-token": "t"}}
    assert "cookie" not in main
    assert page.reloads == 1


def test_forgetting_the_login_forgets_both_servers():
    page = EchoPage()
    context = Context(page)
    headers_for_site(context, echo_source())

    forget_headers("echo")
    side_headers(context, echo_source())

    assert page.reloads == 2


def test_missing_second_server_does_not_stop_the_search():
    page = EchoPage(web=False)
    context = Context(page)

    assert headers_for_site(context, echo_source())["x-api-key"] == "core"
    assert side_headers(context, echo_source()) == {"echodrive-web.echo.com/v": {}}


def test_sources_without_a_second_server_need_nothing_more():
    source = echo_source(graphql=GraphQLSettings(url="https://x.test/graphql", kind="emerge"))
    assert side_headers(object(), source) == {}


# ------------------------------------------------------------------ в цикле опроса

def test_runner_reads_echo_with_search_and_price_servers(monkeypatch):
    calls = []

    def fake_post(url, headers, body, *, name="", **_kwargs):
        calls.append((url, headers.get("x-api-key"), name))
        if "bookNowPrice" in url:
            return {"data": [{"loadId": 7, "price": 1800, "isBookable": True,
                              "topSpend": 1800.0}]}
        return answer(item("7"))

    monkeypatch.setattr(runner, "post_json", fake_post)
    work = runner._api_work(echo_source(), {"authorization": "t", "x-api-key": "core"},
                            lambda _load: True,
                            side={"echodrive-web.echo.com/v": {"authorization": "t",
                                                               "x-api-key": "web"}})
    loads = work()

    assert [load.rate for load in loads] == ["$1,800"]
    assert calls[0] == (echo.SEARCH_URL, "core", "echo search")
    assert calls[1][0] == "https://echodrive-web.echo.com/v1/carriers/163998/loads/bookNowPrice"
    assert calls[1][1] == "web"


def test_runner_reads_echo_without_prices_when_the_second_key_is_missing(monkeypatch):
    monkeypatch.setattr(runner, "post_json",
                        lambda url, *_a, **_k: answer(item("7")) if "V3" in url
                        else pytest.fail("без ключа цены не спрашиваем"))

    loads = runner._api_work(echo_source(), {"authorization": "t"}, lambda _load: True)()

    assert [load.load_id for load in loads] == ["7"]


def test_echo_is_read_in_parallel_like_other_request_boards():
    assert runner._reads_aside(echo_source())


def test_echo_loads_obey_the_same_rules_as_every_board():
    """Вес Echo на сервере не режет — его режут общие правила, как у всех бирж."""
    from navisphere.rules import Rules

    rules = Rules.parse({"max_weight": 30000, "min_rate_per_mile": 2.0,
                         "hot_rate_per_mile": 2.5})
    heavy = load_from_item(item("1"), lane(), carrier_id="163998",
                           quote={"price": 3000, "isBookable": True})
    light = load_from_item({**item("2"), "weight": 25000}, lane(), carrier_id="163998",
                           quote={"price": 3000, "isBookable": True})
    cheap = load_from_item({**item("3"), "weight": 25000}, lane(), carrier_id="163998",
                           quote={"price": 1000, "isBookable": True})

    kept = rules.mark(rules.apply([heavy, light, cheap]))

    assert [load.load_id for load in kept] == ["2"]
    assert kept[0].hot, "$3,000 за 1,012 mi — выше порога 🔥"
