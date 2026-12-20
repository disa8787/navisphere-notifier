"""Карта маршрутов: точка на карте → город, маршрут с радиусом прямо с карты.

Человек нажимает на карту «откуда» и «куда», двигает радиус (дедхед) — и маршрут
встаёт на биржи тем же путём, что и вписанный руками. Уже заданные маршруты
рисуются на карте по координатам, которые лежат в их поисках на биржах.
"""

import json

import pytest

from navisphere import places, route_ops
from navisphere.errors import ConfigError
from navisphere.places import Place, place_near, search_places
from navisphere.route_points import lane_points, route_points
from navisphere.routes import add_request, apply_requests, pending
from navisphere.webapi import Api


def osm(city, state, lat, lon, kind="city"):
    return {"lat": str(lat), "lon": str(lon), "addresstype": kind, "name": city,
            "address": {kind: city, "ISO3166-2-lvl4": f"US-{state}"}}


# ------------------------------------------------------------ точка → город

def test_a_point_on_the_map_becomes_the_nearest_town():
    asked = []

    def get(params):
        asked.append(params)
        return osm("Mundelein", "IL", 42.2631, -88.0040, kind="town")

    place = place_near(42.27, -88.01, get=get)

    assert place.title == "Mundelein, IL"
    assert (place.latitude, place.longitude) == (42.2631, -88.004), "точка — центр города"
    assert asked[0]["lat"] == 42.27 and asked[0]["lon"] == -88.01


def answers(reverse, around=()):
    """Справочник: на точку — `reverse`, на «города в квадрате» — `around`."""
    asked = []

    def get(params):
        asked.append(params)
        return list(around) if "q" in params else reverse

    get.asked = asked
    return get


def test_a_point_without_a_town_is_explained():
    """Посреди озера или в Канаде города для бирж нет."""
    with pytest.raises(ConfigError, match="города"):
        place_near(44.0, -87.0, get=answers({"error": "Unable to geocode"}))
    winnipeg = {"lat": "49.8", "lon": "-97.1", "name": "Winnipeg",
                "address": {"city": "Winnipeg", "ISO3166-2-lvl4": "CA-MB"}}
    with pytest.raises(ConfigError, match="города"):
        place_near(49.5, -97.1, get=answers(winnipeg, [winnipeg]))


COUNTY = {"lat": "38.46", "lon": "-100.47", "name": "Lane County",
          "address": {"county": "Lane County", "ISO3166-2-lvl4": "US-KS"}}
TOWNSHIP = {"lat": "40.63", "lon": "-82.05", "name": "Ripley Township",
            "address": {"municipality": "Ripley Township", "county": "Holmes County",
                        "ISO3166-2-lvl4": "US-OH"}}


def test_between_towns_the_nearest_town_is_taken():
    """Вне городов справочник отвечает округом — берём ближайший настоящий город."""
    get = answers(COUNTY, [osm("Ness City", "KS", 38.45, -99.9, kind="town"),
                           osm("Dighton", "KS", 38.4817, -100.4668, kind="town"),
                           COUNTY])

    place = place_near(38.5, -100.5, get=get)

    assert place.title == "Dighton, KS"
    assert (place.latitude, place.longitude) == (38.4817, -100.4668)
    around = get.asked[1]
    assert around["q"] == "town" and around["bounded"] == 1 and around["countrycodes"] == "us"
    west, north, east, south = (float(edge) for edge in around["viewbox"].split(","))
    assert west < -100.5 < east and south < 38.5 < north


def test_a_wider_box_is_tried_before_giving_up():
    asked = []

    def get(params):
        asked.append(params)
        if "q" not in params:
            return COUNTY
        return [osm("Wooster", "OH", 40.80, -81.94)] if len(asked) == 3 else []

    assert place_near(40.6, -82.0, get=get).title == "Wooster, OH"
    first, second = (float(item["viewbox"].split(",")[0]) for item in asked[1:])
    assert second < first, "второй квадрат шире"


def test_a_township_is_not_a_town():
    """«Ripley Township» биржи не знают — нужен Wooster рядом."""
    get = answers(TOWNSHIP, [TOWNSHIP, osm("Wooster", "OH", 40.80, -81.94)])

    assert place_near(40.6, -82.0, get=get).title == "Wooster, OH"


def test_a_suburb_named_alone_is_a_town():
    """Hialeah в OpenStreetMap — «suburb» без города, но это город."""
    hialeah = {"lat": "25.86", "lon": "-80.29", "name": "Hialeah",
               "address": {"suburb": "Hialeah", "county": "Miami-Dade County",
                           "ISO3166-2-lvl4": "US-FL"}}

    get = answers(hialeah)

    assert place_near(25.88, -80.33, get=get).title == "Hialeah, FL"
    assert len(get.asked) == 1, "город уже есть — вокруг не ищем"


def test_nowhere_near_a_town_is_explained():
    with pytest.raises(ConfigError, match="города"):
        place_near(38.5, -100.5, get=answers(COUNTY))


@pytest.mark.parametrize("lat, lng", [(91, 0), (0, -181), ("север", 5), (None, None)])
def test_nonsense_coordinates_are_refused(lat, lng):
    with pytest.raises(ConfigError):
        place_near(lat, lng, get=lambda _p: pytest.fail("в справочник не ходим"))


def test_a_silent_map_service_is_explained():
    import requests

    def broken(_params):
        raise requests.ConnectionError("нет сети")

    with pytest.raises(ConfigError, match="не отвечает"):
        place_near(42.2, -88.0, get=broken)


# ------------------------------------------------------------ поиск по имени

def test_towns_are_suggested_by_name():
    asked = []

    def get(params):
        asked.append(params)
        return [osm("Mundelein", "IL", 42.26, -88.0, kind="town"),
                osm("Mundelein", "IL", 42.27, -88.01, kind="town"),   # тот же город дважды
                osm("Toronto", "ON", 43.6, -79.4) | {"address": {"city": "Toronto",
                                                                 "ISO3166-2-lvl4": "CA-ON"}},
                osm("Mundy", "MI", 42.9, -83.7, kind="village")]

    found = search_places("  Mundel ", get=get)

    assert [place.title for place in found] == ["Mundelein, IL", "Mundy, MI"]
    assert asked[0]["q"] == "Mundel" and asked[0]["countrycodes"] == "us"


def test_a_found_town_keeps_its_own_name():
    """Atlanta, MI лежит в тауншипе Briley — подсказка всё равно «Atlanta», а не тауншип."""
    atlanta = {"lat": "45.0", "lon": "-84.14", "addresstype": "hamlet", "name": "Atlanta",
               "address": {"municipality": "Briley Township", "ISO3166-2-lvl4": "US-MI"}}
    township = {"lat": "45.0", "lon": "-84.1", "addresstype": "municipality",
                "name": "Atlanta Township",
                "address": {"municipality": "Atlanta Township", "ISO3166-2-lvl4": "US-MI"}}

    found = search_places("Atlanta", get=lambda _p: [atlanta, township])

    assert [place.title for place in found] == ["Atlanta, MI"]


def test_a_short_query_is_not_asked():
    assert search_places("M", get=lambda _p: pytest.fail("не спрашиваем")) == []


def test_suggestions_are_limited():
    many = [osm(f"Town{n}", "TX", 30 + n / 10, -97) for n in range(20)]

    assert len(search_places("Town", get=lambda _p: many)) == places.MAX_SUGGESTIONS


# ------------------------------------------------- координаты в поисках бирж

CH = {"slug": "ch", "name": "C.H. Robinson",
      "place_keys": {"origin": {"originLatitude": "lat", "originLongitude": "lng"},
                     "destination": {"destinationLatitude": "lat",
                                     "destinationLongitude": "lng"}}}
UBER = {"slug": "uber", "name": "Uber Freight",
        "place_keys": {"origin": {"pickupCoord": "coord"},
                       "destination": {"dropoffCoord": "coord"}}}
EMERGE = {"slug": "emerge", "name": "Emerge", "lane_filter": {}}
ARRIVE = {"slug": "arrive", "name": "Arrive", "lane_filter": {}}
ECHO = {"slug": "echo", "name": "Echo", "lane_filter": {}}


def test_coordinates_are_read_from_a_link():
    lane = {"name": "A → B", "url": "https://ch.test/f?originLatitude=32.77&originLongitude="
                                    "-96.79&destinationLatitude=42.26&destinationLongitude=-87.99"}

    assert lane_points(CH, lane) == {"origin": (32.77, -96.79), "destination": (42.26, -87.99)}


def test_coordinates_are_read_from_one_parameter():
    lane = {"url": "https://uber.test/s?pickupCoord=32.77%2C-96.79&dropoffCoord=42.27%2C-87.99"}

    assert lane_points(UBER, lane) == {"origin": (32.77, -96.79), "destination": (42.27, -87.99)}


def test_coordinates_are_read_from_a_filter():
    emerge = {"filter": {"origins": [{"latitude": 42.28, "longitude": -88.0}],
                         "destinations": [{"latitude": 32.77, "longitude": -96.79}]}}
    arrive = {"filter": {"PickupLocation": {"Geolocation": "POINT (-80.2 25.78)"},
                         "DropoffLocation": {"Geolocation": "POINT (-88.0 42.26)"}}}

    assert lane_points(EMERGE, emerge) == {"origin": (42.28, -88.0), "destination": (32.77, -96.79)}
    assert lane_points(ARRIVE, arrive) == {"origin": (25.78, -80.2), "destination": (42.26, -88.0)}


def test_a_lane_without_coordinates_gives_nothing():
    echo = {"filter": {"origin": {"city": "Dallas", "state": "TX"}}}

    assert lane_points(ECHO, echo) == {}
    assert lane_points(CH, {"url": "https://ch.test/f?originLatitude=abc"}) == {}
    assert lane_points(CH, {"saved_search": "MUN-DAL"}) == {}


def test_a_route_takes_its_points_from_any_board():
    """Маршрут только на Echo без координат — его нет на карте; остальные — есть."""
    data = {"sources": [
        {**ECHO, "lanes": [{"name": "Dallas, TX → Mundelein, IL", "filter": {}},
                           {"name": "Only Echo", "filter": {}}]},
        {**UBER, "lanes": [{"name": "Dallas, TX → Mundelein, IL",
                            "url": "https://u.test/?pickupCoord=32.7%2C-96.8&dropoffCoord=42.2%2C-88"}]},
    ]}

    points = route_points(data)

    assert points == {"Dallas, TX → Mundelein, IL": {"origin": [32.7, -96.8],
                                                     "destination": [42.2, -88.0]}}


# ------------------------------------------------- заявка с карты

@pytest.fixture
def paths(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps({"sources": [
        {**CH, "mode": "dom", "url_match": "ch.test", "find_loads_url": "https://ch.test/f",
         "dom": {"row_selector": "tr", "field_selectors": {"o": ".o"}},
         "place_keys": {"origin": {"originCity": "city", "originLatitude": "lat",
                                   "originLongitude": "lng"},
                        "destination": {"destinationCity": "city", "destinationLatitude": "lat",
                                        "destinationLongitude": "lng"}},
         "lanes": [{"name": "Старое", "url": "https://ch.test/f?originCity=X&originLatitude=1"
                                             "&originLongitude=2&destinationCity=Y"
                                             "&destinationLatitude=3&destinationLongitude=4"
                                             "&originRadiusMiles=300&destinationRadiusMiles=300"}]},
        {**ECHO, "mode": "graphql", "url_match": "echo.test", "find_loads_url": "https://echo.test",
         "graphql": {"kind": "echo"},
         "dom": {"row_selector": "tr", "field_selectors": {"o": ".o"}},
         "lane_filter": {"originDeadhead": 300, "destinationDeadhead": 300},
         "lanes": [{"name": "Старое", "filter": {"originDeadhead": 300,
                                                 "destinationDeadhead": 300}}]},
    ]}, ensure_ascii=False), encoding="utf-8")
    return search, tmp_path / "routes.json"


AT = {"origin": [42.2631, -88.004], "destination": [32.7767, -96.797]}


def test_a_request_from_the_map_keeps_points_and_radius(paths):
    _search, queue = paths

    add_request(queue, origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                radius={"origin": 100, "destination": "175"})

    assert pending(queue) == [{"origin": "Mundelein, IL", "destination": "Dallas, TX",
                               "at": AT, "radius": {"origin": 100, "destination": 175}}]


@pytest.mark.parametrize("radius", [{"origin": 5, "destination": 100},
                                    {"origin": 100, "destination": 9000},
                                    {"origin": "много", "destination": 100}])
def test_a_wrong_radius_is_refused(paths, radius):
    _search, queue = paths

    with pytest.raises(ConfigError, match="радиус"):
        add_request(queue, origin="A, TX", destination="B, TX", radius=radius)
    assert pending(queue) == []


def test_wrong_points_are_refused(paths):
    _search, queue = paths

    with pytest.raises(ConfigError, match="точк"):
        add_request(queue, origin="A, TX", destination="B, TX",
                    at={"origin": [100, 0], "destination": [30, -97]})


def test_a_map_route_needs_no_city_lookup_and_gets_its_radius(paths, monkeypatch):
    search, queue = paths
    monkeypatch.setattr("navisphere.routes.find_place_open",
                        lambda *_a, **_k: pytest.fail("точки уже есть — город не ищем"))
    add_request(queue, origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                radius={"origin": 100, "destination": 175})

    done = apply_requests(search, queue, client=None)

    assert done[0]["name"] == "Mundelein, IL → Dallas, TX"
    assert done[0]["added"] == ["C.H. Robinson", "Echo"]
    data = json.loads(search.read_text(encoding="utf-8"))
    ch, echo = (source["lanes"][-1] for source in data["sources"])
    assert "originLatitude=42.2631" in ch["url"] and "destinationLongitude=-96.797" in ch["url"]
    assert "originRadiusMiles=100" in ch["url"] and "destinationRadiusMiles=175" in ch["url"]
    assert echo["filter"]["originDeadhead"] == 100 and echo["filter"]["destinationDeadhead"] == 175
    assert route_ops.routes_of(data)[-1].origin == 100


def test_the_same_request_again_takes_the_new_radius(paths):
    _search, queue = paths
    add_request(queue, origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                radius={"origin": 100, "destination": 175})

    add_request(queue, origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                radius={"origin": 250, "destination": 250})

    assert pending(queue)[0]["radius"] == {"origin": 250, "destination": 250}
    assert len(pending(queue)) == 1


def with_arrive(search):
    data = json.loads(search.read_text(encoding="utf-8"))
    data["sources"].append({"slug": "arrive", "name": "Arrive", "mode": "graphql",
                            "url_match": "arrive.test", "find_loads_url": "https://arrive.test",
                            "graphql": {"url": "https://arrive.test/graphql"},
                            "dom": {"row_selector": "tr", "field_selectors": {"o": ".o"}},
                            "lane_filter": {"PickupRadius": 6}, "lanes": []})
    search.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_a_deferred_arrive_part_keeps_the_radius(paths):
    search, queue = paths
    with_arrive(search)
    add_request(queue, origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                radius={"origin": 100, "destination": 175})

    apply_requests(search, queue, client=None)

    later = pending(queue)
    assert later[0]["only"] == ["arrive"] and later[0]["radius"] == {"origin": 100,
                                                                      "destination": 175}


def test_a_map_town_unknown_to_arrive_goes_on_the_other_boards(paths, monkeypatch):
    """Город с карты Arrive не знает — остальные биржи всё равно ищут, Arrive назван."""
    search, queue = paths
    with_arrive(search)

    def unknown(_client, name):
        raise ConfigError(f"«{name}» в справочнике Arrive не нашёл")

    monkeypatch.setattr("navisphere.routes.find_place", unknown)
    add_request(queue, origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                radius={"origin": 100, "destination": 175})

    done = apply_requests(search, queue, client=object())

    assert done[0]["added"] == ["C.H. Robinson", "Echo"]
    assert done[0]["later"] == [] and not done[0]["error"]
    assert "Arrive" in done[0]["missing"][0] and "не нашёл" in done[0]["missing"][0]
    assert pending(queue) == [], "Arrive этого города не знает — ждать нечего"


def test_the_chat_hears_which_board_missed_the_route():
    from navisphere.route_cycle import tell_about_route

    said = []

    class Chat:
        def send(self, text):
            said.append(text)

    tell_about_route(Chat(), {"name": "Mundelein, IL → Dallas, TX", "added": ["CH"],
                              "later": [], "skipped": [], "error": "",
                              "missing": ["Arrive: «Mundelein» не нашёл"]})

    assert "Не встал на Arrive" in said[0]


# ------------------------------------------------------------------ меню

@pytest.fixture
def api(paths, tmp_path):
    search, queue = paths
    return Api(search_path=search, status_path=tmp_path / "status.json", key="ключ",
               routes_path=queue)


def post(api, path, **body):
    return api.handle("POST", path, key="ключ", body=body)


def test_the_menu_finds_a_town_by_a_point(api, monkeypatch):
    monkeypatch.setattr(places, "_nominatim",
                        lambda params, url=places.NOMINATIM_URL:
                        osm("Mundelein", "IL", 42.2631, -88.004, kind="town"))

    answer = post(api, "/api/places", lat=42.27, lng=-88.01)

    assert answer.status == 200
    assert answer.body["place"] == {"city": "Mundelein", "state": "IL", "title": "Mundelein, IL",
                                    "lat": 42.2631, "lng": -88.004}


def test_the_menu_suggests_towns_by_name(api, monkeypatch):
    monkeypatch.setattr(places, "_nominatim",
                        lambda params, url=places.NOMINATIM_URL:
                        [osm("Dallas", "TX", 32.7767, -96.797)])

    answer = post(api, "/api/places", q="Dalla")

    assert answer.status == 200
    assert [place["title"] for place in answer.body["places"]] == ["Dallas, TX"]


def test_a_point_without_a_town_is_a_polite_refusal(api, monkeypatch):
    monkeypatch.setattr(places, "_nominatim",
                        lambda params, url=places.NOMINATIM_URL:
                        [] if "q" in params else {"error": "Unable to geocode"})

    answer = post(api, "/api/places", lat=44.0, lng=-87.0)

    assert answer.status == 400 and "города" in answer.body["error"]


def test_the_menu_queues_a_route_from_the_map(api):
    answer = post(api, "/api/route", origin="Mundelein, IL", destination="Dallas, TX", at=AT,
                  radius={"origin": 100, "destination": 175}, only=["ch"])

    assert answer.status == 200
    assert pending(api.routes_path) == [{"origin": "Mundelein, IL", "destination": "Dallas, TX",
                                         "only": ["ch"], "at": AT,
                                         "radius": {"origin": 100, "destination": 175}}]


def test_the_menu_refuses_unknown_boards(api):
    answer = post(api, "/api/route", origin="Mundelein, IL", destination="Dallas, TX",
                  only=["nope"])

    assert answer.status == 400
    assert pending(api.routes_path) == []


def test_routes_come_with_their_points(api):
    answer = api.handle("GET", "/api/routes", key="ключ")

    route = answer.body["routes"][0]
    assert route["name"] == "Старое"
    assert route["points"] == {"origin": [1.0, 2.0], "destination": [3.0, 4.0]}
